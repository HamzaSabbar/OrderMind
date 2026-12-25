"""Use opening records, local carrier quotes and rolled-back workspace edits."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.database import read_snapshot
from app.repositories import FactoryRepository
from app.schemas.request import ExistingCustomer, OrderRequest, ProductReference
from app.services.buyers import FIRST_ORDER_APPROVAL, resolve_buyer
from app.services.commercial import assess_context, resolve_context
from app.services.decision import decide_request, make_decision
from app.services.evaluation import evaluate_draft, evaluate_request
from app.workspace.database import workspace_engine
from app.workspace.repository import WorkspaceConflict, WorkspaceRepository


@pytest.fixture
def factory():
    with read_snapshot() as db:
        yield FactoryRepository(db)


@pytest.fixture
def prospective():
    return {
        "customer": {"type": "PROSPECT", "company_name": "Saffrane E-commerce"},
        "product": {"product_id": "BOX005"},
        "quantity": 3000,
        "commercial": {
            "max_unit_price": "4.35",
            "pricing_mode": "AUTOMATIC",
            "shipping_included": False,
        },
        "delivery": {
            "destination": "Fez",
            "deadline": "2027-03-19",
            "deadline_type": "BY",
            "receiving_site": {
                "address": "Example warehouse, Fez",
                "receiving_days": [1, 2, 3, 4, 5, 6],
                "opens_at": "09:00",
                "closes_at": "16:00",
                "unloading_minutes": 90,
                "max_pallets_per_drop": 32,
                "appointment_required": True,
                "notice_hours": 24,
                "vehicle_restrictions": ["Tail lift required"],
            },
        },
    }


@pytest.fixture
def registered(prospective):
    prospective["customer"] = {"type": "EXISTING", "customer_id": "C007"}
    prospective["delivery"].pop("receiving_site")
    return prospective


def test_search_and_profile(factory):
    (buyer,) = factory.search_customers(" c007 ")
    assert buyer in factory.search_customers("saffrane")
    assert buyer in factory.search_customers(buyer.email.upper())
    assert buyer in factory.search_customers("Fez")
    assert factory.search_customers("%") == factory.search_products("' OR 1=1") == []
    assert factory.search_customers(limit=2)[1:] == factory.search_customers(limit=1, offset=1)
    assert factory.search_products("box005")[0] in factory.search_products("Cosmetic")
    with pytest.raises(ValueError):
        factory.search_customers(limit=101)
    profile = resolve_buyer(factory, ExistingCustomer(customer_id=buyer.customer_id))
    assert profile.buyer == buyer and profile.customer_id == "C007"
    assert profile.registered_site.customer_id == profile.contract.customer_id == "C007"
    assert profile.history and all(h.customer_id == "C007" for h in profile.history)


def test_prospect_workspace_edits_and_snapshot(prospective):
    with workspace_engine().connect() as db, db.begin() as tx:
        repo = WorkspaceRepository(db)
        key = f"Profile {uuid4()}"
        saved = repo.create_prospect(key, contact_name="Test contact")
        edited = repo.update_prospect(saved.id, saved.revision, email=f"{saved.id}@example.com")
        assert repo.search_prospects(key.lower()) == [edited] == repo.search_prospects(edited.email)
        with pytest.raises(WorkspaceConflict):
            repo.update_prospect(saved.id, saved.revision, company_name="Stale")
        prospective.pop("customer")
        site = repo.create_site(
            "Fez", prospect_id=saved.id, conditions=prospective["delivery"].pop("receiving_site")
        )
        draft = repo.create_draft(prospective, prospect_id=saved.id, site_id=site.id)
        inputs = repo.load_inputs(draft.id)
        result = evaluate_draft(inputs)
        assert result.recommendation == "REVIEW" and result.financial_feasibility
        assert f"PROSPECT:{saved.id}" in result.evidence_ids
        assert inputs == repo.load_inputs(draft.id) and not repo.list_evaluations(draft.id)
        tx.rollback()


def test_bad_identity_is_not_an_implicit_prospect(registered):
    registered["customer"]["customer_id"] = "C0079"
    result = evaluate_request(registered)
    assert result.constraints == ("UNKNOWN_CUSTOMER",)
    assert result.recommendation == "REVIEW" and not result.required_approvals
    registered["customer"] = {"type": "PROSPECT", "company_name": "Example", "prospect_id": uuid4()}
    with pytest.raises(ValueError, match="saved profile"):
        evaluate_request(registered)


def test_specific_earlier_design_and_latest(factory, registered):
    registered["product"] = {"resolution": "HISTORY", "history_id": "H00698"}
    earlier = resolve_context(factory, OrderRequest.model_validate(registered))
    assert earlier.request.product_id == "BOX024"
    assert earlier.request.history_id == "H00698"
    assert earlier.pricing.source == "NEGOTIATED"
    assert (
        earlier.request.proposed_unit_price
        == factory.get_customer_pricing("C007", "BOX024").negotiated_price
    )
    registered["product"] = {"resolution": "PREVIOUS_ORDER"}
    latest = resolve_context(factory, OrderRequest.model_validate(registered))
    assert latest.request.history_id == "H00700"
    assert latest.request.product_id == "BOX012"
    with pytest.raises(ValidationError):
        ProductReference(resolution="HISTORY")


@pytest.mark.parametrize(
    "patch",
    [
        {"product": {"resolution": "HISTORY", "history_id": "H00100"}},
        {"product": {"resolution": "HISTORY", "history_id": "H00698", "product_id": "BOX005"}},
        {"received_at": "2027-02-09T12:00:00Z"},
        {"customer": {"type": "PROSPECT", "company_name": "Same name"}},
        {"product": {"resolution": "PREVIOUS_ORDER", "history_id": "H00698"}},
    ],
)
def test_unverified_history_blocks_planning(registered, patch):
    registered["product"] = {"resolution": "HISTORY", "history_id": "H00698"}
    result = evaluate_request({**registered, **patch})
    assert result.recommendation == "REVIEW" and not result.delivery
    assert "HISTORY_REFERENCE_CONFLICT" in result.constraints


@pytest.mark.parametrize(
    "product",
    [
        {"resolution": "CUSTOM", "description": "New die layout"},
        {"product_id": "BOX999"},
    ],
)
def test_technical_review_before_costing(registered, product):
    registered["product"] = product
    registered["commercial"].pop("pricing_mode")
    result = evaluate_request(registered)
    assert result.recommendation == "REVIEW" and "Technical review" in result.justification
    assert "TECHNICAL_REVIEW_REQUIRED" in result.constraints
    assert result.production_feasibility is None and result.variable_cost_mad is None
    assert result.proposed_unit_price is None and not result.alternatives


def test_missing_rate_falls_back_only_for_new_requests(factory, registered, monkeypatch):
    parsed = OrderRequest.model_validate({**registered, "order_id": "CMD007"})
    assert decide_request(factory, parsed).proposed_unit_price == Decimal("3.99")
    rate = factory.get_customer_pricing("C007", "BOX005")
    monkeypatch.setattr(factory, "get_customer_pricing", lambda *_: None)
    result = decide_request(factory, parsed)
    assert result.proposed_unit_price == Decimal("4.09")
    assert "SKU_STANDARD:BOX005" in result.evidence_ids
    assert make_decision(factory, "CMD007").constraints == ("MISSING_OR_INVALID_PRICING",)
    bad = rate.model_copy(update={"negotiated_price": Decimal(0)})
    monkeypatch.setattr(factory, "get_customer_pricing", lambda *_: bad)
    assert decide_request(factory, parsed).constraints == ("MISSING_OR_INVALID_PRICING",)


def test_first_order_independent_of_matching_account(factory, prospective, monkeypatch):
    def unexpected(*args):
        pytest.fail("A prospect must not inherit factory account data")

    for method in (
        "get_customer",
        "get_contract_constraints",
        "get_customer_pricing",
        "get_order_history",
        "get_receiving_site",
    ):
        monkeypatch.setattr(factory, method, unexpected)
    parsed = OrderRequest.model_validate(prospective)
    context = resolve_context(factory, parsed)
    terms = assess_context(context)
    assert terms.negotiated_price is None and terms.effective_priority is None
    assert terms.delivery_terms.daily_penalty_mad == 0
    assert terms.delivery_terms.change_approval == "Written buyer consent"
    assert terms.minimum_authorized_factory_price == Decimal("3.69")
    result = decide_request(factory, parsed)
    assert result.recommendation == "REVIEW"
    assert result.required_approvals == (FIRST_ORDER_APPROVAL,)
    assert result.commercial_feasibility and result.production_feasibility
    assert result.logistics_feasibility and result.financial_feasibility
    assert result.proposed_unit_price == Decimal("4.09") and result.revenue_mad == 12270
    assert result.expected_delivery == date(2027, 3, 9)
    assert result.model_dump(mode="json")["margin_ratio"] == "34.23"
    assert all(drop.quote.tail_lift for drop in result.delivery.shipments)


def test_approval_survives_revised_price_and_discount(prospective):
    prospective["commercial"]["max_unit_price"] = "3.65"
    result = evaluate_request(prospective)
    assert result.recommendation == "REVIEW"
    (offer,) = result.alternatives
    assert offer.unit_price == Decimal("3.65") and offer.margin_ratio >= 15
    assert result.required_approvals == offer.required_approvals
    assert set(result.required_approvals) == {
        FIRST_ORDER_APPROVAL,
        "Commercial director approval",
        "Buyer agreement to revised price",
    }


def test_proven_margin_failure_still_rejects(prospective):
    prospective["commercial"]["max_unit_price"] = "1.00"
    result = evaluate_request(prospective)
    assert result.recommendation == "REJECT" and not result.required_approvals
    assert result.cost_floor_mad > result.maximum_viable_cost_mad
    assert "MARGIN_UNREACHABLE_WITHIN_BUDGET" in result.constraints


def test_partial_site_and_unverified_route(prospective):
    site = prospective["delivery"]["receiving_site"]
    site.pop("vehicle_restrictions")
    partial = evaluate_request(prospective)
    assert partial.production_feasibility and partial.questions and not partial.delivery
    assert partial.margin_ratio is None and partial.recommendation == "NEEDS_CLARIFICATION"
    assert partial.missing_fields == ("receiving_site.vehicle_restrictions",)
    assert FIRST_ORDER_APPROVAL in partial.required_approvals
    site["vehicle_restrictions"] = []
    prospective["delivery"]["destination"] = "Unlisted city"
    unknown = evaluate_request(prospective)
    assert unknown.production_feasibility and unknown.recommendation == "REVIEW"
    assert "UNVERIFIED_ROUTE" in unknown.constraints and unknown.logistics_feasibility is None
    assert unknown.margin_ratio is None
