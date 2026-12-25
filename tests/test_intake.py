"""Structured request, workspace and original order paths share the same engine."""

from contextlib import contextmanager
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.database import read_snapshot
from app.repositories import FactoryRepository
from app.schemas.request import OrderRequest
from app.services import evaluation
from app.services.commercial import assess_context, resolve_context
from app.services.evaluation import evaluate_draft, evaluate_order, evaluate_request
from app.services.intake import request_from_draft
from app.workspace.database import workspace_engine
from app.workspace.repository import WorkspaceRepository


@pytest.fixture
def request_data():
    return {
        "order_id": "CMD007",
        "customer": {"type": "EXISTING", "customer_id": "C007"},
        "product": {"resolution": "EXPLICIT", "product_id": "BOX005"},
        "quantity": 3000,
        "commercial": {
            "max_unit_price": "4.35",
            "shipping_included": False,
            "proposed_unit_price": "3.99",
        },
        "delivery": {"destination": "Fez", "deadline": "2027-03-19", "deadline_type": "BY"},
    }


@pytest.fixture
def workspace():
    with workspace_engine().connect() as connection, connection.begin() as tx:
        yield WorkspaceRepository(connection)
        tx.rollback()


def no_lookup(*args):
    pytest.fail("In-memory order must not load a factory order")


def decision_fields(value):
    """Compare every original field while checking the new quote evidence separately."""
    return value.model_dump(
        exclude={
            "quotation": True,
            "alternatives": {"__all__": {"quotation"}},
        }
    )


def test_direct_equivalence_without_storage(request_data, monkeypatch):
    original = evaluate_order("CMD007")
    monkeypatch.setattr(FactoryRepository, "get_order", no_lookup)
    monkeypatch.setattr(evaluation, "workspace_transaction", no_lookup)
    result = evaluate_request(request_data)
    assert decision_fields(result) == original.model_dump()
    assert result.quotation.manual_unit_price == Decimal("3.99")
    assert evaluate_request(OrderRequest.model_validate(request_data)) == result


def test_same_label_different_request_preserved_on_recheck(request_data, monkeypatch):
    monkeypatch.setattr(FactoryRepository, "get_order", no_lookup)
    request_data["quantity"] = 2000
    request_data["commercial"]["max_unit_price"] = "3.90"
    request_data["delivery"]["deadline_type"] = "BEFORE"
    result = evaluate_request(request_data)
    assert result.recommendation == "RENEGOTIATE"
    (offer,) = result.alternatives
    assert result.quantity == 2000 and offer.revenue_mad == 7800
    assert offer.unit_price == Decimal("3.90")
    assert sum(drop.quantity for drop in offer.delivery.shipments) == 2000
    assert offer.last_delivery_date == result.last_delivery_date == date(2027, 3, 18)
    assert offer.changes == ("PRICE",)


def test_history_and_combined_changes_resolve_once(monkeypatch):
    expected = evaluate_order("CMD054")
    monkeypatch.setattr(FactoryRepository, "get_order", no_lookup)
    for name in (
        "get_order_history",
        "get_receiving_site",
        "get_customer_pricing",
        "get_contract_constraints",
    ):
        original = getattr(FactoryRepository, name)

        def once(*args, _method=original, _name=name):
            monkeypatch.setattr(FactoryRepository, _name, no_lookup)
            return _method(*args)

        monkeypatch.setattr(FactoryRepository, name, once)
    value = evaluate_request(
        {
            "order_id": "CMD054",
            "quantity": 21500,
            "customer": {"type": "EXISTING", "customer_id": "C034"},
            "product": {"resolution": "PREVIOUS_ORDER"},
            "commercial": {
                "max_unit_price": "18.56",
                "proposed_unit_price": "19.23",
                "shipping_included": True,
            },
            "delivery": {
                "destination": "Tetouan",
                "deadline": "2027-03-15",
                "deadline_type": "BEFORE",
            },
        }
    )
    assert decision_fields(value) == expected.model_dump()
    assert value.quotation.freight_allowance_per_unit == Decimal("0.72")
    assert value.alternatives[0].quotation.effective_factory_unit_price == Decimal("17.84")
    assert value.alternatives[0].changes == ("PRICE", "DEADLINE", "SPLIT")


def test_frozen_context_preserves_original_deadline_and_freight():
    with read_snapshot() as db:
        factory = FactoryRepository(db)
        context = resolve_context(
            factory, OrderRequest.from_order(factory.get_order("CMD001")), stored=True
        )
        original = assess_context(context)
        revised = assess_context(
            context, revised_price=Decimal("6.50"), revised_deadline=date(2027, 3, 16)
        )
        assert (
            revised.freight_allowance_per_unit
            == original.freight_allowance_per_unit
            == Decimal("0.43")
        )
        assert revised.delivery_terms.max_delay_days == 0
        assert assess_context(context) == original
        with pytest.raises(ValidationError):
            context.source.commercial.proposed_unit_price = Decimal("5.00")
        with pytest.raises(ValueError):
            assess_context(context, revised_deadline=date(2027, 3, 17))


@pytest.mark.parametrize(
    ("section", "patch"),
    [
        ("commercial", {"max_unit_price": "-1"}),
        ("commercial", {"shipping_included": "false"}),
        ("commercial", {"proposed_unit_price": "3.991"}),
        ("commercial", {"pricing_mode": "AUTOMATIC"}),
        ("delivery", {"deadline_type": "ON"}),
        ("product", {"history_id": "H00100"}),
        ("customer", {"type": "PROSPECT", "company_name": "Test"}),
        (None, {"quantity": True}),
        (None, {"quantity": 100.5}),
        (None, {"negotiated_price": 1}),
    ],
)
def test_malformed_inputs_fail_before_evaluation(request_data, monkeypatch, section, patch):
    monkeypatch.setattr(evaluation, "read_snapshot", no_lookup)
    target = request_data[section] if section else request_data
    target.update(patch)
    with pytest.raises(ValidationError):
        evaluate_request(request_data)


def test_clarifications_and_history_conflicts(request_data):
    request_data["commercial"].pop("shipping_included")
    assert evaluate_request(request_data).missing_fields == ("shipping_included",)
    request_data["commercial"]["shipping_included"] = False
    request_data["product"] = {"resolution": "PREVIOUS_ORDER", "history_id": "OTHER"}
    assert evaluate_request(request_data).constraints == ("HISTORY_REFERENCE_CONFLICT",)


def test_unavailable_paths_cannot_be_auto_accepted(request_data):
    prospective = {**request_data, "customer": {"type": "PROSPECT", "company_name": "New buyer"}}
    site = {**request_data, "delivery": {**request_data["delivery"], "receiving_site": {}}}
    automatic = {
        **request_data,
        "commercial": {
            "max_unit_price": "4.35",
            "shipping_included": True,
            "pricing_mode": "AUTOMATIC",
        },
    }
    future = {**request_data, "delivery": {**request_data["delivery"], "deadline": "2030-03-19"}}
    priced = evaluate_request(automatic)
    assert priced.recommendation == "ACCEPT" and priced.proposed_unit_price == Decimal("4.12")
    assert priced.quotation.carrier_quote_ids == ("TQ0007",)
    for data, issue, status in (
        (prospective, "PROSPECT_REVIEW_REQUIRED", "NEEDS_CLARIFICATION"),
        (site, "UNVERIFIED_RECEIVING_SITE", "NEEDS_CLARIFICATION"),
        (future, "OUTSIDE_PLANNING_WINDOW", "REVIEW"),
    ):
        result = evaluate_request(data)
        assert result.recommendation == status and issue in result.constraints
        assert result.delivery is None and not result.alternatives


def test_draft_id_releases_workspace_before_planning(workspace, monkeypatch, request_data):
    original = evaluate_order("CMD007")
    payload = {k: v for k, v in request_data.items() if k not in ("customer", "order_id")}
    draft = workspace.create_draft(payload, customer_id="C007", source_order_id="CMD001")
    loaded = workspace.load_inputs(draft.id)
    before = loaded.model_dump_json()
    active = False

    @contextmanager
    def workspace_access():
        nonlocal active
        active = True
        try:
            yield workspace
        finally:
            active = False

    def factory_access():
        assert not active
        return read_snapshot()

    monkeypatch.setattr(evaluation, "workspace_transaction", workspace_access)
    monkeypatch.setattr(evaluation, "read_snapshot", factory_access)
    monkeypatch.setattr(FactoryRepository, "get_order", no_lookup)
    result = evaluate_draft(draft.id)
    assert result == evaluate_draft(loaded)
    assert result.order_id == f"DRAFT-{draft.id}"
    assert result.quotation.manual_unit_price == original.proposed_unit_price
    assert result.model_dump(
        exclude={"order_id", "evidence_ids", "quotation"}
    ) == original.model_dump(exclude={"order_id", "evidence_ids"})
    assert workspace.load_inputs(draft.id).model_dump_json() == before
    assert workspace.list_evaluations(draft.id) == []


def test_flat_draft_and_workspace_site(workspace):
    payload = {
        "quantity": 2000,
        "product_id": "BOX005",
        "delivery_deadline": "2027-03-19",
        "deadline_inclusive": False,
        "destination": "Fez",
        "shipping_included": False,
        "proposed_unit_price": "3.99",
        "max_unit_price": "3.90",
    }
    draft = workspace.create_draft(payload, customer_id="C007")
    snapshot = workspace.load_inputs(draft.id)
    assert evaluate_draft(snapshot).alternatives[0].revenue_mad == 7800
    site = workspace.create_site(
        "Fez", customer_id="C007", conditions={"receiving_days": [1, 2], "vehicle_restrictions": []}
    )
    workspace.update_draft(draft.id, 1, site_id=site.id)
    selected = workspace.load_inputs(draft.id)
    request = request_from_draft(selected)
    assert request.delivery.receiving_site.receiving_days == (1, 2)
    assert request.delivery.receiving_site.vehicle_restrictions == ()
    assert "UNVERIFIED_RECEIVING_SITE" in evaluate_draft(selected).constraints
    assert snapshot.draft.payload == payload


def test_draft_cannot_override_owner(workspace, request_data):
    buyer = workspace.create_prospect("New buyer")
    draft = workspace.create_draft(request_data, prospect_id=buyer.id)
    with pytest.raises(ValueError, match="identity"):
        evaluate_draft(workspace.load_inputs(draft.id))
    workspace.update_draft(
        draft.id,
        1,
        payload={k: v for k, v in request_data.items() if k not in ("customer", "order_id")},
    )
    result = evaluate_draft(workspace.load_inputs(draft.id))
    assert result.constraints == ("PROSPECT_REVIEW_REQUIRED", "UNVERIFIED_RECEIVING_SITE")
    assert result.recommendation == "NEEDS_CLARIFICATION"
