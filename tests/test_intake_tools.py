"""Real read-only factory and rolled-back test workspace for the intake tool boundary."""

from contextlib import contextmanager
from datetime import UTC, datetime

import pytest

from app.repositories import FactoryRepository
from app.schemas.intake_review import Claim, LookupReference, ManagerCorrection, Source
from app.schemas.request import ExistingCustomer, OrderRequest, ProspectReference
from app.services import evaluation
from app.services import intake_tools as tools
from app.workspace.database import workspace_engine
from app.workspace.repository import WorkspaceRepository

BUYER = ExistingCustomer(customer_id="C007")
SOURCE = Source(source_id="inbox", text="Same as last time")
PREVIEW = "preview_confirmed_order"


@pytest.fixture
def session():
    return tools.IntakeTools(SOURCE)


@pytest.fixture
def order():
    return OrderRequest.model_validate(
        {
            "customer": BUYER,
            "product": {"product_id": "BOX005"},
            "quantity": 3000,
            "commercial": {
                "max_unit_price": "4.35",
                "shipping_included": False,
                "proposed_unit_price": "3.99",
            },
            "delivery": {"destination": "Fez", "deadline": "2027-03-19", "deadline_type": "BY"},
        }
    )


@pytest.fixture
def workspace(monkeypatch):
    with workspace_engine().connect() as db, db.begin() as transaction:
        repo = WorkspaceRepository(db)

        @contextmanager
        def rolled_back():
            yield repo

        monkeypatch.setattr(tools, "workspace_transaction", rolled_back)
        monkeypatch.setattr(evaluation, "workspace_transaction", rolled_back)
        yield repo
        transaction.rollback()


def cite(result, field):
    return Claim(
        field=field, evidence=LookupReference(call_id=result.call_id, record_id=result.record_id)
    )


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("save_draft", {}),
        ("create_prospect", {}),
        ("save_evaluation", {}),
        ("select_buyer", {}),
        ("confirm", {}),
        ("preview_candidate_terms", {}),
        ("find_passages", {}),
        ("__dict__", {}),
        ("search_buyers", {"query": "  "}),
        ("search_buyers", {"query": "C007", "limit": 500}),
        ("read_buyer_context", {"customer_id": "C007"}),
        ("read_price_basis", {"product_id": "BOX024", "buyer_id": "C007"}),
        ("resolve_design", {"mode": "PREVIOUS_ORDER", "product_id": "BOX012"}),
        ("resolve_design", {"mode": "HISTORY"}),
        (PREVIEW, {"confirmed": True}),
        (PREVIEW, {"request": {}}),
    ],
)
def test_reject_unavailable_or_invalid_calls(session, name, args):
    with pytest.raises(tools.ToolDenied, match="arguments"):
        session.call(name, args)


def test_search_does_not_select_or_merge(session, workspace):
    name = session.call("search_buyers", {"query": "C007"}).matches[0].name
    prospect = workspace.create_prospect(name, email="private@example.test")
    matches = session.call("search_buyers", {"query": name}).matches
    assert {m.kind for m in matches} == {"PROSPECT", "EXISTING"}
    assert all(set(m.model_dump()) == {"buyer_id", "name", "kind"} for m in matches)
    for name_, args in [
        ("read_buyer_context", {}),
        ("resolve_design", {"mode": "PREVIOUS_ORDER"}),
        ("read_price_basis", {"product_id": "BOX024"}),
    ]:
        with pytest.raises(tools.ToolDenied):
            session.call(name_, args)
    session.select_buyer(ProspectReference(company_name=name, prospect_id=prospect.id))
    assert not session.call("read_buyer_context", {}).history
    assert session.call("read_price_basis", {"product_id": "BOX024"}).source == "SKU_STANDARD"
    assert (
        session.call("resolve_design", {"mode": "PREVIOUS_ORDER"}).status
        == "TECHNICAL_REVIEW_REQUIRED"
    )


def test_explicit_sku_no_history(session, monkeypatch):
    def forbidden(*args):
        pytest.fail("Unexpected private history read")

    monkeypatch.setattr(FactoryRepository, "get_order_history", forbidden)
    sku = session.call("resolve_design", {"mode": "SKU", "product_id": "BOX012"})
    assert sku.product_id == "BOX012" and sku.status == "CATALOG"
    for args in ({"mode": "CUSTOM"}, {"mode": "SKU", "product_id": "BOX01"}):
        assert session.call("resolve_design", args).status == "TECHNICAL_REVIEW_REQUIRED"
    session.select_buyer(ProspectReference(company_name="New"))
    assert (
        session.call("read_price_basis", {"product_id": "BOX999"}).status == "PRICE_REVIEW_REQUIRED"
    )


def test_selected_history_and_date():
    session = tools.IntakeTools(SOURCE, datetime(2027, 2, 11, tzinfo=UTC))
    session.select_buyer(BUYER)
    history = session.call("read_buyer_context", {}).history
    assert len(history) == 5 and history[0].record_id == "H00698"
    assert set(history[0].model_dump()) == {"record_id", "product_id", "ordered"}
    assert session.call("resolve_design", {"mode": "PREVIOUS_ORDER"}).record_id == "H00698"
    for key in ("H00100", "H00700", "unknown"):
        result = session.call("resolve_design", {"mode": "HISTORY", "history_id": key})
        assert result.status == "TECHNICAL_REVIEW_REQUIRED"
        assert "product_id" not in result.model_dump()


def test_selection_change_purges_evidence_and_confirmation(session, order):
    session.select_buyer(BUYER)
    last = session.call("resolve_design", {"mode": "PREVIOUS_ORDER"})
    assert last.product_id == "BOX012" and last.record_id == "H00700"
    earlier = session.call("resolve_design", {"mode": "HISTORY", "history_id": "H00698"})
    assert earlier.product_id == "BOX024"
    price = session.call("read_price_basis", {"product_id": "BOX024"})
    assert price.source == "NEGOTIATED"
    mixed = session.assess((cite(last, "product_id"), cite(price, "factory_unit_price")))
    assert [c.field for c in mixed.candidates] == ["product_id"]
    assert any(
        q.field == "factory_unit_price" and q.status == "UNSUPPORTED" for q in mixed.clarifications
    )
    claims = (
        cite(earlier, "product_id"),
        cite(price, "factory_unit_price"),
        cite(price, "max_unit_price"),
    )
    result = session.assess(claims)
    assert {c.field: c.value for c in result.candidates} == {
        "product_id": "BOX024",
        "factory_unit_price": price.factory_unit_price,
    }
    session.confirm(order)
    session.select_buyer(ExistingCustomer(customer_id="C001"))
    with pytest.raises(tools.ToolDenied):
        session.call(PREVIEW, {})
    with pytest.raises(tools.ToolDenied):
        session.confirm(order)
    session.select_buyer(BUYER)
    assert session.assess(claims).candidates == ()
    edit = ManagerCorrection(field="customer_id", value="C001", action_id="change")
    session.assess((), corrections=(edit,))
    with pytest.raises(tools.ToolDenied):
        session.call("read_buyer_context", {})


def test_site_scope_and_revision(session, workspace, order):
    other = workspace.create_site("Fez", customer_id="C001")
    owned = workspace.create_site("Fez", customer_id="C007")
    session.select_buyer(BUYER)
    with pytest.raises(tools.ToolDenied):
        session.call("read_buyer_context", {"site_id": str(other.id)})
    with pytest.raises(tools.ToolDenied):
        session.confirm(order, site_id=other.id)
    context = session.call("read_buyer_context", {"site_id": str(owned.id)})
    assert len(context.sites) == 1
    ref = LookupReference(call_id=context.call_id, record_id=context.sites[0].record_id)
    assert session.assess((Claim(field="destination", evidence=ref),)).candidates[0].value == "Fez"
    session.confirm(order, site_id=owned.id)
    workspace.update_site(owned.id, owned.revision, conditions={"notice_hours": 12})
    with pytest.raises(tools.ToolDenied, match="Reconfirm"):
        session.call(PREVIEW, {})
    with pytest.raises(tools.ToolDenied, match="confirmation"):
        session.call(PREVIEW, {})


def test_confirmation_and_read_only_preview(session, order, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected write or opening-order read")

    for method in ("_insert", "_update", "save_evaluation", "create_draft"):
        monkeypatch.setattr(WorkspaceRepository, method, forbidden)
    monkeypatch.setattr(FactoryRepository, "get_order", forbidden)
    session.select_buyer(BUYER)
    with pytest.raises(tools.ToolDenied):
        session.call(PREVIEW, {})
    session.confirm(order)
    result = session.call(PREVIEW, {})
    assert result.recommendation == evaluation.evaluate_request(order).recommendation
    assert set(result.model_dump()) == {
        "call_id",
        "recommendation",
        "missing_fields",
        "constraints",
        "required_approvals",
    }
    session.assess(())
    with pytest.raises(tools.ToolDenied):
        session.call(PREVIEW, {})
