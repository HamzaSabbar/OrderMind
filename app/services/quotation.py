"""Build new-order prices from the exact loads retained by logistics."""

from datetime import date
from decimal import ROUND_CEILING, Decimal

from app.repositories import FactoryRepository
from app.schemas.commercial import CommercialResult
from app.schemas.decision import EvaluationResult, Quotation, QuotedEvaluation, QuotedScenario
from app.schemas.logistics import DeliveryPlan
from app.services.commercial import EvaluationContext, assess_context, discount_floor
from app.services.financial import CENT, ZERO, Fulfillment, OperationalPlan, plan_terms
from app.services.logistics import delivery_options


def freight_per_unit(total: Decimal, quantity: int) -> Decimal:
    """Round once, after summing the verified cost of every drop."""
    if quantity <= 0 or not total.is_finite() or total < 0:
        raise ValueError("Expected a positive quantity and a nonnegative carrier charge")
    return (total / quantity).quantize(CENT, rounding=ROUND_CEILING)


def _breakdown(
    context: EvaluationContext, delivery: DeliveryPlan | None, selling: Decimal | None
) -> Quotation:
    terms = context.source.commercial
    pricing = context.pricing
    total = delivery.transportation_cost_mad if delivery else None
    freight = ZERO
    if terms.shipping_included:
        freight = freight_per_unit(total, context.request.quantity) if total is not None else None
    return Quotation(
        pricing_mode=terms.pricing_mode,
        factory_price_source=pricing.source,
        base_factory_unit_price=pricing.starting_price,
        standard_unit_price=pricing.standard_price,
        shipping_included=terms.shipping_included,
        transportation_cost_mad=total,
        freight_allowance_per_unit=freight,
        suggested_unit_price=pricing.starting_price + freight if freight is not None else None,
        manual_unit_price=terms.proposed_unit_price,
        selling_unit_price=selling,
        effective_factory_unit_price=selling - freight
        if selling is not None and freight is not None
        else None,
        minimum_authorized_factory_price=discount_floor(pricing.standard_price, context.discount),
        within_budget=selling <= terms.max_unit_price
        if selling is not None and terms.max_unit_price is not None
        else None,
        carrier_quote_ids=tuple(s.quote.quote_id for s in delivery.shipments) if delivery else (),
    )


def attach_quotations(context: EvaluationContext, result: EvaluationResult) -> EvaluationResult:
    """Keep the opening quote and each independently rechecked offer separate."""
    if context.request.shipping_included is None:
        return result
    alternatives = tuple(
        QuotedScenario(
            **dict(offer), quotation=_breakdown(context, offer.delivery, offer.unit_price)
        )
        for offer in result.alternatives
    )
    return QuotedEvaluation(
        **{**dict(result), "alternatives": alternatives},
        quotation=_breakdown(context, result.delivery, result.proposed_unit_price),
    )


def _price_path(
    context: EvaluationContext,
    plan: OperationalPlan,
    delivery: DeliveryPlan,
    deadline: date | None,
    revised_price: Decimal | None,
) -> Fulfillment:
    request = context.request
    freight = freight_per_unit(delivery.transportation_cost_mad, request.quantity)
    price = request.proposed_unit_price
    if context.source.commercial.pricing_mode == "AUTOMATIC":
        price = context.pricing.starting_price + freight
    priced = context.model_copy(
        update={
            "request": request.model_copy(update={"proposed_unit_price": price}),
            "freight_allowance": freight,
        }
    )
    if deadline is not None and revised_price is None:
        # The opening quote stays uncapped. A revised offer may use the buyer's ceiling.
        revised_price = min(price, request.max_unit_price)
    order = assess_context(priced, revised_price=revised_price, revised_deadline=deadline)
    logistics = delivery_options(order, plan.production, plan.logistics.site_id, [delivery])
    return plan.cost(order, logistics)


def _rank(run: Fulfillment):
    """Prefer a passing offer without customer changes or extra internal approvals."""
    order = run.commercial
    cost = run.financial.selected
    delivery = run.logistics.selected
    feasible = order.within_budget and cost is not None and cost.financial_feasibility
    return (
        not feasible,
        not (cost and cost.minimum_within_budget),
        # On a failed price check retain the cheapest viable floor for a recheck.
        cost.variable_cost_mad if cost and not feasible else ZERO,
        delivery.customer_change_required,
        bool(order.required_approvals or delivery.overtime_minutes),
    )


def quote_inclusive(
    factory: FactoryRepository,
    context: EvaluationContext,
    *,
    deadline: date | None = None,
    revised_price: Decimal | None = None,
) -> Fulfillment | OperationalPlan | CommercialResult:
    """Collect quotes once per recheck. Never reuse a fare across delivery plans."""
    planning = assess_context(context, revised_deadline=deadline)
    plan = plan_terms(factory, planning, context=context)
    if isinstance(plan, CommercialResult) or not plan.logistics.selected:
        return plan
    # Stable ties preserve the normal logistics ranking.
    return min(
        (
            _price_path(context, plan, delivery, deadline, revised_price)
            for delivery in (plan.logistics.selected, *plan.logistics.alternatives)
        ),
        key=_rank,
    )
