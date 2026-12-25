"""Cost complete fulfillment paths without changing the proposed commercial terms."""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_CEILING, Decimal

from app.repositories import FactoryRepository
from app.schemas.commercial import CommercialResult
from app.schemas.evaluation import Recommendation
from app.schemas.financial import FinancialCosts, FinancialPlan, FinancialResult, MarginAssessment
from app.schemas.logistics import DeliveryPlan, LogisticsResult
from app.schemas.production import ProductionResult, ProductionSchedule
from app.services.commercial import EvaluationContext, assess_order
from app.services.logistics import delivery_for_production
from app.services.production import plan_production

ZERO = Decimal(0)
CENT = Decimal("0.01")
HARD_MINIMUM = Decimal("0.15")


class FinancialDataError(ValueError):
    """A missing or inconsistent cost source must not silently become free."""


def calculate_revenue(quantity: int, selling_price: Decimal) -> Decimal:
    return quantity * selling_price


def calculate_finished_goods_cost(production: ProductionResult) -> Decimal:
    return sum((draw.cost_mad for draw in production.finished_bins), ZERO)


def calculate_raw_material_cost(schedule: ProductionSchedule | None) -> Decimal:
    # SupplyOption values only consumed quantities, excluding surplus and inbound freight.
    return schedule.supply.material_cost_mad if schedule else ZERO


def calculate_machine_cost(schedule: ProductionSchedule | None) -> Decimal:
    return sum((op.machine_cost_mad for op in schedule.operations), ZERO) if schedule else ZERO


def calculate_labor_cost(schedule: ProductionSchedule | None) -> tuple[Decimal, Decimal]:
    if not schedule:
        return ZERO, ZERO
    return (
        sum((op.regular_labor_mad for op in schedule.operations), ZERO),
        sum((op.overtime_labor_mad for op in schedule.operations), ZERO),
    )


def calculate_transportation_cost(delivery: DeliveryPlan, shipping_included: bool) -> Decimal:
    return delivery.transportation_cost_mad if shipping_included else ZERO


def calculate_late_penalties(
    deadline: date, final_arrival: date, daily_penalty: Decimal
) -> Decimal:
    return max(0, (final_arrival - deadline).days) * daily_penalty


def calculate_contribution_margin(
    revenue: Decimal, cost: Decimal
) -> tuple[Decimal, Decimal | None]:
    contribution = revenue - cost
    return contribution, contribution * 100 / revenue if revenue else None


def calculate_minimum_selling_price(cost: Decimal, quantity: int, threshold: Decimal) -> Decimal:
    if quantity <= 0 or cost < 0 or not ZERO <= threshold < 1:
        raise FinancialDataError("INVALID_PRICE_INPUT")
    return (cost / (quantity * (1 - threshold))).quantize(CENT, rounding=ROUND_CEILING)


def assess_margin(
    order: CommercialResult, revenue: Decimal, cost: Decimal, threshold: Decimal
) -> MarginAssessment:
    contribution, ratio = calculate_contribution_margin(revenue, cost)
    minimum = calculate_minimum_selling_price(cost, order.quantity, threshold)
    authority_floor = order.minimum_authorized_factory_price + order.freight_allowance_per_unit
    return MarginAssessment(
        variable_cost_mad=cost,
        contribution_margin_mad=contribution,
        margin_ratio=ratio,
        financial_feasibility=revenue > 0 and contribution >= threshold * revenue,
        minimum_unit_price_mad=minimum,
        minimum_within_budget=minimum <= order.max_unit_price,
        minimum_without_discount_approval_mad=max(minimum, authority_floor),
        fits_budget_without_discount_approval=max(minimum, authority_floor) <= order.max_unit_price,
    )


def cost_delivery_plan(
    order: CommercialResult,
    production: ProductionResult,
    delivery: DeliveryPlan,
    revenue: Decimal,
    threshold: Decimal,
) -> FinancialPlan:
    schedules = production.schedules()
    if delivery.production_option not in schedules:
        raise FinancialDataError("UNKNOWN_PRODUCTION_OPTION")
    schedule = schedules[delivery.production_option]
    stock = sum(b.quantity for b in production.finished_bins)
    if (
        production.order_id != order.order_id
        or production.product_id != order.product_id
        or stock + production.quantity_to_manufacture != order.quantity
        or sum(s.stock_quantity for s in delivery.shipments) != stock
        or sum(s.quantity for s in delivery.shipments) != order.quantity
        or (schedule and schedule.earliest_pickup != delivery.ready_for_full_pickup)
    ):
        raise FinancialDataError("INCONSISTENT_FULFILLMENT_PLAN")
    regular, overtime = calculate_labor_cost(schedule)
    costs = FinancialCosts(
        finished_goods_mad=calculate_finished_goods_cost(production),
        raw_materials_mad=calculate_raw_material_cost(schedule),
        procurement_freight_mad=schedule.supply.inbound_freight_mad if schedule else ZERO,
        machine_cost_mad=calculate_machine_cost(schedule),
        labor_mad=regular,
        overtime_labor_mad=overtime,
        delivery_cost_charged_to_margin_mad=calculate_transportation_cost(
            delivery, order.shipping_included
        ),
        penalties_mad=calculate_late_penalties(
            order.last_delivery_date,
            delivery.expected_delivery,
            order.delivery_terms.daily_penalty_mad,
        ),
    )
    evidence = [*order.evidence_ids, "POL-FIN", "minimum_contribution_margin"]
    evidence.extend(b.item_id for b in production.finished_bins)
    if schedule:
        evidence.extend(r.purchase_order_id for r in schedule.supply.receipts)
        evidence.extend(p.quote.quote_id for p in schedule.supply.purchases)
        evidence.extend(s.slot_id for op in schedule.operations for s in op.segments)
    evidence.extend(s.quote.quote_id for s in delivery.shipments)
    late_days = max(0, (delivery.expected_delivery - order.last_delivery_date).days)
    amended = None
    if late_days and delivery.expected_delivery <= order.delivery_terms.latest_revised_date:
        amended = assess_margin(order, revenue, costs.total - costs.penalties_mad, threshold)
    return FinancialPlan(
        **assess_margin(order, revenue, costs.total, threshold).model_dump(),
        cost_breakdown=costs,
        production_option=delivery.production_option,
        expected_delivery=delivery.expected_delivery,
        customer_change_required=delivery.customer_change_required,
        required_approvals=delivery.required_approvals,
        transportation_cost_mad=delivery.transportation_cost_mad,
        late_days=late_days,
        evidence_ids=tuple(evidence),
        if_deadline_amended_to_arrival=amended,
    )


def price_fulfillment(
    order: CommercialResult,
    production: ProductionResult,
    logistics: LogisticsResult,
    threshold: Decimal,
) -> FinancialResult:
    """Preserve Phase 7 selection order so pricing and transport evidence stay aligned."""
    threshold = max(HARD_MINIMUM, threshold)
    revenue = calculate_revenue(order.quantity, order.proposed_unit_price)
    fields = {
        "order_id": order.order_id,
        "quantity": order.quantity,
        "currency": order.currency,
        "proposed_unit_price": order.proposed_unit_price,
        "max_unit_price": order.max_unit_price,
        "shipping_included": order.shipping_included,
        "within_budget": order.within_budget,
        "binding_deadline": order.last_delivery_date,
        "revenue_mad": revenue,
        "minimum_margin_percent": threshold * 100,
    }
    issues = (*order.constraints, *logistics.constraints)
    if (
        logistics.order_id != order.order_id
        or logistics.shipping_included != order.shipping_included
    ):
        return FinancialResult(
            **fields,
            financial_feasibility=None,
            constraints=(*issues, "INCONSISTENT_LOGISTICS_TERMS"),
            recommendation=Recommendation.REVIEW,
        )
    if not logistics.selected:
        return FinancialResult(
            **fields,
            financial_feasibility=None,
            constraints=(*issues, "NO_COMPLETE_COSTED_PLAN"),
            recommendation=logistics.recommendation,
        )
    try:
        plans = [
            cost_delivery_plan(order, production, d, revenue, threshold)
            for d in (logistics.selected, *logistics.alternatives)
        ]
    except FinancialDataError as exc:
        return FinancialResult(
            **fields,
            financial_feasibility=None,
            constraints=(*issues, str(exc)),
            recommendation=Recommendation.REVIEW,
        )
    selected = plans[0]
    if not selected.financial_feasibility:
        issues = (*issues, "BELOW_MINIMUM_MARGIN")
    return FinancialResult(
        **fields,
        selected=selected,
        alternatives=tuple(plans[1:]),
        financial_feasibility=selected.financial_feasibility,
        constraints=issues,
        recommendation=logistics.recommendation,
    )


def evaluate_financial_feasibility(
    factory: FactoryRepository, order_id: str
) -> FinancialResult | CommercialResult | None:
    order = assess_order(factory, order_id)
    if order is None or order.recommendation:
        return order
    result = evaluate_terms(factory, order)
    return result.financial if isinstance(result, Fulfillment) else result


@dataclass(frozen=True)
class Fulfillment:
    commercial: CommercialResult
    production: ProductionResult
    logistics: LogisticsResult
    financial: FinancialResult


@dataclass(frozen=True)
class OperationalPlan:
    commercial: CommercialResult
    production: ProductionResult
    logistics: LogisticsResult
    threshold: Decimal

    def cost(self, order: CommercialResult, logistics: LogisticsResult) -> Fulfillment:
        financial = price_fulfillment(order, self.production, logistics, self.threshold)
        return Fulfillment(order, self.production, logistics, financial)


def plan_terms(
    factory: FactoryRepository, order: CommercialResult, *, context: EvaluationContext | None = None
) -> OperationalPlan | CommercialResult:
    """Retain the linked stages for decision evidence and offer comparisons."""
    rule = next(
        (r for r in factory.get_business_rules() if r.rule_id == "minimum_contribution_margin"),
        None,
    )
    if rule is None or rule.unit != "ratio" or not ZERO <= rule.value < 1:
        return order.model_copy(
            update={
                "recommendation": Recommendation.REVIEW,
                "constraints": (*order.constraints, "INVALID_MINIMUM_MARGIN_RULE"),
            }
        )
    # Cost a conditional discount without granting the approval. Preserve the
    # original commercial result on the returned evaluation.
    planning = order
    if order.can_plan_conditionally:
        planning = order.model_copy(update={"recommendation": None})
    production = plan_production(factory, planning)
    if isinstance(production, CommercialResult):
        return production
    logistics = delivery_for_production(factory, order, production, context=context)
    return OperationalPlan(order, production, logistics, max(HARD_MINIMUM, rule.value))


def evaluate_terms(
    factory: FactoryRepository, order: CommercialResult, *, context: EvaluationContext | None = None
) -> Fulfillment | CommercialResult:
    plan = plan_terms(factory, order, context=context)
    if isinstance(plan, CommercialResult):
        return plan
    return plan.cost(order, plan.logistics)
