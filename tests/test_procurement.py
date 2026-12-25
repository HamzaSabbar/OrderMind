from datetime import date
from decimal import Decimal

import httpx
import pytest

from app.database import read_snapshot
from app.integrations.supplier import SupplierClient
from app.repositories import FactoryRepository
from app.services.inventory import assess_inventory
from app.services.procurement import assess_procurement, evaluate_procurement_feasibility


@pytest.fixture
def factory():
    with read_snapshot() as connection:
        yield FactoryRepository(connection)


def test_no_supplier_needed(factory, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Unnecessary supplier lookup")

    monkeypatch.setattr(httpx.Client, "get", unexpected)
    assert assess_procurement(factory, "CMD007").production_starts == 0
    ready = assess_procurement(factory, "CMD001")
    assert ready.options[0].ready_date == date(2027, 3, 7)
    assert ready.options[0].purchase_total_mad == 0
    assert assess_procurement(factory, "CMD015").recommendation == "NEEDS_CLARIFICATION"
    assert assess_procurement(factory, "missing") is None


def test_early_purchase_and_waiting(factory):
    result = assess_procurement(factory, "CMD002")
    early, wait = result.options
    assert early.ready_date == date(2027, 3, 11)
    assert early.purchases[0].quote.supplier_id == "SUP001"
    assert early.purchases[0].quantity_used == 4731
    assert early.purchase_total_mad == Decimal("49066.96")
    assert early.inbound_freight_mad == 1000
    assert [r.purchase_order_id for r in early.receipts] == ["PO025", "PO026"]
    assert wait.ready_date == date(2027, 3, 12)
    assert not wait.purchases
    assert wait.landed_cost_mad == assess_inventory(factory, "CMD002").allocated_material_cost_mad
    assert early.landed_cost_mad - wait.landed_cost_mad == Decimal("7102.99")
    assert assess_procurement(factory, "CMD002", date(2027, 3, 11)).options == (early,)


def test_combined_supplier_capacity_on_later_hypothetical_date(factory):
    original = assess_procurement(factory, "CMD008")
    assert original.required_date == date(2027, 3, 7)
    assert original.shortages_by_required_date == {"P07": 36721}
    assert original.procurement_feasibility is False
    assert original.recommendation is None
    assert not assess_procurement(factory, "CMD008", date(2027, 3, 12)).options
    later = assess_procurement(factory, "CMD008", date(2027, 3, 13))
    (option,) = later.options
    assert [(p.quote.supplier_id, p.quote.requested_quantity) for p in option.purchases] == [
        ("SUP001", 12000),
        ("SUP002", 12221),
    ]
    assert option.inbound_freight_mad == 2500
    assert option.purchase_total_mad == Decimal("248707.57")
    assert len({p.quote.capacity_id for p in option.purchases}) == 2
    assert assess_procurement(factory, "CMD008") == original


def run_mock(plan, handler):
    with httpx.Client(
        base_url="http://supplier.test", transport=httpx.MockTransport(handler)
    ) as http:
        return evaluate_procurement_feasibility(plan, date(2027, 3, 13), SupplierClient(http))


def test_failed_quote_keeps_waiting_evidence(factory):
    def fail(request):
        raise httpx.ReadTimeout("timeout", request=request)

    report = run_mock(assess_inventory(factory, "CMD002"), fail)
    assert report.recommendation == "REVIEW"
    assert report.options[0].ready_date == date(2027, 3, 12)
    assert not report.options[0].purchases


@pytest.mark.parametrize(
    "failure",
    ["timeout", "malformed", "unavailable", "expired", "wrong_cost", "changed", "duplicate_pool"],
)
def test_uncertain_supply_goes_to_review(factory, failure):
    plan = assess_inventory(factory, "CMD008")

    def lookup(request):
        assert request.method == "GET"
        assert request.url.path == "/get_supplier_availability"
        if failure == "timeout":
            raise httpx.ConnectTimeout("timeout", request=request)
        if failure == "unavailable":
            return httpx.Response(503)
        if failure == "malformed":
            return httpx.Response(200, json=[{"invalid": True}])
        n = int(request.url.params["quantity"])
        row = offer(n)
        if failure == "expired":
            row["valid_until"] = "2027-03-07T08:00:00Z"
        if failure == "wrong_cost":
            row["total_cost"] = 0
        if failure == "changed" and n != 1000:
            return httpx.Response(200, json=[])
        if failure == "duplicate_pool":
            return httpx.Response(200, json=[row, {**row, "quote_id": "different"}])
        return httpx.Response(200, json=[row])

    result = run_mock(plan, lookup)
    assert result.recommendation == "REVIEW"
    assert result.procurement_feasibility is None
    assert not result.options


def offer(n):
    return {
        "quote_id": "SQ1",
        "supplier_id": "S1",
        "supplier_name": "Test",
        "capacity_id": "pool",
        "material_id": "P07",
        "unit": "sheet",
        "available_quantity": 30000,
        "minimum_order_quantity": 1000,
        "unit_price": 10,
        "delivery_cost": 100,
        "lead_time_days": 6,
        "expected_arrival_date": "2027-03-13",
        "quote_validity_hours": 24,
        "issued_at": "2027-03-07T08:00:00Z",
        "valid_until": "2027-03-08T08:00:00Z",
        "currency": "MAD",
        "requested_quantity": n,
        "total_cost": 10 * n + 100,
    }


@pytest.mark.parametrize(("gap", "purchased"), [("42", 1000), ("1000.25", 1001)])
def test_minimum_and_surplus_are_not_charged_as_consumption(factory, gap, purchased):
    plan = assess_inventory(factory, "CMD008")
    board = next(m for m in plan.materials if m.material_id == "P07")
    board = board.model_copy(
        update={"quantity": board.available_stock + Decimal(gap), "receipts": ()}
    )
    plan = plan.model_copy(update={"materials": (board,)})

    def lookup(request):
        assert request.method == "GET"
        return httpx.Response(200, json=[offer(int(request.url.params["quantity"]))])

    (option,) = run_mock(plan, lookup).options
    (purchase,) = option.purchases
    assert purchase.quote.requested_quantity == purchased
    assert purchase.surplus == purchased - Decimal(gap)
    assert option.purchase_total_mad == purchased * 10 + 100
    assert option.landed_cost_mad == option.stock_cost_mad + Decimal(gap) * 10 + 100
