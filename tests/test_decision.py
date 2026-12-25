from collections import Counter
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.database import read_snapshot
from app.integrations.supplier import QuoteError, SupplierClient
from app.integrations.transport import TransportClient, TransportError
from app.repositories import FactoryRepository
from app.services.commercial import assess_order
from app.services.decision import make_decision
from scripts.audit import Audit
from scripts.capture import state
from scripts.compatibility import check_legacy_orders


@pytest.fixture
def factory():
    with read_snapshot() as db:
        yield FactoryRepository(db)


@pytest.fixture(scope="module")
def results():
    with read_snapshot() as db:
        factory = FactoryRepository(db)
        ids = db.exec_driver_sql(
            "SELECT order_id FROM ordermind.pending_orders ORDER BY order_id"
        ).scalars()
        return {k: make_decision(factory, k) for k in ids}


def test_all_stored_orders_match_mvp_0_1(results):
    payloads = {key: result.model_dump(mode="json") for key, result in results.items()}
    opening = state()
    check_legacy_orders(payloads, opening)
    # A change to an alternative can leave every recommendation unchanged.
    payloads["CMD054"]["alternatives"][0]["unit_price"] = "0.01"
    with pytest.raises(ValueError, match="CMD054 differs from MVP 0.1 in alternatives"):
        check_legacy_orders(payloads, opening)


def test_revised_plan_can_avoid_overtime(factory, results):
    r = results["CMD082"]
    assert r.delivery.overtime_minutes == 120
    assert r.alternatives[0].delivery.overtime_minutes == 0
    assert r.recommendation == "RENEGOTIATE"
    assert r.required_approvals == ("Written buyer consent",)
    Audit(factory).check(r.order_id, r.model_dump(mode="json"))


@pytest.mark.parametrize(
    ("key", "path", "value"),
    [
        ("CMD007", ("variable_cost_mad",), "8070.01"),
        ("CMD001", ("schedule", "operations", 0, "segments", 0, "run_minutes"), 999),
        ("CMD054", ("alternatives", 0, "delivery", "shipments", 0, "quantity"), 1),
        ("CMD006", ("maximum_viable_cost_mad",), "90000.00"),
    ],
)
def test_audit_detects_changed_evidence(factory, results, key, path, value):
    audit = Audit(factory)
    data = results[key].model_dump(mode="json")
    audit.check(key, data)
    node = data
    for name in path[:-1]:
        node = node[name]
    node[path[-1]] = value
    with pytest.raises(AssertionError):
        audit.check(key, data)


def test_snapshot_decisions(results):
    assert Counter(r.recommendation for r in results.values()) == {
        "ACCEPT": 28,
        "RENEGOTIATE": 21,
        "REVIEW": 31,
        "REJECT": 6,
        "NEEDS_CLARIFICATION": 14,
    }
    for r in results.values():
        assert r.justification and r.model_dump_json()
        if r.recommendation == "ACCEPT":
            assert r.commercial_feasibility and r.production_feasibility
            assert r.logistics_feasibility and r.financial_feasibility
            assert not r.required_approvals and not r.alternatives
            assert r.expected_delivery <= r.last_delivery_date
            assert r.margin_ratio >= 15
        elif r.recommendation == "RENEGOTIATE":
            assert r.alternatives and r.required_approvals
            assert not any(
                "manager" in a or "Commercial director" in a for a in r.required_approvals
            )
        elif r.recommendation == "REJECT":
            assert not r.alternatives and not r.required_approvals
        elif r.recommendation == "NEEDS_CLARIFICATION":
            assert r.questions and r.missing_fields and r.delivery is None
        else:
            assert r.constraints or r.required_approvals


def test_revised_terms_are_consistent(results, factory):
    for r in results.values():
        for a in r.alternatives:
            original = assess_order(factory, r.order_id)
            assert (
                r.last_delivery_date
                <= a.last_delivery_date
                <= original.delivery_terms.latest_revised_date
            )
            assert a.unit_price <= r.max_unit_price
            assert a.revenue_mad == a.unit_price * r.quantity
            assert a.margin_ratio >= r.minimum_margin_percent >= 15
            assert a.contribution_margin_mad == a.revenue_mad - a.cost_breakdown.total
            assert a.cost_breakdown.penalties_mad == 0
            assert a.delivery.expected_delivery <= a.last_delivery_date
            assert sum(s.quantity for s in a.delivery.shipments) == r.quantity
            assert all(s.quote.quote_id in a.evidence_ids for s in a.delivery.shipments)
            assert ("PRICE" in a.changes) == (a.unit_price != r.proposed_unit_price)
            assert ("DEADLINE" in a.changes) == (a.last_delivery_date != r.last_delivery_date)
            assert ("SPLIT" in a.changes) == (len(a.delivery.shipments) > 1)
            assert "SPLIT" not in a.changes or original.delivery_terms.split_permitted
            assert a.required_approvals == r.required_approvals
            if a.delivery.overtime_minutes:
                assert r.recommendation == "REVIEW"


def test_stock_example_and_repeatability(results, factory):
    r = results["CMD007"]
    assert r == make_decision(factory, "CMD007")
    assert r.recommendation == "ACCEPT"
    assert (r.available_finished_stock, r.finished_stock_used, r.production_starts) == (
        22000,
        3000,
        0,
    )
    assert r.pallets_required == 3 and r.expected_delivery == date(2027, 3, 9)
    assert (r.revenue_mad, r.variable_cost_mad, r.contribution_margin_mad) == (11970, 8070, 3900)
    assert r.model_dump(mode="json")["margin_ratio"] == "32.58"
    assert make_decision(factory, "unknown") is None


def test_amendment_and_internal_approval(results):
    r = results["CMD001"]
    assert r.recommendation == "REVIEW" and "H00100" in r.evidence_ids
    assert r.cost_breakdown.penalties_mad == 2400
    assert r.last_delivery_date == date(2027, 3, 14)
    assert r.alternatives[0].last_delivery_date == date(2027, 3, 16)
    assert "Plant manager approval for overtime" in r.required_approvals
    assert "Commercial director approval" in results["CMD095"].required_approvals
    assert results["CMD004"].recommendation == "REVIEW"
    assert "INCONCLUSIVE_ALTERNATIVE_SEARCH" in results["CMD004"].constraints


def test_rejection_proofs(results):
    for k in ("CMD006", "CMD011", "CMD024", "CMD049", "CMD078"):
        r = results[k]
        assert r.recommendation == "REJECT"
        assert r.cost_floor_mad > r.maximum_viable_cost_mad
        assert r.maximum_viable_cost_mad == r.quantity * r.max_unit_price * Decimal("0.85")
    r = results["CMD008"]
    assert r.recommendation == "REJECT"
    assert r.checked_through == date(2027, 3, 9)
    assert "INSUFFICIENT_SUPPLY_BY_REQUIRED_DATE" in r.constraints


def test_combined_terms_and_split(results):
    assert results["CMD054"].alternatives[0].changes == ("PRICE", "DEADLINE", "SPLIT")
    r = results["CMD020"]
    assert r.recommendation == "RENEGOTIATE"
    assert len(r.alternatives[0].delivery.shipments) == 4


def test_no_stacked_extensions_or_freight_reset(factory):
    original = assess_order(factory, "CMD001")
    end = original.delivery_terms.latest_revised_date
    offer = assess_order(factory, "CMD001", revised_deadline=end, revised_price=Decimal("6.50"))
    assert offer.freight_allowance_per_unit == original.freight_allowance_per_unit
    assert offer.delivery_terms.latest_revised_date == end
    assert offer.delivery_terms.max_delay_days == 0
    with pytest.raises(ValueError):
        assess_order(factory, "CMD001", revised_deadline=end + timedelta(days=1))


def test_recheck_detects_lost_quote(factory, monkeypatch):
    original = TransportClient.get_transport_quotes
    clients = []

    def disappear(client, *args):
        if not clients:
            clients.append(client)
        if client is not clients[0]:
            raise TransportError("TRANSPORT_SERVICE_UNAVAILABLE")
        return original(client, *args)

    monkeypatch.setattr(TransportClient, "get_transport_quotes", disappear)
    r = make_decision(factory, "CMD050")
    assert r.recommendation == "REVIEW" and not r.alternatives
    assert "TRANSPORT_SERVICE_UNAVAILABLE" in r.constraints


def test_supplier_failure_even_with_firm_receipts(factory, monkeypatch):
    def fail(*args):
        raise QuoteError("SUPPLIER_SERVICE_UNAVAILABLE")

    monkeypatch.setattr(SupplierClient, "discover", fail)
    r = make_decision(factory, "CMD002")
    assert r.recommendation == "REVIEW" and "SUPPLIER_SERVICE_UNAVAILABLE" in r.constraints


def test_minimum_price_rechecked(factory, monkeypatch):
    # Raise the recorded finished-stock cost to force a price increase.
    order = factory.get_order("CMD007").model_copy(update={"max_unit_price": Decimal("5.00")})
    bins = factory.get_inventory_bins(order.product_id)
    monkeypatch.setattr(factory, "get_order", lambda _: order)
    monkeypatch.setattr(
        factory,
        "get_inventory_bins",
        lambda _: [b.model_copy(update={"unit_cost": Decimal("3.40")}) for b in bins],
    )
    result = make_decision(factory, order.order_id)
    assert result.recommendation == "RENEGOTIATE"
    assert result.financial_feasibility is False
    assert result.alternatives[0].unit_price == Decimal("4.00")
    assert result.alternatives[0].margin_ratio == 15
