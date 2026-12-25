"""Decide one pending order without reserving capacity or granting approvals."""

from datetime import timedelta

from app.repositories import FactoryRepository
from app.schemas.commercial import CommercialResult
from app.schemas.decision import EvaluationResult, Scenario
from app.schemas.evaluation import Recommendation as R
from app.schemas.records import SuppliedSite
from app.schemas.request import OrderRequest
from app.services.commercial import EvaluationContext, assess_context, resolve_context
from app.services.financial import Fulfillment, OperationalPlan, evaluate_terms
from app.services.logistics import delivery_for_production
from app.services.production import plan_production
from app.services.quotation import attach_quotations, quote_inclusive


def _unique(*items):
    return tuple(dict.fromkeys(items))


def _paths(run: Fulfillment):
    delivery, cost = run.logistics, run.financial
    if cost.selected:
        yield from zip(
            (delivery.selected, *delivery.alternatives),
            (cost.selected, *cost.alternatives),
            strict=True,
        )


def _path_fields(run, delivery, cost):
    return {
        "schedule": run.production.schedules()[delivery.production_option],
        "delivery": delivery,
        "revenue_mad": run.financial.revenue_mad,
        "variable_cost_mad": cost.variable_cost_mad,
        "contribution_margin_mad": cost.contribution_margin_mad,
        "margin_ratio": cost.margin_ratio,
        "cost_breakdown": cost.cost_breakdown,
        "evidence_ids": _unique(*cost.evidence_ids, run.logistics.site_id),
    }


def _original(order):
    return {
        "order_id": order.order_id,
        "product_id": order.product_id,
        "quantity": order.quantity,
        "proposed_unit_price": order.proposed_unit_price,
        "max_unit_price": order.max_unit_price,
        "shipping_included": order.shipping_included,
        "last_delivery_date": order.last_delivery_date,
        "missing_fields": order.missing_fields,
        "questions": order.questions,
        "constraints": order.constraints,
        "required_approvals": order.required_approvals,
        "evidence_ids": order.evidence_ids,
        "commercial_feasibility": order.commercial_feasibility,
    }


def _baseline(run: Fulfillment):
    fields = _original(run.commercial)
    p, f = run.production, run.financial
    fields.update(
        available_finished_stock=p.available_finished_stock,
        finished_stock_used=run.commercial.quantity - p.quantity_to_manufacture,
        quantity_to_manufacture=p.quantity_to_manufacture,
        production_starts=p.production_starts,
        production_feasibility=p.production_feasibility,
        logistics_feasibility=run.logistics.logistics_feasibility,
        financial_feasibility=f.financial_feasibility,
        minimum_margin_percent=f.minimum_margin_percent,
        revenue_mad=f.revenue_mad,
        constraints=_unique(*p.constraints, *f.constraints),
        evidence_ids=_unique(*run.commercial.evidence_ids, *(b.item_id for b in p.finished_bins)),
    )
    # An alternative carrier or machine can pass without changing customer terms.
    paths = list(_paths(run))
    if paths:
        delivery, cost = next(
            (
                (d, c)
                for d, c in paths
                if not d.customer_change_required and c.financial_feasibility
            ),
            paths[0],
        )
        fields.update(
            **_path_fields(run, delivery, cost),
            pallets_required=delivery.pallets_required,
            expected_delivery=delivery.expected_delivery,
            financial_feasibility=cost.financial_feasibility,
            logistics_feasibility=not delivery.customer_change_required,
            required_approvals=_unique(
                *run.commercial.required_approvals, *delivery.required_approvals
            ),
        )
        if cost.financial_feasibility:
            fields["constraints"] = tuple(
                x for x in fields["constraints"] if x != "BELOW_MINIMUM_MARGIN"
            )
    return fields


def _uncertain(run):
    # A later date can resolve a missed cutoff. A service or data error
    # must survive even when a fallback path has a calculable cost.
    if run.production.recommendation == R.REVIEW and any(
        c != "NO_VERIFIED_SCHEDULE_BY_PICKUP_CUTOFF" for c in run.production.constraints
    ):
        return True
    if run.logistics.selected is not None:
        return run.financial.selected is None
    return run.logistics.logistics_feasibility is None and bool(
        set(run.logistics.constraints) - set(run.production.constraints)
    )


def _proposal(original, run):
    offer = run.commercial
    if not offer.within_budget or run.production.production_feasibility is not True:
        return None
    for delivery, cost in _paths(run):
        if not cost.financial_feasibility or delivery.delay_days:
            continue
        changes = []
        approvals = [*offer.required_approvals, *delivery.required_approvals]
        if offer.proposed_unit_price != original.proposed_unit_price:
            changes.append("PRICE")
            approvals.append("Buyer agreement to revised price")
        if offer.last_delivery_date != original.last_delivery_date:
            changes.append("DEADLINE")
            approvals.append(original.delivery_terms.change_approval or "Written buyer consent")
        if len(delivery.shipments) > 1:
            changes.append("SPLIT")
        if changes:
            return Scenario(
                unit_price=offer.proposed_unit_price,
                last_delivery_date=offer.last_delivery_date,
                changes=tuple(changes),
                required_approvals=_unique(*approvals),
                **_path_fields(run, delivery, cost),
            )
    return None


def _decision(fields, status, reason, *, issues=(), **updates):
    return EvaluationResult(
        **{
            **fields,
            **updates,
            "constraints": _unique(*fields["constraints"], *issues),
            "recommendation": status,
            "justification": reason,
        }
    )


def _unresolved(fields, issues):
    return _decision(
        fields,
        R.REVIEW,
        "Feasibility remains uncertain. Check the listed constraints before committing.",
        issues=issues,
    )


def _alternative(fields, run, scenario):
    internal = (
        *run.commercial.required_approvals,
        *(scenario.schedule.required_approvals if scenario.schedule else ()),
    )
    count = len(scenario.delivery.shipments)
    detail = (
        f"{scenario.unit_price:.2f} MAD per box, delivery by {scenario.last_delivery_date} "
        f"in {count} {'shipment' if count == 1 else 'shipments'}, {scenario.margin_ratio:.2f}% margin."
    )
    issues = list(run.commercial.constraints)
    if scenario.delivery.overtime_minutes:
        issues.append("OVERTIME_APPROVAL_REQUIRED")
    if internal:
        reason = "Internal approval is required before offering revised terms. " + detail
    else:
        reason = "Seek customer agreement to the verified terms. " + detail
    return _decision(
        fields,
        R.REVIEW if internal else R.RENEGOTIATE,
        reason,
        issues=issues,
        required_approvals=scenario.required_approvals,
        alternatives=(scenario,),
        checked_through=scenario.last_delivery_date,
    )


def _exhausted(fields, run, *, verified_freight=False):
    p = run.production
    deadline = run.commercial.last_delivery_date
    threshold = (
        run.threshold
        if isinstance(run, OperationalPlan)
        else run.financial.minimum_margin_percent / 100
    )
    cap = run.commercial.quantity * run.commercial.max_unit_price * (1 - threshold)
    evidence = _unique(*fields["evidence_ids"], *p.floor_evidence_ids)
    if p.cost_floor_mad is not None and p.cost_floor_mad > cap:
        return _decision(
            fields,
            R.REJECT,
            f"Even at the buyer's ceiling, costs must stay within {cap:.2f} MAD. "
            f"Stock and materials alone require at least {p.cost_floor_mad:.2f} MAD through {deadline}.",
            issues=("MARGIN_UNREACHABLE_WITHIN_BUDGET",),
            checked_through=deadline,
            evidence_ids=evidence,
            cost_floor_mad=p.cost_floor_mad,
            maximum_viable_cost_mad=cap,
            required_approvals=(),
        )
    if p.production_feasibility is False:
        return _decision(
            fields,
            R.REJECT,
            f"Production cannot be supplied or completed in time even for delivery by {deadline}.",
            issues=p.constraints,
            checked_through=deadline,
            required_approvals=(),
        )
    # With stock only and no split permission, the full-window carrier search
    # covers every possible load. It retains the cheapest fare on a failed check.
    if (
        verified_freight
        and not p.production_starts
        and not run.commercial.delivery_terms.split_permitted
        and isinstance(run, Fulfillment)
        and run.financial.selected
        and run.financial.selected.variable_cost_mad > cap
    ):
        floor = run.financial.selected.variable_cost_mad
        return _decision(
            fields,
            R.REJECT,
            f"Stock and the lowest verified single-shipment cost total {floor:.2f} MAD "
            f"through {deadline}. The buyer's ceiling permits only {cap:.2f} MAD.",
            issues=("MARGIN_UNREACHABLE_WITHIN_BUDGET",),
            checked_through=deadline,
            evidence_ids=_unique(*evidence, *run.financial.selected.evidence_ids),
            cost_floor_mad=floor,
            maximum_viable_cost_mad=cap,
            required_approvals=(),
        )
    if (
        verified_freight
        and isinstance(run, OperationalPlan)
        and run.logistics.constraints
        and (
            "NO_MATCHING_DELIVERY" in run.logistics.constraints
            or "UNVERIFIED_ROUTE" in run.logistics.constraints
        )
    ):
        return _unresolved(fields, ("UNVERIFIED_ROUTE",))
    if not p.production_starts and run.logistics.logistics_feasibility is False:
        return _decision(
            fields,
            R.REJECT,
            f"No permitted delivery for available stock through {deadline}.",
            issues=run.logistics.constraints,
            checked_through=deadline,
            required_approvals=(),
        )
    return _decision(
        fields,
        R.REVIEW,
        "No verified alternative was found. The search cannot rule out other plans.",
        issues=(
            *(
                run.logistics.constraints
                if isinstance(run, OperationalPlan)
                else run.financial.constraints
            ),
            "INCONCLUSIVE_ALTERNATIVE_SEARCH",
        ),
        checked_through=deadline,
    )


def _recheck(factory, context, price, deadline):
    if context.freight_allowance is None:
        return quote_inclusive(factory, context, deadline=deadline, revised_price=price)
    revised = assess_context(context, revised_price=price, revised_deadline=deadline)
    if revised.recommendation and not revised.can_plan_conditionally:
        return revised
    return evaluate_terms(factory, revised, context=context)


def _search(factory, context: EvaluationContext, order, fields):
    # Try the original deadline first, then one calendar day at a time.
    # Each window has at most two price checks. No recursive evaluation.
    opening = (
        None
        if context.freight_allowance is None
        else min(order.proposed_unit_price, order.max_unit_price)
    )
    for days in range(order.delivery_terms.max_delay_days + 1):
        deadline = order.last_delivery_date + timedelta(days=days)
        price = opening
        for _ in range(2):
            run = _recheck(factory, context, price, deadline)
            if isinstance(run, CommercialResult):
                return _unresolved(fields, run.constraints)
            if isinstance(run, OperationalPlan):
                # An empty shorter window may still have a verified later arrival.
                # A carrier or supplier failure must stop the search.
                if _planning_error(run):
                    return _unresolved(fields, run.logistics.constraints)
                break
            # The first check can find a later arrival. Shorter rechecks may
            # have no matching city quote until that revised date is reached.
            if (
                run.logistics.constraints == ("UNVERIFIED_ROUTE",)
                and days < order.delivery_terms.max_delay_days
            ):
                break
            if _uncertain(run):
                return _unresolved(fields, run.financial.constraints)
            scenario = _proposal(order, run)
            if scenario:
                return _alternative(fields, run, scenario)
            # If the proposed selling price misses margin, try the lowest
            # passing price, preferring one within ordinary discount authority.
            floors = [
                c.minimum_without_discount_approval_mad
                if c.fits_budget_without_discount_approval
                else c.minimum_unit_price_mad
                for _, c in _paths(run)
                if c.minimum_within_budget
            ]
            if not floors or min(floors) <= run.commercial.proposed_unit_price:
                break
            price = min(floors)
    return _exhausted(fields, run, verified_freight=context.freight_allowance is None)


def make_decision(factory: FactoryRepository, order_id: str) -> EvaluationResult | None:
    """Return a recommendation for one snapshot. The caller owns the transaction."""
    stored = factory.get_order(order_id)
    if stored is None:
        return None
    return decide_request(factory, OrderRequest.from_order(stored), stored=True)


def _planning_error(plan: OperationalPlan) -> bool:
    production, logistics = plan.production, plan.logistics
    if production.recommendation == R.REVIEW and (
        set(production.constraints) - {"NO_VERIFIED_SCHEDULE_BY_PICKUP_CUTOFF"}
    ):
        return True
    return bool(
        set(logistics.constraints)
        - set(production.constraints)
        - {"UNVERIFIED_ROUTE", "NO_MATCHING_DELIVERY"}
    )


def _partial(context, order, production, logistics=None):
    """Keep manufacturing evidence independent of delivery and final pricing."""
    receiving = context.receiving
    missing = (*order.missing_fields, *receiving.missing_fields)
    questions = (*order.questions, *receiving.questions)
    issues = [*receiving.constraints, *production.constraints]
    schedule = production.selected
    evidence = [*order.evidence_ids, *(b.item_id for b in production.finished_bins)]
    if receiving.evidence_id:
        evidence.append(receiving.evidence_id)
    delivery = logistics.selected if logistics else None
    if logistics:
        issues.extend(logistics.constraints)
        if not delivery and (production.selected or not production.production_starts):
            issues.append("UNVERIFIED_ROUTE")
    if delivery:
        schedule = production.schedules()[delivery.production_option]
        evidence.extend(drop.quote.quote_id for drop in delivery.shipments)
    approvals = list(order.required_approvals)
    if schedule:
        evidence.extend(s.slot_id for op in schedule.operations for s in op.segments)
        evidence.extend(r.purchase_order_id for r in schedule.supply.receipts)
        evidence.extend(p.quote.quote_id for p in schedule.supply.purchases)
        approvals.extend(schedule.required_approvals)
        if schedule.overtime_minutes:
            issues.append("OVERTIME_APPROVAL_REQUIRED")
    if delivery:
        approvals.extend(delivery.required_approvals)
    if missing:
        reason = " ".join(questions)
    elif "UNSUPPORTED_VEHICLE_RESTRICTION" in issues:
        reason = "Check the site's access requirements with the carrier before quoting."
    elif "UNVERIFIED_ROUTE" in issues:
        reason = (
            "No carrier quote could be verified for this site. Confirm the route before committing."
        )
    else:
        reason = "Complete the selling price and check the listed constraints before committing."
    return _decision(
        _original(order),
        R.NEEDS_CLARIFICATION if missing else R.REVIEW,
        reason,
        issues=issues,
        missing_fields=missing,
        questions=questions,
        required_approvals=_unique(*approvals),
        production_feasibility=production.production_feasibility,
        available_finished_stock=production.available_finished_stock,
        finished_stock_used=order.quantity - production.quantity_to_manufacture,
        quantity_to_manufacture=production.quantity_to_manufacture,
        production_starts=production.production_starts,
        schedule=schedule,
        evidence_ids=_unique(*evidence),
        logistics_feasibility=logistics.logistics_feasibility if delivery else None,
        delivery=delivery,
        expected_delivery=delivery.expected_delivery if delivery else None,
        pallets_required=delivery.pallets_required if delivery else None,
    )


def decide_request(
    factory: FactoryRepository,
    request: OrderRequest,
    *,
    stored: bool = False,
    site_key: str | None = None,
) -> EvaluationResult:
    """Evaluate an in-memory request, including revisions, without an order lookup."""
    context = resolve_context(factory, request, stored=stored, site_key=site_key)
    return decide_context(factory, context, stored=stored)


def decide_context(
    factory: FactoryRepository,
    context: EvaluationContext | CommercialResult,
    *,
    stored: bool = False,
) -> EvaluationResult:
    """Consume the same frozen evidence that can be saved with a draft evaluation."""
    if isinstance(context, CommercialResult):
        if "TECHNICAL_REVIEW_REQUIRED" in context.constraints:
            return _decision(
                _original(context),
                R.REVIEW,
                "Technical review is required before quoting or planning this design.",
            )
        if context.recommendation == R.NEEDS_CLARIFICATION:
            return _decision(_original(context), R.NEEDS_CLARIFICATION, " ".join(context.questions))
        return _unresolved(_original(context), context.constraints)
    result = _decide_resolved(factory, context)
    return result if stored else attach_quotations(context, result)


def _decide_resolved(factory: FactoryRepository, context: EvaluationContext) -> EvaluationResult:
    order = assess_context(context)
    if context.site is None or context.request.recommendation:
        planning = order.model_copy(update={"recommendation": None})
        production = plan_production(factory, planning)
        if isinstance(production, CommercialResult):
            return _unresolved(_original(production), production.constraints)
        logistics = None
        if context.site is not None and order.shipping_included is not None:
            logistics = delivery_for_production(factory, order, production, context=context)
        return _partial(context, order, production, logistics)
    if order.recommendation and not order.can_plan_conditionally:
        return _unresolved(_original(order), order.constraints)
    if context.freight_allowance is None:
        run = quote_inclusive(factory, context)
        if isinstance(run, OperationalPlan):
            partial = _partial(context, order, run.production, run.logistics)
            if _planning_error(run) or "UNVERIFIED_ROUTE" in partial.constraints:
                return partial
            # No production plan in the opening window. Recheck the allowed dates
            # without inventing a selling price or assigning zero delivery cost.
            return _search(factory, context, order, dict(partial))
        if isinstance(run, Fulfillment):
            order = run.commercial
    else:
        run = evaluate_terms(factory, order, context=context)
    if isinstance(run, CommercialResult):
        return _unresolved(_original(run), run.constraints)
    if isinstance(context.site, SuppliedSite) and "UNVERIFIED_ROUTE" in run.logistics.constraints:
        return _partial(context, order, run.production, run.logistics)
    fields = _baseline(run)
    if _uncertain(run):
        return _unresolved(fields, run.financial.constraints)
    if (
        order.within_budget
        and fields["production_feasibility"]
        and fields["logistics_feasibility"]
        and fields["financial_feasibility"]
    ):
        if fields["required_approvals"]:
            return _decision(
                fields,
                R.REVIEW,
                "The requested terms require internal approval. "
                + ", ".join(fields["required_approvals"]),
                issues=("OVERTIME_APPROVAL_REQUIRED",)
                if fields["delivery"].overtime_minutes
                else (),
            )
        source = (
            "Available stock covers the order"
            if not fields["production_starts"]
            else "Stock and scheduled production cover the order"
        )
        return _decision(
            fields,
            R.ACCEPT,
            f"{source}. Delivery on {fields['expected_delivery']} meets the deadline "
            f"and the {fields['margin_ratio']:.2f}% margin meets the minimum.",
        )
    return _search(factory, context, order, fields)
