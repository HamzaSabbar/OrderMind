"""Additional receiving sites, order isolation and partial decision evidence."""

from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from app.integrations.transport import TransportClient, TransportError
from app.services import evaluation
from app.services.buyers import FIRST_ORDER_APPROVAL
from app.services.evaluation import evaluate_draft, evaluate_request
from app.workspace.database import workspace_engine
from app.workspace.repository import WorkspaceRepository


@pytest.fixture
def order():
    return {
        "customer": {"type": "EXISTING", "customer_id": "C007"},
        "product": {"product_id": "BOX005"},
        "quantity": 23000,
        "commercial": {
            "max_unit_price": "4.35",
            "pricing_mode": "AUTOMATIC",
            "shipping_included": False,
        },
        "delivery": {
            "destination": "Agadir",
            "deadline": "2027-03-19",
            "deadline_type": "BY",
            "receiving_site": {
                "address": "Example warehouse",
                "receiving_days": [1, 2, 3, 4, 5, 6],
                "opens_at": "08:00",
                "closes_at": "18:00",
                "unloading_minutes": 60,
                "max_pallets_per_drop": 32,
                "appointment_required": True,
                "notice_hours": 24,
                "vehicle_restrictions": [],
            },
        },
    }


@pytest.fixture
def workspace(monkeypatch):
    with workspace_engine().connect() as db, db.begin() as tx:
        repo = WorkspaceRepository(db)

        @contextmanager
        def transaction():
            yield repo

        monkeypatch.setattr(evaluation, "workspace_transaction", transaction)
        yield repo
        tx.rollback()


def no_transport(*args):
    pytest.fail("Incomplete receiving information must not reach the carrier")


def check_partial(result):
    assert result.production_feasibility
    assert result.available_finished_stock == result.finished_stock_used == 22000
    assert result.quantity_to_manufacture == 1000 and result.production_starts == 1021
    assert result.schedule and result.schedule.completion.date() == date(2027, 3, 10)
    assert result.schedule.operations[0].segments[0].slot_id in result.evidence_ids
    assert result.logistics_feasibility is result.financial_feasibility is None
    assert result.delivery is result.expected_delivery is result.cost_breakdown is None
    assert result.margin_ratio is result.revenue_mad is result.variable_cost_mad is None
    assert not result.alternatives


def test_another_city_keeps_pricing_and_contract(order):
    order["delivery"]["destination"] = " agADir "
    result = evaluate_request(order)
    assert result.recommendation == "ACCEPT"
    assert result.proposed_unit_price == Decimal("3.99")
    assert result.expected_delivery == date(2027, 3, 13)
    assert result.model_dump(mode="json")["margin_ratio"] == "32.34"
    assert all(s.quote.destination == "Agadir" for s in result.delivery.shipments)
    assert "REQUEST_SITE" in result.evidence_ids and "SITE007" not in result.evidence_ids
    assert any(key.startswith("CTR-C007:") for key in result.evidence_ids)


def test_same_city_site_changes_split_and_requires_contract_consent(order):
    order["delivery"]["destination"] = "Fez"
    order["delivery"]["receiving_site"]["max_pallets_per_drop"] = 11
    result = evaluate_request(order)
    assert result.recommendation == "RENEGOTIATE"
    (offer,) = result.alternatives
    assert offer.changes == ("SPLIT",) and len(offer.delivery.shipments) == 2
    assert all(drop.quote.quoted_pallets <= 11 for drop in offer.delivery.shipments)
    assert "REQUEST_SITE" in offer.evidence_ids and "SITE007" not in offer.evidence_ids
    assert "prior written approval from customer supply director" in offer.required_approvals


def test_later_verified_arrival_survives_intermediate_empty_window(order):
    order["quantity"] = 3000
    order["delivery"].update(destination="Fez", deadline="2027-03-11")
    order["delivery"]["receiving_site"]["receiving_days"] = [5]
    result = evaluate_request(order)
    assert result.recommendation == "RENEGOTIATE"
    (offer,) = result.alternatives
    assert offer.changes == ("DEADLINE",)
    assert offer.delivery.expected_delivery == offer.last_delivery_date == date(2027, 3, 12)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("address", "  "),
        ("receiving_days", []),
        ("notice_hours", None),
        ("vehicle_restrictions", None),
        ("appointment_required", None),
        ("max_pallets_per_drop", None),
        ("unloading_minutes", 601),
        ("opens_at", "09:00+01:00"),
        ("closes_at", "07:00"),
    ],
)
def test_one_question_per_missing_or_inconsistent_field(order, monkeypatch, key, value):
    monkeypatch.setattr(TransportClient, "get_transport_quotes", no_transport)
    order["delivery"]["destination"] = "Fez"
    order["delivery"]["receiving_site"][key] = value
    result = evaluate_request(order)
    assert result.recommendation == "NEEDS_CLARIFICATION"
    assert result.missing_fields == (f"receiving_site.{key}",)
    assert len(result.questions) == 1 and result.questions[0] == result.justification
    assert "SITE007" not in result.evidence_ids and not result.required_approvals
    check_partial(result)


def test_new_city_never_reuses_registered_site(order, monkeypatch):
    monkeypatch.setattr(TransportClient, "get_transport_quotes", no_transport)
    order["delivery"].pop("receiving_site")
    result = evaluate_request(order)
    assert result.recommendation == "NEEDS_CLARIFICATION"
    assert "receiving_site.address" in result.missing_fields
    assert "receiving_site.notice_hours" not in result.missing_fields
    check_partial(result)
    order["delivery"].pop("destination")
    blank = evaluate_request(order)
    assert blank.missing_fields == ("destination",)
    check_partial(blank)


def test_missing_commercial_inputs_and_site_do_not_hide_manufacturing(order, monkeypatch):
    monkeypatch.setattr(TransportClient, "get_transport_quotes", no_transport)
    order["customer"] = {"type": "PROSPECT", "company_name": "Example prospect"}
    order["commercial"] = {"shipping_included": True, "pricing_mode": "AUTOMATIC"}
    order["delivery"]["receiving_site"].pop("address")
    result = evaluate_request(order)
    assert result.recommendation == "NEEDS_CLARIFICATION"
    assert result.missing_fields == ("max_unit_price", "receiving_site.address")
    assert FIRST_ORDER_APPROVAL in result.required_approvals
    assert result.proposed_unit_price is None
    check_partial(result)


@pytest.mark.parametrize("problem", ["unknown", "access", "outage", "appointment"])
def test_unverified_routes_preserve_schedule_without_freight_or_margin(order, monkeypatch, problem):
    order["commercial"]["shipping_included"] = True
    if problem == "unknown":
        order["delivery"]["destination"] = "Unlisted town"
    elif problem == "access":
        order["delivery"]["receiving_site"]["vehicle_restrictions"] = ["Unlisted requirement"]
        monkeypatch.setattr(TransportClient, "get_transport_quotes", no_transport)
    elif problem == "appointment":
        order["delivery"]["receiving_site"]["notice_hours"] = 999
    else:

        def unavailable(*args):
            raise TransportError("TRANSPORT_SERVICE_UNAVAILABLE")

        monkeypatch.setattr(TransportClient, "get_transport_quotes", unavailable)
    result = evaluate_request(order)
    assert result.recommendation == "REVIEW" and not result.missing_fields
    issue = "UNSUPPORTED_VEHICLE_RESTRICTION" if problem == "access" else "UNVERIFIED_ROUTE"
    assert issue in result.constraints
    if problem == "outage":
        assert "TRANSPORT_SERVICE_UNAVAILABLE" in result.constraints
    assert result.proposed_unit_price is None
    check_partial(result)


def test_manual_quote_unverified_route_preserves_manufacturing(order):
    order["commercial"] = {
        "proposed_unit_price": "4.10",
        "max_unit_price": "4.35",
        "shipping_included": True,
    }
    order["delivery"]["destination"] = "Unlisted city"
    result = evaluate_request(order)
    assert result.recommendation == "REVIEW" and "UNVERIFIED_ROUTE" in result.constraints
    assert result.proposed_unit_price == Decimal("4.10")
    check_partial(result)


def test_workspace_site_selection_and_detached_revision(order, workspace):
    order["delivery"].pop("destination")
    conditions = order["delivery"].pop("receiving_site")
    conditions.update(appointment_required=False)
    conditions.pop("notice_hours")
    first = workspace.create_site("Fez", customer_id="C007", conditions={})
    second = workspace.create_site("Agadir", customer_id="C007", conditions=conditions)
    assert first in workspace.list_sites(customer_id="C007")
    assert second in workspace.list_sites(customer_id="C007")
    assert evaluate_request(order, site_id=first.id).recommendation == "NEEDS_CLARIFICATION"
    direct = evaluate_request(order, site_id=second.id)
    assert direct.recommendation == "ACCEPT"
    assert f"WORKSPACE_SITE:{second.id}:v1" in direct.evidence_ids
    order.pop("customer")
    draft = workspace.create_draft(order, customer_id="C007", site_id=second.id)
    snapshot = workspace.load_inputs(draft.id)
    workspace.update_site(second.id, 1, conditions={**conditions, "address": ""})
    original = evaluate_draft(snapshot)
    assert original.delivery == direct.delivery and original.margin_ratio == direct.margin_ratio
    latest = evaluate_draft(draft.id)
    assert latest.missing_fields == ("receiving_site.address",)
    assert f"WORKSPACE_SITE:{second.id}:v2" in latest.evidence_ids
    assert not workspace.list_evaluations(draft.id)


def test_buyer_and_site_conflicts_stop_before_planning(order, workspace, monkeypatch):
    monkeypatch.setattr(evaluation, "read_snapshot", no_transport)
    saved = workspace.create_site("Fez", customer_id="C007")
    other = workspace.create_site("Agadir", customer_id="C008")
    with pytest.raises(ValueError, match="does not exist"):
        evaluate_request(order, site_id=uuid4())
    with pytest.raises(ValueError, match="does not match"):
        evaluate_request(order, site_id=other.id)
    with pytest.raises(ValueError, match="conflicts"):
        evaluate_request(order, site_id=saved.id)
    order["delivery"].pop("receiving_site")
    with pytest.raises(ValueError, match="conflicts"):
        evaluate_request(order, site_id=saved.id)
    order["customer"] = {"type": "PROSPECT", "company_name": "Example"}
    with pytest.raises(ValueError, match="does not match"):
        evaluate_request(order, site_id=saved.id)
