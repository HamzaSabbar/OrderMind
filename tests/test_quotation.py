"""Verify price sources, freight, approvals, commercial revisions and historical isolation."""

from datetime import date
from decimal import Decimal

import pytest

from app.database import read_snapshot
from app.integrations.transport import TransportClient, TransportError
from app.repositories import FactoryRepository
from app.schemas.request import OrderRequest
from app.services.buyers import FIRST_ORDER_APPROVAL
from app.services.evaluation import evaluate_draft, evaluate_order, evaluate_request
from app.services.quotation import freight_per_unit
from app.workspace.database import workspace_engine
from app.workspace.repository import WorkspaceRepository


def as_new_request(order_id):
    with read_snapshot() as db:
        order = FactoryRepository(db).get_order(order_id)
    return OrderRequest.from_order(order).model_dump(mode="json")


@pytest.fixture
def order():
    data = as_new_request("CMD007")
    data["commercial"] = {
        "pricing_mode": "AUTOMATIC",
        "max_unit_price": "4.35",
        "shipping_included": True,
    }
    return data


@pytest.mark.parametrize(
    ("cost", "expected"), [("0", "0.00"), ("300", "0.10"), ("300.01", "0.11"), ("381.83", "0.13")]
)
def test_round_once_up_to_one_centime(cost, expected):
    assert freight_per_unit(Decimal(cost), 3000) == Decimal(expected)


def test_verified_price_and_actual_freight_are_distinct(order):
    result = evaluate_request(order)
    quote = result.quotation
    assert result.recommendation == "ACCEPT" and result.expected_delivery == date(2027, 3, 9)
    assert quote.factory_price_source == "NEGOTIATED"
    assert quote.pricing_mode == "AUTOMATIC" and quote.manual_unit_price is None
    assert quote.base_factory_unit_price == quote.effective_factory_unit_price == Decimal("3.99")
    assert (
        quote.transportation_cost_mad
        == result.delivery.transportation_cost_mad
        == Decimal("381.83")
    )
    assert quote.freight_allowance_per_unit == Decimal("0.13")
    assert (
        quote.selling_unit_price
        == quote.suggested_unit_price
        == result.proposed_unit_price
        == Decimal("4.12")
    )
    assert result.revenue_mad == 12360 and result.variable_cost_mad == Decimal("8451.83")
    assert result.cost_breakdown.delivery_cost_charged_to_margin_mad == Decimal("381.83")
    assert result.model_dump(mode="json")["margin_ratio"] == "31.62"
    assert quote.carrier_quote_ids == ("TQ0007",)
    assert order["commercial"].get("proposed_unit_price") is None


def test_separate_freight_is_visible_but_excluded(order):
    order["commercial"]["shipping_included"] = False
    result = evaluate_request(order)
    quote = result.quotation
    assert (
        quote.transportation_cost_mad == Decimal("381.83") and quote.freight_allowance_per_unit == 0
    )
    assert result.proposed_unit_price == quote.suggested_unit_price == Decimal("3.99")
    assert result.cost_breakdown.delivery_cost_charged_to_margin_mad == 0
    assert result.revenue_mad == 11970 and result.variable_cost_mad == 8070


def test_standard_price_and_first_order_approval(order):
    order["customer"] = {"type": "PROSPECT", "company_name": "First order"}
    order["delivery"]["receiving_site"] = {
        "address": "Warehouse 5",
        "receiving_days": [1, 2, 3, 4, 5, 6],
        "opens_at": "09:00",
        "closes_at": "16:00",
        "unloading_minutes": 90,
        "max_pallets_per_drop": 32,
        "appointment_required": True,
        "notice_hours": 24,
        "vehicle_restrictions": ["Tail lift required"],
    }
    result = evaluate_request(order)
    assert result.recommendation == "REVIEW" and result.financial_feasibility
    assert result.required_approvals == (FIRST_ORDER_APPROVAL,)
    assert result.quotation.factory_price_source == "SKU_STANDARD"
    assert result.quotation.base_factory_unit_price == Decimal("4.09")
    assert result.proposed_unit_price == Decimal("4.22")


@pytest.mark.parametrize(("price", "status"), [("3.82", "ACCEPT"), ("3.81", "REVIEW")])
def test_manual_override_uses_verified_freight_for_discount(order, price, status):
    order["commercial"].update(pricing_mode="MANUAL", proposed_unit_price=price)
    result = evaluate_request(order)
    quote = result.quotation
    assert result.recommendation == status
    assert quote.selling_unit_price == quote.manual_unit_price == Decimal(price)
    assert quote.suggested_unit_price == Decimal("4.12")
    assert quote.effective_factory_unit_price == Decimal(price) - Decimal("0.13")
    assert quote.minimum_authorized_factory_price == Decimal("3.69")
    assert ("Commercial director approval" in result.required_approvals) == (status == "REVIEW")


def test_budget_is_not_opening_price(order):
    order["commercial"]["max_unit_price"] = "4.00"
    result = evaluate_request(order)
    assert result.recommendation == "RENEGOTIATE" and not result.quotation.within_budget
    assert result.proposed_unit_price == Decimal("4.12") and result.revenue_mad == 12360
    (offer,) = result.alternatives
    assert offer.unit_price == offer.quotation.selling_unit_price == Decimal("4.00")
    assert offer.revenue_mad == 12000 and offer.quotation.within_budget
    assert offer.quotation.suggested_unit_price == Decimal("4.12")
    assert offer.changes == ("PRICE",)
    assert result.model_dump(mode="json")["alternatives"][0]["quotation"]["carrier_quote_ids"] == [
        "TQ0007"
    ]


def test_margin_recheck_keeps_manual_input_and_prices_revision(order):
    order["commercial"].update(pricing_mode="MANUAL", proposed_unit_price="3.10")
    result = evaluate_request(order)
    assert result.financial_feasibility is False
    (offer,) = result.alternatives
    assert offer.quotation.manual_unit_price == result.proposed_unit_price == Decimal("3.10")
    assert offer.unit_price == Decimal("3.82") and offer.margin_ratio >= 15
    assert offer.quotation.effective_factory_unit_price == Decimal("3.69")
    assert "Commercial director approval" not in offer.required_approvals


def test_freight_can_prove_no_single_drop_reaches_margin(order):
    order["commercial"]["max_unit_price"] = "3.20"
    result = evaluate_request(order)
    assert result.recommendation == "REJECT" and not result.alternatives
    assert "MARGIN_UNREACHABLE_WITHIN_BUDGET" in result.constraints
    assert result.cost_floor_mad == Decimal("8451.83") > result.maximum_viable_cost_mad == 8160
    assert result.checked_through == date(2027, 3, 22)


def test_split_charges_are_summed_and_the_revised_price_is_independent():
    data = as_new_request("CMD054")
    data["commercial"].update(pricing_mode="AUTOMATIC", proposed_unit_price=None)
    result = evaluate_request(data)
    assert result.proposed_unit_price == Decimal("19.50")
    (offer,) = result.alternatives
    assert offer.changes == ("PRICE", "DEADLINE", "SPLIT")
    for path in (result, offer):
        quote = path.quotation
        assert quote.carrier_quote_ids == tuple(s.quote.quote_id for s in path.delivery.shipments)
        assert len(quote.carrier_quote_ids) == 2
        assert quote.transportation_cost_mad == Decimal("15314.86")
        assert quote.freight_allowance_per_unit == Decimal("0.72")
        assert (
            quote.transportation_cost_mad == path.cost_breakdown.delivery_cost_charged_to_margin_mad
        )
    assert offer.unit_price == Decimal("18.56")
    assert offer.quotation.effective_factory_unit_price == Decimal("17.84")


def test_stored_allowance_and_new_manual_override_are_distinct():
    original = evaluate_order("CMD036")
    assert "quotation" not in original.model_dump(mode="json")
    assert (
        original.recommendation == "REVIEW"
        and "Commercial director approval" in original.required_approvals
    )
    direct = evaluate_request(as_new_request("CMD036"))
    assert direct.quotation.freight_allowance_per_unit == Decimal("0.11")
    assert direct.alternatives[0].quotation.effective_factory_unit_price == Decimal("6.38")
    assert direct.recommendation == "RENEGOTIATE"
    assert direct.required_approvals == ("Buyer agreement to revised price",)


@pytest.mark.parametrize("mode", ["MANUAL", "AUTOMATIC"])
def test_no_quote_never_assumes_free_freight(order, monkeypatch, mode):
    def unavailable(*args):
        raise TransportError("TRANSPORT_SERVICE_UNAVAILABLE")

    monkeypatch.setattr(TransportClient, "get_transport_quotes", unavailable)
    if mode == "MANUAL":
        order["commercial"].update(pricing_mode=mode, proposed_unit_price="4.10")
    result = evaluate_request(order)
    quote = result.quotation
    assert result.recommendation == "REVIEW" and result.production_feasibility
    assert (
        "UNVERIFIED_ROUTE" in result.constraints
        and "TRANSPORT_SERVICE_UNAVAILABLE" in result.constraints
    )
    assert result.proposed_unit_price == (Decimal("4.10") if mode == "MANUAL" else None)
    assert quote.suggested_unit_price is quote.freight_allowance_per_unit is None
    assert quote.effective_factory_unit_price is quote.transportation_cost_mad is None
    assert result.margin_ratio is result.revenue_mad is result.financial_feasibility is None
    assert not result.alternatives


def test_recheck_uses_new_carrier_charge(order, monkeypatch):
    order["commercial"]["max_unit_price"] = "4.00"
    original = TransportClient.get_transport_quotes
    clients = []

    def changed(client, *args):
        if not clients:
            clients.append(client)
        quotes = original(client, *args)
        if client is clients[0]:
            return quotes
        return tuple(
            q.model_copy(
                update={
                    "dispatch_cost": q.dispatch_cost + 300,
                    "transportation_cost": q.transportation_cost + 300,
                }
            )
            for q in quotes
        )

    monkeypatch.setattr(TransportClient, "get_transport_quotes", changed)
    result = evaluate_request(order)
    assert result.quotation.freight_allowance_per_unit == Decimal("0.13")
    (offer,) = result.alternatives
    assert offer.quotation.freight_allowance_per_unit == Decimal("0.23")
    assert offer.quotation.effective_factory_unit_price == Decimal("3.77")
    assert offer.quotation.suggested_unit_price == Decimal("4.22")
    assert offer.cost_breakdown.delivery_cost_charged_to_margin_mad == Decimal("681.83")


def test_draft_pricing_does_not_save_or_change_the_input(order):
    with workspace_engine().connect() as db, db.begin() as tx:
        repo = WorkspaceRepository(db)
        order.pop("customer")
        order.pop("order_id")
        draft = repo.create_draft(order, customer_id="C007")
        snapshot = repo.load_inputs(draft.id)
        result = evaluate_draft(snapshot)
        assert result.quotation.selling_unit_price == Decimal("4.12")
        assert repo.load_inputs(draft.id) == snapshot and not repo.list_evaluations(draft.id)
        tx.rollback()
