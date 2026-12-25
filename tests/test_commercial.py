from collections import Counter
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.database import read_snapshot
from app.repositories import FactoryRepository
from app.services.commercial import assess_order, delivery_terms, evaluate_commercial_feasibility
from app.services.validation import resolve_product_reference, validate_order


@pytest.fixture
def factory():
    with read_snapshot() as connection:
        yield FactoryRepository(connection)


def test_snapshot_commercial_outcomes(factory):
    ids = factory.connection.scalars(
        text("SELECT order_id FROM ordermind.pending_orders ORDER BY order_id")
    ).all()
    reports = [assess_order(factory, key) for key in ids]
    assert Counter(r.commercial_feasibility for r in reports) == {True: 59, False: 27, None: 14}
    assert sum(r.history_id is not None for r in reports) == 20
    for r in reports:
        if r.is_complete:
            assert r.recommendation is None
            assert r.within_budget == (r.proposed_unit_price <= r.max_unit_price)
        else:
            assert r.recommendation == "NEEDS_CLARIFICATION"
            assert r.questions and r.commercial_feasibility is None
    assert assess_order(factory, "UNKNOWN") is None


@pytest.mark.parametrize(
    ("order_id", "field"),
    [("CMD015", "product_id"), ("CMD018", "shipping_included"), ("CMD021", "max_unit_price")],
)
def test_ask_only_for_missing_customer_input(factory, order_id, field):
    result = assess_order(factory, order_id)
    assert result.missing_fields == (field,)
    assert len(result.questions) == 1
    assert result.recommendation == "NEEDS_CLARIFICATION"
    assert result.within_budget is None


def test_repeat_terms_and_inclusive_freight(factory):
    result = assess_order(factory, "CMD001")
    assert (result.product_id, result.history_id) == ("BOX001", "H00100")
    assert result.last_delivery_date == date(2027, 3, 14)
    assert result.factory_unit_price == Decimal("6.56")
    assert result.freight_allowance_per_unit == Decimal("0.43")
    assert result.minimum_authorized_factory_price == Decimal("6.26")
    assert result.delivery_terms.latest_revised_date == date(2027, 3, 16)
    assert result.delivery_terms.daily_penalty_mad == 1200
    assert result.delivery_terms.split_permitted
    assert "supply director" in result.delivery_terms.change_approval
    assert not result.required_approvals


def test_repeat_without_precomputed_reference_and_tie_break(factory):
    order = factory.get_order("CMD001").model_copy(update={"history_id": None, "product_id": None})
    latest = factory.get_order_history("C001")[0]
    earlier = latest.model_copy(update={"history_id": "H00098", "product_id": "BOX002"})
    unrelated = latest.model_copy(update={"customer_id": "C002", "history_id": "H99999"})
    assert resolve_product_reference(order, [unrelated, latest, earlier]) == ("BOX001", "H00100")
    assert validate_order(order).missing_fields == ("product_id",)
    assert validate_order(factory.get_order("CMD001"), [earlier]).recommendation == "REVIEW"


def test_budget_and_inclusive_deadline(factory):
    result = assess_order(factory, "CMD007")
    assert result.is_complete and result.commercial_feasibility
    assert result.last_delivery_date == date(2027, 3, 19)
    assert result.freight_allowance_per_unit == 0
    assert result.shipping_included is False
    assert not result.delivery_terms.split_permitted
    over = assess_order(factory, "CMD006")
    assert not over.within_budget and not over.commercial_feasibility
    assert over.constraints == ("PROPOSED_PRICE_EXCEEDS_BUDGET",)
    assert over.recommendation is None


def test_strict_split_boundary_and_general_policy(factory):
    order = factory.get_order("CMD001")
    contract = factory.get_contract_constraints("C001")
    request = validate_order(order, factory.get_order_history("C001"))
    assert not delivery_terms(
        request.model_copy(update={"quantity": 30000}), contract, 3
    ).split_permitted
    assert delivery_terms(
        request.model_copy(update={"quantity": 30001}), contract, 3
    ).split_permitted
    strict = assess_order(factory, "CMD005").delivery_terms
    assert strict.max_delay_days == 0 and not strict.split_permitted
    assert strict.change_approval is None
    general = assess_order(factory, "CMD003").delivery_terms
    assert general.split_permitted and general.daily_penalty_mad == 0
    assert general.max_delay_days == 3 and general.change_approval == "Written buyer consent"


@pytest.mark.parametrize(("price", "needs_review"), [("9.00", False), ("8.99", True)])
def test_discount_authority_and_equal_budget(factory, price, needs_review):
    request = validate_order(factory.get_order("CMD007")).model_copy(
        update={"max_unit_price": Decimal(price), "proposed_unit_price": Decimal(price)}
    )
    pricing = factory.get_customer_pricing("C007", "BOX005").model_copy(
        update={"standard_price": Decimal(10), "negotiated_price": Decimal("9.50")}
    )
    rules = {r.rule_id: r for r in factory.get_business_rules()}
    result = evaluate_commercial_feasibility(
        request,
        factory.get_customer("C007"),
        pricing,
        factory.get_contract_constraints("C007"),
        rules["maximum_discount"],
        rules["maximum_postponement"],
        freight_allowance=Decimal(0),
    )
    assert result.within_budget
    assert bool(result.required_approvals) == needs_review
    assert (result.recommendation == "REVIEW") == needs_review


def test_validation_uses_fields_not_cached_flags(factory):
    order = factory.get_order("CMD007")
    missing = order.model_copy(
        update={"quantity": 0, "destination": " ", "shipping_included": None}
    )
    assert validate_order(missing).missing_fields == (
        "quantity",
        "destination",
        "shipping_included",
    )
    internal = validate_order(order.model_copy(update={"proposed_unit_price": None}))
    assert internal.recommendation == "REVIEW"
    assert not internal.questions
    assert order.quantity == 3000


def test_missing_internal_pricing(factory, monkeypatch):
    monkeypatch.setattr(factory, "get_customer_pricing", lambda *_: None)
    result = assess_order(factory, "CMD007")
    assert result.recommendation == "REVIEW"
    assert result.constraints == ("MISSING_OR_INVALID_PRICING",)
    assert not result.questions


def test_inclusive_offer_uses_full_budget_and_contract_priority(factory):
    request = validate_order(factory.get_order("CMD001"), factory.get_order_history("C001"))
    revised = request.model_copy(
        update={"proposed_unit_price": Decimal("6.68"), "max_unit_price": Decimal("6.67")}
    )
    customer = factory.get_customer("C001").model_copy(update={"priority_level": "P3"})
    rules = {r.rule_id: r for r in factory.get_business_rules()}
    result = evaluate_commercial_feasibility(
        revised,
        customer,
        factory.get_customer_pricing("C001", "BOX001"),
        factory.get_contract_constraints("C001"),
        rules["maximum_discount"],
        rules["maximum_postponement"],
        freight_allowance=Decimal("0.43"),
    )
    assert result.effective_priority == "P1"
    assert result.factory_unit_price == Decimal("6.25")
    assert result.within_budget is False
    assert result.recommendation == "REVIEW"
    assert result.constraints == ("PROPOSED_PRICE_EXCEEDS_BUDGET", "DISCOUNT_EXCEEDS_AUTHORITY")
    assert request.proposed_unit_price == Decimal("6.99")
