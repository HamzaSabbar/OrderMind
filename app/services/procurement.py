"""Compare waiting for receipts with verified purchases at each supply change."""

from datetime import date, timedelta
from decimal import Decimal
from itertools import combinations
from math import ceil

import httpx

from app.config import config
from app.integrations.supplier import QuoteError, SupplierClient
from app.repositories import FactoryRepository
from app.schemas.commercial import CommercialResult
from app.schemas.evaluation import Recommendation, SupplierQuote
from app.schemas.inventory import InventoryPlan
from app.schemas.procurement import ProcurementResult, Purchase, SupplyOption
from app.services.commercial import assess_order
from app.services.inventory import InventoryDataError, plan_inventory


def calculate_procurement_shortage(plan: InventoryPlan, day: date) -> dict[str, Decimal]:
    if day < plan.snapshot_date:
        raise ValueError("Supply dates must be on or after the opening snapshot")
    return {m.material_id: gap for m in plan.materials if (gap := m.shortage_on(day))}


def compare_supplier_offers(
    shortage: Decimal, offers: list[SupplierQuote]
) -> list[tuple[SupplierQuote, int]]:
    """Minimize full purchase spend including fixed freight for a given date.

    For each subset, satisfy its minimums first. Additional units have linear
    prices, so filling the cheapest remaining capacity first minimizes spend.
    """
    if shortage <= 0:
        return []
    if len(offers) > 10:
        raise QuoteError("SUPPLIER_SEARCH_LIMIT")
    ordered = sorted(offers, key=lambda q: (q.unit_price, q.expected_arrival_date, q.quote_id))
    best = None
    result = []
    for size in range(1, len(ordered) + 1):
        for group in combinations(ordered, size):
            if len({q.capacity_id for q in group}) != size:
                continue
            left = max(0, ceil(shortage) - sum(q.minimum_order_quantity for q in group))
            candidate = []
            for q in group:
                extra = min(left, q.available_quantity - q.minimum_order_quantity)
                candidate.append((q, q.minimum_order_quantity + extra))
                left -= extra
            if left:
                continue
            total = sum(q.unit_price * n + q.delivery_cost for q, n in candidate)
            key = (
                total,
                max(q.expected_arrival_date for q in group),
                size,
                tuple(q.quote_id for q in group),
            )
            if best is None or key < best:
                best, result = key, candidate
    return result


def _option(
    plan: InventoryPlan, day: date, offers: dict[str, list[SupplierQuote]], client: SupplierClient
) -> SupplyOption | None:
    purchases = []
    pools = set()
    for item, gap in calculate_procurement_shortage(plan, day).items():
        choice = compare_supplier_offers(
            gap, [q for q in offers[item] if q.expected_arrival_date <= day]
        )
        if not choice:
            return None
        for offer, quantity in choice:
            if offer.capacity_id in pools:
                raise QuoteError("SHARED_SUPPLIER_CAPACITY")
            pools.add(offer.capacity_id)
            quote = client.verify(offer, quantity, day)
            used = min(gap, quantity)
            purchases.append(Purchase(quote=quote, quantity_used=used))
            gap -= used
    # Phase 4 may allocate later receipts. Exclude those displaced by early purchases.
    receipts = tuple(
        r
        for m in plan.materials
        for r in m.receipts
        if r.quantity_used and r.expected_arrival_date <= day
    )
    ready = max(
        [plan.snapshot_date]
        + [r.expected_arrival_date for r in receipts]
        + [p.quote.expected_arrival_date for p in purchases]
    )
    return SupplyOption(
        ready_date=ready,
        receipts=receipts,
        purchases=tuple(purchases),
        stock_cost_mad=sum((b.cost_mad for m in plan.materials for b in m.bins), Decimal(0)),
    )


def evaluate_procurement_feasibility(
    plan: InventoryPlan, required_date: date, client: SupplierClient
) -> ProcurementResult:
    gaps = calculate_procurement_shortage(plan, required_date)
    common = {
        "order_id": plan.order_id,
        "required_date": required_date,
        "production_starts": plan.production_starts,
        "shortages_by_required_date": gaps,
    }
    if not plan.production_starts:
        return ProcurementResult(**common, procurement_feasibility=True)
    # Only check suppliers if a material is missing at opening. Each arrival
    # can change the earliest date or the price of a complete batch.
    dates = {plan.snapshot_date}
    offers = {}
    options = []
    try:
        for m in plan.materials:
            if not m.opening_shortage:
                continue
            dates.update(
                r.expected_arrival_date
                for r in m.receipts
                if r.quantity_used and r.expected_arrival_date <= required_date
            )
            offers[m.material_id] = client.discover(m.material_id, m.unit, required_date)
            dates.update(q.expected_arrival_date for q in offers[m.material_id])
        for day in sorted(dates):
            option = _option(plan, day, offers, client)
            if option and option not in options:
                options.append(option)
    except QuoteError as exc:
        # A fully covered wait option remains valid even if expedited quotes fail.
        if not gaps:
            wait = _option(plan, required_date, {}, client)
            return ProcurementResult(
                **common,
                procurement_feasibility=True,
                options=(wait,),
                constraints=(str(exc),),
                recommendation=Recommendation.REVIEW,
            )
        return ProcurementResult(
            **common,
            procurement_feasibility=None,
            constraints=(str(exc),),
            recommendation=Recommendation.REVIEW,
        )
    # Optimistic bound for this cutoff. Ignore inbound freight and allow the
    # cheapest eligible source to cover the entire gap regardless of capacity.
    floor = Decimal(0)
    evidence = []
    for m in plan.materials:
        floor += sum(b.cost_mad for b in m.bins)
        evidence.extend(b.item_id for b in m.bins)
        if m.opening_shortage and options:
            prices = [
                (r.unit_price, r.purchase_order_id)
                for r in m.receipts
                if r.unallocated and r.expected_arrival_date <= required_date
            ]
            prices.extend((q.unit_price, q.quote_id) for q in offers[m.material_id])
            price, source = min(prices)
            floor += m.opening_shortage * price
            evidence.append(source)
    options.sort(key=lambda o: (o.ready_date, o.landed_cost_mad, o.purchase_total_mad))
    return ProcurementResult(
        **common,
        procurement_feasibility=bool(options),
        material_cost_floor_mad=floor if options else None,
        floor_evidence_ids=tuple(evidence),
        options=tuple(options),
        constraints=() if options else ("INSUFFICIENT_SUPPLY_BY_REQUIRED_DATE",),
    )


def assess_procurement(
    factory: FactoryRepository, order_id: str, required_date: date | None = None
) -> ProcurementResult | CommercialResult | None:
    order = assess_order(factory, order_id)
    if order is None or order.recommendation:
        return order
    try:
        plan = plan_inventory(factory, order)
    except InventoryDataError as exc:
        return order.model_copy(
            update={
                "recommendation": Recommendation.REVIEW,
                "constraints": (*order.constraints, str(exc)),
            }
        )
    # Optimistic outer bound only. Phase 6 will supply actual production targets.
    target = required_date or order.last_delivery_date - timedelta(days=1)
    return supply_for_plan(factory, plan, target)


def supply_for_plan(
    factory: FactoryRepository, plan: InventoryPlan, target: date
) -> ProcurementResult:
    with httpx.Client(base_url=config["SUPPLIER_URL"], timeout=5, trust_env=False) as http:
        return evaluate_procurement_feasibility(plan, target, SupplierClient(http, factory.as_of))
