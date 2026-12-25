"""Delivery checks for one order. No carrier holds or customer commitments."""

from collections import Counter
from datetime import UTC, date, datetime, timedelta

import httpx

from app.config import config
from app.integrations.transport import (
    TransportClient,
    TransportError,
    validate_receiving_conditions,
)
from app.repositories import FactoryRepository
from app.schemas.commercial import CommercialResult
from app.schemas.evaluation import Recommendation, TransportQuote
from app.schemas.logistics import DeliveryPlan, Drop, LogisticsResult
from app.schemas.production import ProductionResult
from app.schemas.records import SuppliedSite
from app.services.commercial import EvaluationContext, assess_order
from app.services.production import plan_production

DAY = timedelta(days=1)


def calculate_pallet_requirements(quantity: int, boxes_per_pallet: int) -> int:
    if min(quantity, boxes_per_pallet) <= 0:
        raise TransportError("INVALID_PALLET_QUANTITY")
    return (quantity + boxes_per_pallet - 1) // boxes_per_pallet


def determine_earliest_pickup(snapshot: date, completion: datetime | None) -> date:
    return (completion.date() if completion else snapshot) + DAY


def _days(start: date, end: date):
    for offset in range((end - start).days + 1):
        yield start + offset * DAY


def _split_candidates(lanes, stock, ready, per_pallet, site, quantity):
    """Fill stock-first drops while respecting receiving and carrier capacity."""
    sizes = [min(q.available_capacity, site.max_pallets_per_drop) * per_pallet for q in lanes]
    suffix = [0] * (len(lanes) + 1)
    for i in reversed(range(len(lanes))):
        suffix[i] = suffix[i + 1] + sizes[i]
    after_ready = sum(size for q, size in zip(lanes, sizes, strict=True) if q.pickup_date >= ready)
    if after_ready + stock < quantity:
        return
    checked = 0
    best_size = len(lanes) + 1
    best_day = date.max

    arrivals = [datetime.combine(q.expected_arrival, q.arrival_time, UTC) for q in lanes]
    unloading = timedelta(minutes=site.unloading_minutes)

    def visit(index, loads, remaining, free_stock, used, stops):
        nonlocal checked, best_size, best_day
        if suffix[index] < remaining or (
            len(loads) >= best_size
            and any(lane.expected_arrival >= best_day for lane, _, _ in loads)
        ):
            return
        for i in range(index, len(lanes)):
            if suffix[i] < remaining:
                break
            q = lanes[i]
            if q.expected_arrival > best_day:
                continue
            early = q.pickup_date < ready
            if early and not free_stock:
                continue
            checked += 1
            if checked > 25000:
                raise TransportError("SPLIT_SEARCH_LIMIT")
            if any(abs(arrivals[i] - other) < unloading for other in stops):
                continue
            drawn = used.get(q.capacity_id, 0)
            capacity = min(site.max_pallets_per_drop, q.available_capacity - drawn)
            boxes = min(free_stock if early else remaining, capacity * per_pallet)
            if boxes <= 0:
                continue
            pallets = calculate_pallet_requirements(boxes, per_pallet)
            candidate = (*loads, (q, boxes, pallets))
            if boxes == remaining:
                if len(candidate) >= 2:
                    last = max(x.expected_arrival for x, _, _ in candidate)
                    if last < best_day:
                        best_day = last
                        best_size = len(candidate)
                    elif last == best_day:
                        best_size = min(best_size, len(candidate))
                    yield candidate
            else:
                yield from visit(
                    i + 1,
                    candidate,
                    remaining - boxes,
                    max(0, free_stock - boxes),
                    {**used, q.capacity_id: drawn + pallets},
                    (*stops, arrivals[i]),
                )

    yield from visit(0, (), quantity, stock, {}, ())


def evaluate_split_shipments(
    client: TransportClient, quantity: int, stock: int, ready: date, per_pallet: int, deadline: date
) -> list[tuple[TransportQuote, int]]:
    """Probe one pallet to discover lanes, then verify exact loads before use."""
    first = determine_earliest_pickup(client.as_of.date(), None) if stock else ready
    lanes = [
        q for day in _days(first, deadline) for q in client.get_transport_quotes(day, deadline, 1)
    ]
    lanes.sort(key=lambda q: (q.pickup_date, q.pickup_time, q.quote_id))
    pools = {}
    for q in lanes:
        if pools.setdefault(q.capacity_id, q.available_capacity) != q.available_capacity:
            raise TransportError("INCONSISTENT_TRANSPORT_POOL")
    # For the same appointment and usable capacity the cheapest lane wins
    # if it dominates at every load size and neither shares another lane's pool.
    counts = Counter(q.capacity_id for q in lanes)
    filtered = []
    for q in lanes:
        size = min(q.available_capacity, client.site.max_pallets_per_drop)
        if counts[q.capacity_id] == 1 and any(
            counts[p.capacity_id] == 1
            and p.pickup_date == q.pickup_date
            and (p.expected_arrival, p.arrival_time) == (q.expected_arrival, q.arrival_time)
            and min(p.available_capacity, client.site.max_pallets_per_drop) == size
            and p.dispatch_cost <= q.dispatch_cost
            and p.price_per_pallet <= q.price_per_pallet
            for p in filtered
        ):
            continue
        filtered.append(q)
    best = None
    chosen = []
    for loads in _split_candidates(filtered, stock, ready, per_pallet, client.site, quantity):
        key = (
            max(q.expected_arrival for q, _, _ in loads),
            len(loads),
            sum(q.dispatch_cost + n * q.price_per_pallet for q, _, n in loads),
        )
        if best is None or key < best:
            best, chosen = key, loads
    return [(client.verify_load(q, n, deadline), boxes) for q, boxes, n in chosen]


def _plan(client, order, option, ready, stock, schedule, loads):
    approvals = schedule.required_approvals if schedule else ()
    drops = []
    for quote, boxes in loads:
        drawn = min(stock, boxes)
        stock -= drawn
        drops.append(
            Drop(
                quantity=boxes,
                stock_quantity=drawn,
                quote=quote,
                unloading_complete=validate_receiving_conditions(client.site, quote, client.as_of),
            )
        )
    delay = max(0, (max(d.quote.expected_arrival for d in drops) - order.last_delivery_date).days)
    requirements = list(client.site.restrictions)
    if client.site.appointment_required:
        requirements.append(f"Book at least {client.site.notice_hours} hours in advance")
    if len(drops) > 1:
        requirements.append("Separate receiving reference for each drop")
    if delay or len(drops) > 1:
        approvals = (*approvals, order.delivery_terms.change_approval or "Written buyer consent")
    return DeliveryPlan(
        production_option=option,
        ready_for_full_pickup=ready,
        shipments=tuple(drops),
        required_approvals=approvals,
        overtime_minutes=schedule.overtime_minutes if schedule else 0,
        delay_days=delay,
        receiving_requirements=tuple(requirements),
    )


def compare_transport_offers(plans: list[DeliveryPlan]) -> list[DeliveryPlan]:
    return sorted(
        plans,
        key=lambda p: (
            p.customer_change_required,
            bool(p.overtime_minutes),
            p.expected_delivery,
            p.transportation_cost_mad,
            len(p.shipments),
            tuple(s.quote.quote_id for s in p.shipments),
        ),
    )


def _search(client, order, production, per_pallet, deadline):
    stock = order.quantity - production.quantity_to_manufacture
    count = calculate_pallet_requirements(order.quantity, per_pallet)
    plans = []
    for name, schedule in production.schedules().items():
        ready = determine_earliest_pickup(
            client.as_of.date(), schedule.completion if schedule else None
        )
        if ready > deadline:
            continue
        lanes = [
            q
            for day in _days(ready, deadline)
            for q in client.get_transport_quotes(day, deadline, count)
        ]
        if lanes:
            # Keep the earliest arrival and the lowest fare for later margin checks.
            earliest = min(
                lanes,
                key=lambda q: (
                    q.expected_arrival,
                    q.transportation_cost,
                    q.arrival_time,
                    q.quote_id,
                ),
            )
            cheapest = min(
                lanes, key=lambda q: (q.transportation_cost, q.expected_arrival, q.quote_id)
            )
            for q in dict.fromkeys((earliest, cheapest)):
                plans.append(
                    _plan(client, order, name, ready, stock, schedule, [(q, order.quantity)])
                )
        elif order.delivery_terms.split_permitted:
            loads = evaluate_split_shipments(
                client, order.quantity, stock, ready, per_pallet, deadline
            )
            if loads:
                plans.append(_plan(client, order, name, ready, stock, schedule, loads))
    return compare_transport_offers(plans)


def plan_logistics(
    client: TransportClient,
    order: CommercialResult,
    production: ProductionResult,
    boxes_per_pallet: int,
) -> LogisticsResult:
    fields = {
        "order_id": order.order_id,
        "site_id": client.site.site_id,
        "last_delivery_date": order.last_delivery_date,
        "shipping_included": order.shipping_included,
    }
    if production.production_starts and not (
        production.selected or production.earliest_late_schedule
    ):
        return LogisticsResult(
            **fields,
            logistics_feasibility=None,
            constraints=production.constraints,
            recommendation=production.recommendation,
        )
    try:
        plans = _search(client, order, production, boxes_per_pallet, order.last_delivery_date)
        if not plans and order.delivery_terms.max_delay_days:
            plans = _search(
                client,
                order,
                production,
                boxes_per_pallet,
                order.delivery_terms.latest_revised_date,
            )
    except TransportError as exc:
        issues = (str(exc),)
        if isinstance(client.site, SuppliedSite):
            issues = (*issues, "UNVERIFIED_ROUTE")
        return LogisticsResult(
            **fields,
            logistics_feasibility=None,
            constraints=issues,
            recommendation=Recommendation.REVIEW,
        )
    if not plans:
        if isinstance(client.site, SuppliedSite):
            return LogisticsResult(
                **fields,
                logistics_feasibility=None,
                constraints=(*production.constraints, "UNVERIFIED_ROUTE"),
                recommendation=Recommendation.REVIEW,
            )
        return LogisticsResult(
            **fields,
            logistics_feasibility=False,
            constraints=(*production.constraints, "NO_MATCHING_DELIVERY"),
            recommendation=production.recommendation,
        )
    return delivery_options(order, production, client.site.site_id, plans)


def delivery_options(
    order: CommercialResult, production: ProductionResult, site_id: str, plans: list[DeliveryPlan]
) -> LogisticsResult:
    """Bind delivery conditions and approvals to the chosen plan."""
    selected = plans[0]
    constraints = list(production.constraints)
    if selected.delay_days:
        constraints.append("REVISED_DELIVERY_DATE_REQUIRED")
    if len(selected.shipments) > 1:
        constraints.append("SPLIT_CONSENT_REQUIRED")
    return LogisticsResult(
        order_id=order.order_id,
        site_id=site_id,
        last_delivery_date=order.last_delivery_date,
        shipping_included=order.shipping_included,
        logistics_feasibility=not selected.customer_change_required,
        selected=selected,
        alternatives=tuple(plans[1:]),
        constraints=tuple(constraints),
        recommendation=Recommendation.REVIEW
        if selected.overtime_minutes
        else production.recommendation,
    )


def evaluate_logistics_feasibility(
    factory: FactoryRepository, order_id: str
) -> LogisticsResult | CommercialResult | None:
    order = assess_order(factory, order_id)
    if order is None or order.recommendation:
        return order
    production = plan_production(factory, order)
    if isinstance(production, CommercialResult):
        return production
    return delivery_for_production(factory, order, production)


def delivery_for_production(
    factory: FactoryRepository,
    order: CommercialResult,
    production: ProductionResult,
    *,
    context: EvaluationContext | None = None,
) -> LogisticsResult:
    site = context.site if context else factory.get_receiving_site(order.customer_id)
    product = context.product if context else factory.get_product(order.product_id)
    with httpx.Client(base_url=config["TRANSPORT_URL"], timeout=5, trust_env=False) as http:
        return plan_logistics(
            TransportClient(http, site, factory.as_of), order, production, product.boxes_per_pallet
        )
