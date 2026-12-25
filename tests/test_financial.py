from datetime import date
from decimal import Decimal

import pytest

from app.database import read_snapshot
from app.repositories import FactoryRepository
from app.schemas.commercial import CommercialResult
from app.services.commercial import assess_order
from app.services.financial import (
    FinancialDataError,
    assess_margin,
    calculate_contribution_margin,
    calculate_late_penalties,
    calculate_minimum_selling_price,
    evaluate_financial_feasibility,
    price_fulfillment,
)
from app.services.logistics import delivery_for_production
from app.services.production import plan_production


@pytest.fixture
def factory():
    with read_snapshot() as connection:
        yield FactoryRepository(connection)


def test_zero_revenue():
    assert calculate_contribution_margin(Decimal(0), Decimal(25)) == (-25, None)


@pytest.mark.parametrize(
    ("cost", "passes", "minimum"), [("85.00", True, "1.00"), ("85.001", False, "1.01")]
)
def test_threshold_precedes_display_rounding(factory, cost, passes, minimum):
    order = assess_order(factory, "CMD007").model_copy(update={"quantity": 100})
    result = assess_margin(order, Decimal(100), Decimal(cost), Decimal("0.15"))
    assert result.model_dump(mode="json")["margin_ratio"] == "15.00"
    assert result.financial_feasibility is passes
    assert result.minimum_unit_price_mad == Decimal(minimum)


def test_price_invalid_inputs():
    with pytest.raises(FinancialDataError):
        calculate_minimum_selling_price(Decimal(100), 0, Decimal("0.15"))
    with pytest.raises(FinancialDataError):
        calculate_minimum_selling_price(Decimal(100), 3, Decimal(1))


def test_calendar_day_penalty():
    deadline = date(2027, 3, 14)
    assert calculate_late_penalties(deadline, deadline, Decimal(1200)) == 0
    assert calculate_late_penalties(deadline, date(2027, 3, 13), Decimal(1200)) == 0
    assert calculate_late_penalties(deadline, date(2027, 3, 16), Decimal(1200)) == 2400


def test_no_margin_rule_requires_review(factory, monkeypatch):
    rules = [r for r in factory.get_business_rules() if r.rule_id != "minimum_contribution_margin"]
    monkeypatch.setattr(factory, "get_business_rules", lambda: rules)
    result = evaluate_financial_feasibility(factory, "CMD007")
    assert result.recommendation == "REVIEW"
    assert "INVALID_MINIMUM_MARGIN_RULE" in result.constraints
    assert evaluate_financial_feasibility(factory, "unknown") is None


def test_inconsistent_evidence_requires_review(factory):
    order = assess_order(factory, "CMD007")
    production = plan_production(factory, order)
    logistics = delivery_for_production(factory, order, production)
    missing = production.model_copy(update={"finished_bins": ()})
    result = price_fulfillment(order, missing, logistics, Decimal("0.10"))
    assert result.financial_feasibility is None
    assert result.recommendation == "REVIEW"
    assert result.minimum_margin_percent == 15


@pytest.fixture(scope="module")
def reports():
    with read_snapshot() as db:
        repo = FactoryRepository(db)
        keys = (
            db.exec_driver_sql("SELECT order_id FROM ordermind.pending_orders ORDER BY order_id")
            .scalars()
            .all()
        )
        return {key: evaluate_financial_feasibility(repo, key) for key in keys}


def test_all_paths_reconcile(reports):
    assert len(reports) == 100
    complete = []
    for result in reports.values():
        if isinstance(result, CommercialResult):
            assert result.recommendation == "NEEDS_CLARIFICATION"
            continue
        assert result.revenue_mad == result.quantity * result.proposed_unit_price
        if not result.selected:
            assert result.financial_feasibility is None
            assert "NO_COMPLETE_COSTED_PLAN" in result.constraints
            continue
        complete.append(result)
        for plan in (result.selected, *result.alternatives):
            costs = plan.cost_breakdown
            assert costs.delivery_cost_charged_to_margin_mad == (
                plan.transportation_cost_mad if result.shipping_included else 0
            )
            assert sum(costs.model_dump().values()) == plan.variable_cost_mad
            assert result.revenue_mad - plan.variable_cost_mad == plan.contribution_margin_mad
            assert plan.financial_feasibility == (
                plan.contribution_margin_mad >= result.revenue_mad * Decimal("0.15")
            )
            floor = plan.minimum_unit_price_mad
            assert (
                (floor - Decimal("0.01")) * result.quantity * Decimal("0.85")
                < plan.variable_cost_mad
                <= floor * result.quantity * Decimal("0.85")
            )
            assert plan.minimum_within_budget == (floor <= result.max_unit_price)
    assert len(complete) == 77
    assert sum(r.within_budget for r in complete) == 51


def test_cmd007_reference(reports):
    r = reports["CMD007"]
    assert r.revenue_mad == 11970 and r.financial_feasibility
    plan = r.selected
    assert plan.variable_cost_mad == plan.cost_breakdown.finished_goods_mad == 8070
    assert plan.contribution_margin_mad == 3900
    assert plan.model_dump(mode="json")["margin_ratio"] == "32.58"
    assert plan.transportation_cost_mad == Decimal("381.83")
    assert plan.minimum_unit_price_mad == Decimal("3.17")
    assert plan.minimum_without_discount_approval_mad == Decimal("3.69")
    assert {"BOX005-A", "TQ0007"}.issubset(plan.evidence_ids)


def test_cmd002_early_purchase_not_double_charged(reports):
    r = reports["CMD002"]
    wait = r.selected
    (buy,) = r.alternatives
    assert wait.cost_breakdown.finished_goods_mad == Decimal("2557.50")
    assert wait.cost_breakdown.raw_materials_mad == Decimal("132503.92495")
    assert wait.cost_breakdown.delivery_cost_charged_to_margin_mad == Decimal("1391.60")
    assert wait.cost_breakdown.procurement_freight_mad == 0
    assert buy.cost_breakdown.procurement_freight_mad == 1000
    assert "PO027" in wait.evidence_ids and "PO027" not in buy.evidence_ids
    assert buy.variable_cost_mad - wait.variable_cost_mad == Decimal("7102.99")


def test_penalty_until_signed_amendment(reports):
    r = reports["CMD001"]
    plan = r.selected
    assert plan.cost_breakdown.penalties_mad == 2400 and plan.late_days == 2
    assert plan.cost_breakdown.overtime_labor_mad == 264
    assert (
        plan.if_deadline_amended_to_arrival.contribution_margin_mad - plan.contribution_margin_mad
        == 2400
    )
    assert r.recommendation == "REVIEW"


def test_budget_is_not_revenue(reports):
    r = reports["CMD006"]
    assert r.financial_feasibility and not r.within_budget
    assert r.revenue_mad == 175700
    assert r.selected.minimum_unit_price_mad == Decimal("14.61")
    assert not r.selected.minimum_within_budget


def test_split_and_alternate_schedule(reports):
    split = reports["CMD020"].selected
    assert split.transportation_cost_mad == Decimal("5863.48")
    assert len([q for q in split.evidence_ids if q.startswith("TQ")]) == 4
    alt = reports["CMD095"].selected
    assert alt.production_option == "alternative_1"
    assert alt.cost_breakdown.overtime_labor_mad == Decimal("145.20")
    assert alt.minimum_within_budget and not alt.fits_budget_without_discount_approval
