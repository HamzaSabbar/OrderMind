"""Opening-state acceptance checks against factory rows and simulator catalogs."""

import json
from collections import Counter
from datetime import UTC, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from math import ceil

from app.config import SNAPSHOT
from app.schemas.decision import EvaluationResult
from app.schemas.evaluation import TransportQuote
from scripts.capture import ROOT

DAY = timedelta(days=1)
CENT = Decimal(".01")
ZERO = Decimal(0)


def cents(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def catalog(path, key):
    source = ROOT / "data/OrderMind_MVP/04_external" / path
    return {r[key]: r for r in json.loads(source.read_text(encoding="utf8"), parse_float=Decimal)}


def stock(factory, code, quantity):
    cost = ZERO
    for b in factory.get_inventory_bins(code):
        used = min(quantity, b.physical_quantity - b.reserved_quantity - b.safety_stock)
        assert used >= 0
        cost += used * b.unit_cost
        quantity -= used
    return cost, quantity


class Audit:
    def __init__(self, factory):
        self.factory = factory
        self.offers = catalog("supplier/offers.json", "quote_id")
        self.lanes = catalog("transport/quotes.json", "quote_id")
        self.pools = catalog("transport/capacity_pools.json", "capacity_id")
        self.rates = {row.operation: row for row in factory.get_production_costs()}
        self.rules = {row.rule_id: row.value for row in factory.get_business_rules()}
        self.minimum = max(Decimal("0.15"), self.rules["minimum_contribution_margin"])
        self.counts = Counter()
        self.catalog_slots = {}
        self.setups = {}

    def materials(self, r, plan):
        supply = plan.schedule.supply
        raw = inbound = ZERO
        gaps = {}
        for item in self.factory.get_bill_of_materials(r.product_id):
            cost, gap = stock(
                self.factory, item.material_id, item.quantity_per_unit * r.production_starts
            )
            raw += cost
            gaps[item.material_id] = gap
        assert raw == supply.stock_cost_mad
        arrivals = [SNAPSHOT.date()]
        seen = set()
        for receipt in supply.receipts:
            po = receipt.purchase_order_id
            source = next(
                x
                for x in self.factory.get_firm_receipts(receipt.material_id)
                if x.purchase_order_id == po
            )
            assert po in plan.evidence_ids and po not in seen
            seen.add(po)
            assert 0 < receipt.quantity_used <= source.unallocated
            assert (
                receipt.unit_price == source.unit_price
                and receipt.expected_arrival_date == source.expected_arrival_date
            )
            arrivals.append(source.expected_arrival_date)
            gaps[source.material_id] -= receipt.quantity_used
            raw += receipt.quantity_used * source.unit_price
        for purchase in supply.purchases:
            q = purchase.quote
            source = self.offers[q.quote_id]
            assert q.quote_id in plan.evidence_ids and q.capacity_id not in seen
            seen.add(q.capacity_id)
            assert q.issued_at <= SNAPSHOT < q.valid_until
            assert source["material_id"] == q.material_id and source["capacity_id"] == q.capacity_id
            assert (
                source["minimum_order_quantity"]
                <= q.requested_quantity
                <= source["available_quantity"]
            )
            assert source["expected_arrival_date"] == q.expected_arrival_date.isoformat()
            assert (
                source["unit_price"] == q.unit_price and source["delivery_cost"] == q.delivery_cost
            )
            assert 0 < purchase.quantity_used <= q.requested_quantity
            assert q.total_cost == q.requested_quantity * q.unit_price + q.delivery_cost
            gaps[q.material_id] -= purchase.quantity_used
            raw += purchase.quantity_used * q.unit_price
            inbound += q.delivery_cost
            arrivals.append(q.expected_arrival_date)
        assert not any(gaps.values()) and max(arrivals) == supply.ready_date
        return raw, inbound

    def machines(self, r, plan):
        schedule = plan.schedule
        routes = {
            (x.operation_sequence, x.machine_id): x
            for x in self.factory.get_production_routing(r.product_id)
        }
        assert [o.operation_sequence for o in schedule.operations] == [1, 2, 3]
        ready = datetime.combine(schedule.supply.ready_date, time.min, UTC)
        machine = regular = overtime = ZERO
        daily = Counter()
        for op in schedule.operations:
            mid = op.machine_id
            route = routes[op.operation_sequence, mid]
            assert route.status == "operational" and route.operation == op.operation
            if mid not in self.catalog_slots:
                self.catalog_slots[mid] = self.factory.get_machine_schedule(mid)
                self.setups[mid] = {
                    (s.previous_product, s.next_product): s.setup_minutes
                    for s in self.factory.get_setup_times(mid)
                }
            calendar = self.catalog_slots[mid]
            slots = {s.slot_id: s for s in calendar}
            first = calendar.index(slots[op.segments[0].slot_id])
            prev = next((s for s in reversed(calendar[:first]) if s.status == "booked"), None)
            following = next((s for s in calendar[first:] if s.status == "booked"), None)
            setup = self.setups[mid][prev.product_id, r.product_id] if prev else 30
            restore = (
                max(
                    0,
                    self.setups[mid][r.product_id, following.product_id] - following.setup_minutes,
                )
                if following
                else 0
            )
            assert sum(s.setup_minutes for s in op.segments) == setup
            assert sum(s.restoration_minutes for s in op.segments) == restore
            assert sum(s.run_minutes for s in op.segments) == ceil(
                r.production_starts * 60 / route.production_rate
            )
            assert op.start >= ready
            minutes = ot = 0
            end = None
            completion = None
            for s in op.segments:
                slot = slots[s.slot_id]
                assert s.slot_id in plan.evidence_ids and slot.status in ("available", "overtime")
                assert s.machine_id == mid and s.work_date == slot.work_date
                assert slot.start_time <= s.start_time < s.end_time <= slot.end_time
                start = datetime.combine(s.work_date, s.start_time, UTC)
                if end is None:
                    assert start == op.start
                elif start != end:
                    assert (
                        end.hour in (16, 18)
                        and start.date() == end.date() + DAY
                        and start.time() == time(8)
                    )
                    self.counts["overnight pauses"] += 1
                end = datetime.combine(s.work_date, s.end_time, UTC)
                n = s.setup_minutes + s.run_minutes + s.restoration_minutes
                assert end - start == timedelta(minutes=n)
                if s.run_minutes:
                    completion = end - timedelta(minutes=s.restoration_minutes)
                assert s.overtime_minutes == (n if slot.status == "overtime" else 0)
                daily[mid, s.work_date] += s.overtime_minutes
                minutes += n
                ot += s.overtime_minutes
                self.counts["machine segments"] += 1
            assert completion == op.completion
            ready = completion
            for slot in calendar:
                if slot.status in ("booked", "maintenance"):
                    assert (
                        datetime.combine(slot.work_date, slot.end_time, UTC) <= op.start
                        or datetime.combine(slot.work_date, slot.start_time, UTC) >= end
                    )
            rate = self.rates[op.operation]
            machine += route.hourly_cost * minutes / 60
            regular += rate.regular_labor_per_hour * (minutes - ot) / 60
            overtime += rate.overtime_labor_per_hour * ot / 60
        assert max(daily.values()) <= self.rules["maximum_overtime"] * 60
        assert schedule.overtime_minutes == plan.delivery.overtime_minutes
        # The top-level approvals follow the recommended action. The opening
        # delivery can require overtime that a revised offer avoids (CMD082).
        manager = "Plant manager approval for overtime"
        assert (manager in plan.delivery.required_approvals) == bool(schedule.overtime_minutes)
        if plan is not r or not r.alternatives:
            assert (manager in plan.required_approvals) == bool(schedule.overtime_minutes)
        return machine, regular, overtime

    def freight(self, r, plan, site):
        delivery = plan.delivery
        assert sum(d.quantity for d in delivery.shipments) == r.quantity
        assert sum(d.stock_quantity for d in delivery.shipments) == r.finished_stock_used
        assert (
            delivery.ready_for_full_pickup
            == (plan.schedule.completion.date() if plan.schedule else SNAPSHOT.date()) + DAY
        )
        windows = []
        pools = Counter()
        per = self.factory.get_product(r.product_id).boxes_per_pallet
        for drop in delivery.shipments:
            q = drop.quote
            assert q.quote_id in plan.evidence_ids
            assert q.availability and q.destination == site.city and q.origin == "Casablanca"
            assert q.issued_at <= SNAPSHOT < q.valid_until
            assert 0 <= drop.stock_quantity <= drop.quantity and drop.quantity > 0
            if drop.stock_quantity < drop.quantity:
                assert q.pickup_date >= delivery.ready_for_full_pickup
            n = ceil(drop.quantity / per)
            assert n == q.quoted_pallets <= site.max_pallets_per_drop
            pools[q.capacity_id] += n
            assert pools[q.capacity_id] <= self.pools[q.capacity_id]["available_capacity"]
            lane = TransportQuote.model_validate(self.lanes[q.quote_id])
            assert q == lane.model_copy(
                update={
                    "quoted_pallets": n,
                    "transportation_cost": lane.dispatch_cost + n * lane.price_per_pallet,
                }
            )
            start = datetime.combine(q.expected_arrival, q.arrival_time, UTC)
            assert (
                SNAPSHOT.date() < q.pickup_date
                and datetime.combine(q.pickup_date, q.pickup_time, UTC) < start
            )
            assert str(start.isoweekday()) in site.weekday_mask
            assert start + timedelta(minutes=site.unloading_minutes) == drop.unloading_complete
            assert site.opens_at <= start.time() and drop.unloading_complete <= datetime.combine(
                start.date(), site.closes_at, UTC
            )
            assert all(start >= b or drop.unloading_complete <= a for a, b in windows)
            windows.append((start, drop.unloading_complete))
            if site.appointment_required:
                assert start - SNAPSHOT >= timedelta(hours=site.notice_hours)
            assert {
                "Tail lift required": q.tail_lift,
                "Covered vehicles only": q.covered_vehicle,
                "No articulated trucks": not q.articulated,
                "Rear unloading only": q.rear_unloading,
                "Pallet label required": True,
            }[site.delivery_restrictions]
            self.counts["shipments"] += 1
        return delivery.transportation_cost_mad if r.shipping_included else ZERO

    def cost(self, r, plan, site, contract, stock_cost, limit):
        delivery = plan.delivery
        assert bool(plan.schedule) == bool(r.production_starts)
        assert {r.order_id, r.product_id, site.site_id}.issubset(plan.evidence_ids)
        if plan.schedule:
            raw, inbound = self.materials(r, plan)
            machine, labor, ot = self.machines(r, plan)
            self.counts["production schedules"] += 1
        else:
            raw = inbound = machine = labor = ot = ZERO
        freight = self.freight(r, plan, site)
        delay = max(0, (delivery.expected_delivery - plan.last_delivery_date).days)
        assert delay == delivery.delay_days
        penalty = delay * contract.daily_penalty if contract else ZERO
        components = {
            "finished_goods_mad": stock_cost,
            "raw_materials_mad": raw,
            "procurement_freight_mad": inbound,
            "machine_cost_mad": machine,
            "labor_mad": labor,
            "overtime_labor_mad": ot,
            "delivery_cost_charged_to_margin_mad": freight,
            "penalties_mad": penalty,
        }
        assert plan.cost_breakdown.model_dump() == {k: cents(v) for k, v in components.items()}
        total = sum(components.values())
        price = r.proposed_unit_price if plan is r else plan.unit_price
        revenue = r.quantity * price
        margin = revenue - total
        assert cents(total) == plan.variable_cost_mad and cents(revenue) == plan.revenue_mad
        assert (
            cents(margin) == plan.contribution_margin_mad
            and cents(100 * margin / revenue) == plan.margin_ratio
        )
        if sum(plan.cost_breakdown.model_dump().values()) != plan.variable_cost_mad:
            self.counts["component rounding differences"] += 1
        assert delivery.expected_delivery <= limit
        split = len(delivery.shipments) > 1
        if split and contract:
            assert contract.split_delivery_allowed and r.quantity > contract.split_above_units
        if delay or split or plan.last_delivery_date != r.last_delivery_date:
            approval = contract.approval_requirements if contract else "Written buyer consent"
            assert approval in plan.required_approvals or approval in delivery.required_approvals
        if plan is r:
            assert r.financial_feasibility == (margin >= self.minimum * revenue)
            assert r.logistics_feasibility == (not delay and not split)
            assert (
                r.expected_delivery == delivery.expected_delivery
                and r.pallets_required == delivery.pallets_required
            )
            self.counts["opening costed plans"] += 1
        else:
            assert margin >= self.minimum * revenue and price <= r.max_unit_price
            assert not delay and r.last_delivery_date <= plan.last_delivery_date <= limit
            changes = set()
            if price != r.proposed_unit_price:
                changes.add("PRICE")
                assert "Buyer agreement to revised price" in plan.required_approvals
            if plan.last_delivery_date != r.last_delivery_date:
                changes.add("DEADLINE")
            if split:
                changes.add("SPLIT")
            assert changes and changes == set(plan.changes)
            assert plan.required_approvals == r.required_approvals
            self.counts["rechecked alternatives"] += 1

    def rejection(self, r, limit, stock_cost):
        assert r.checked_through == limit and not r.alternatives
        floor = stock_cost
        insufficient = False
        if r.production_starts:
            for item in self.factory.get_bill_of_materials(r.product_id):
                code = item.material_id
                cost, gap = stock(self.factory, code, item.quantity_per_unit * r.production_starts)
                floor += cost
                if not gap:
                    continue
                sources = [
                    (po.unit_price, po.unallocated)
                    for po in self.factory.get_firm_receipts(code)
                    if po.expected_arrival_date < limit
                ]
                sources.extend(
                    (q["unit_price"], q["available_quantity"])
                    for q in self.offers.values()
                    if q["material_id"] == code
                    and q["expected_arrival_date"] < limit.isoformat()
                    and datetime.fromisoformat(q["issued_at"])
                    <= SNAPSHOT
                    < datetime.fromisoformat(q["valid_until"])
                )
                if sum(n for _, n in sources) < gap:
                    insufficient = True
                elif sources:
                    floor += gap * min(price for price, _ in sources)
        if insufficient:
            assert "INSUFFICIENT_SUPPLY_BY_REQUIRED_DATE" in r.constraints
            self.counts["supply rejections"] += 1
        else:
            cap = r.max_unit_price * r.quantity * (1 - self.minimum)
            assert "MARGIN_UNREACHABLE_WITHIN_BUDGET" in r.constraints and floor > cap
            assert cents(floor) == r.cost_floor_mad and cents(cap) == r.maximum_viable_cost_mad
            self.counts["margin rejections"] += 1

    def check(self, key, payload):
        # Recreate computed fields and compare the complete serialized response.
        r = EvaluationResult.model_validate(payload, extra="ignore")
        assert r.model_dump(mode="json") == payload
        order = self.factory.get_order(key)
        assert r.order_id == key and order.quantity == r.quantity and r.justification
        assert (
            r.last_delivery_date
            == order.delivery_deadline - (0 if order.deadline_inclusive else 1) * DAY
        )
        assert (order.proposed_unit_price, order.max_unit_price, order.shipping_included) == (
            r.proposed_unit_price,
            r.max_unit_price,
            r.shipping_included,
        )
        if r.recommendation == "NEEDS_CLARIFICATION":
            missing = {
                name
                for name in ("product_id", "max_unit_price", "shipping_included")
                if getattr(order, name) is None
            }
            assert missing and missing == set(r.missing_fields) and len(r.questions) == len(missing)
            assert not r.delivery and not r.alternatives and r.financial_feasibility is None
            return r
        assert not r.missing_fields
        if order.product_resolution == "previous_order":
            history = max(
                (
                    h
                    for h in self.factory.get_order_history(order.customer_id)
                    if h.order_date <= order.received_at.date()
                ),
                key=lambda h: (h.order_date, h.history_id),
            )
            assert history.product_id == r.product_id and history.history_id in r.evidence_ids
        else:
            assert r.product_id == order.product_id
        site = self.factory.get_receiving_site(order.customer_id)
        contract = self.factory.get_contract_constraints(order.customer_id)
        days = int(self.rules["maximum_postponement"])
        limit = r.last_delivery_date + DAY * (
            min(days, contract.max_delay_days) if contract else days
        )
        available = self.factory.get_available_inventory(r.product_id)
        assert (
            available.physical_quantity - available.safety_stock - available.reserved_quantity
            == r.available_finished_stock
        )
        stock_cost, gap = stock(self.factory, r.product_id, r.quantity)
        assert (
            r.finished_stock_used == min(r.available_finished_stock, r.quantity) == r.quantity - gap
        )
        assert gap == r.quantity_to_manufacture and r.production_starts == ceil(
            gap / (1 - self.rules["production_loss_rate"])
        )
        pricing = self.factory.get_customer_pricing(order.customer_id, r.product_id)
        freight = (
            max(ZERO, r.proposed_unit_price - pricing.negotiated_price)
            if r.shipping_included
            else ZERO
        )
        floor = pricing.standard_price * (1 - self.rules["maximum_discount"]) + freight
        assert r.commercial_feasibility == (floor <= r.proposed_unit_price <= r.max_unit_price)
        assert r.minimum_margin_percent == self.minimum * 100
        if r.delivery:
            self.cost(r, r, site, contract, stock_cost, limit)
        else:
            assert r.financial_feasibility is None and not r.cost_breakdown
        for a in r.alternatives:
            self.cost(r, a, site, contract, stock_cost, limit)
            assert ("Commercial director approval" in a.required_approvals) == (
                a.unit_price < floor
            )
        if r.recommendation == "ACCEPT":
            assert all(
                (
                    r.commercial_feasibility,
                    r.production_feasibility,
                    r.logistics_feasibility,
                    r.financial_feasibility,
                )
            )
            assert not r.constraints and not r.required_approvals and not r.alternatives
        elif r.recommendation == "RENEGOTIATE":
            assert r.alternatives and r.required_approvals
            assert all(
                a.unit_price >= floor and not a.delivery.overtime_minutes for a in r.alternatives
            )
        elif r.recommendation == "REJECT":
            self.rejection(r, limit, stock_cost)
        else:
            internal = {"Commercial director approval", "Plant manager approval for overtime"}
            if internal.intersection(r.required_approvals):
                self.counts["reviews for internal approval"] += 1
            else:
                assert "INCONCLUSIVE_ALTERNATIVE_SEARCH" in r.constraints and not r.alternatives
                self.counts["inconclusive searches"] += 1
        return r
