"""Exercise the FastAPI routes with real local quotes and rolled-back workspace edits."""

import asyncio
from contextlib import contextmanager
from uuid import uuid4

import httpx
import pytest

from app import api
from app.integrations.supplier import QuoteError, SupplierClient
from app.integrations.transport import TransportClient, TransportError
from app.main import app
from app.services import evaluation, history
from app.workspace.database import WorkspaceError, workspace_engine
from app.workspace.repository import WorkspaceRepository


@pytest.fixture
def call(monkeypatch):
    # One outer rollback per test. Route transactions use their own savepoints.
    with workspace_engine().connect() as db, db.begin() as transaction:

        @contextmanager
        def workspace():
            with db.begin_nested():
                yield WorkspaceRepository(db)

        for module in (api, history, evaluation):
            monkeypatch.setattr(module, "workspace_transaction", workspace)

        async def send(method, path, body):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test/api/"
            ) as client:
                return await client.request(method, path, json=body)

        def request(method, path, body=None, status=200):
            response = asyncio.run(send(method, path, body))
            assert response.status_code == status, response.text[:500]
            return response.json()

        yield request
        transaction.rollback()


@pytest.fixture
def payload():
    return {
        "quantity": 3000,
        "product": {"product_id": "BOX005"},
        "commercial": {
            "pricing_mode": "AUTOMATIC",
            "max_unit_price": "4.35",
            "shipping_included": True,
        },
        "delivery": {"destination": "Fez", "deadline": "2027-03-19", "deadline_type": "BY"},
    }


@pytest.fixture
def draft(call, payload):
    return call("POST", "drafts", {"customer_id": "C007", "payload": payload}, 201)


def command(revision=1, **extras):
    return {"request_id": str(uuid4()), "expected_revision": revision, **extras}


def test_live_schema_and_readonly_quote(payload):
    with httpx.Client(base_url="http://127.0.0.1:8000", trust_env=False, timeout=30) as client:
        schema = client.get("/openapi.json").raise_for_status().json()
        assert schema["info"]["version"] == "0.1.1"
        assert "/api/drafts/{draft_id}/evaluate" in schema["paths"]
        request = {**payload, "customer": {"type": "EXISTING", "customer_id": "C007"}}
        result = client.post("/api/requests/evaluate", json=request).raise_for_status().json()
        assert result == evaluation.evaluate_request(request).model_dump(mode="json")
        assert result["quotation"]["carrier_quote_ids"] == ["TQ0007"]


def test_carrier_outage_and_recovery_preserve_review(call, draft, monkeypatch):
    def outage(*args, **kwargs):
        raise TransportError("TRANSPORT_SERVICE_UNAVAILABLE")

    path = f"drafts/{draft['id']}"
    with monkeypatch.context() as faults:
        faults.setattr(TransportClient, "get_transport_quotes", outage)
        failed = call("POST", path + "/evaluate", command())
    result = failed["result"]
    assert result["recommendation"] == "REVIEW"
    assert result["production_feasibility"] and "UNVERIFIED_ROUTE" in result["constraints"]
    assert result["proposed_unit_price"] is result["margin_ratio"] is None
    recovered = call("POST", path + "/evaluate", command())
    assert recovered["result"]["recommendation"] == "ACCEPT"
    assert recovered["result"]["margin_ratio"] == "31.62"
    assert call("GET", "evaluations/" + failed["id"]) == failed
    assert call("GET", path) == draft


def test_supplier_outage_does_not_create_false_rejection(call, monkeypatch):
    def outage(*args, **kwargs):
        raise QuoteError("SUPPLIER_SERVICE_UNAVAILABLE")

    draft = call(
        "POST",
        "drafts",
        {
            "customer_id": "C001",
            "payload": {
                "product": {"product_id": "BOX007"},
                "quantity": 14000,
                "commercial": {
                    "pricing_mode": "MANUAL",
                    "proposed_unit_price": "15.05",
                    "shipping_included": True,
                    "max_unit_price": "16.40",
                },
                "delivery": {
                    "destination": call("GET", "customers/C001")["registered_site"]["city"],
                    "deadline": "2027-03-16",
                    "deadline_type": "BY",
                },
            },
        },
        201,
    )
    monkeypatch.setattr(SupplierClient, "discover", outage)
    result = call("POST", f"drafts/{draft['id']}/preview")
    assert result["recommendation"] == "REVIEW"
    assert "SUPPLIER_SERVICE_UNAVAILABLE" in result["constraints"]
    assert call("GET", f"drafts/{draft['id']}/versions") == []


def test_branch_uses_frozen_version_without_overwriting_newer_work(call, draft, payload):
    path = "drafts/" + draft["id"]
    parent = call("POST", path + "/evaluate", command())
    edit = call("PATCH", path, {"expected_revision": 1, "payload": {"quantity": 123}})
    url = "evaluations/" + parent["id"] + "/scenarios"
    terms = dict(
        payload["commercial"],
        request_id=str(uuid4()),
        quantity=3000,
        deadline="2027-03-19",
        deadline_type="BY",
    )
    call("POST", url, terms, 422)
    call("POST", url, {**terms, "customer_id": "C001"}, 422)
    call("POST", url, {**terms, "pricing_mode": "MANUAL"}, 422)
    assert not call("GET", url)
    terms.update(quantity=4000, shipping_included=False)
    child = call("POST", url, terms)
    assert child["result"]["quantity"] == 4000
    assert child["result"]["shipping_included"] is False
    assert call("POST", url, terms) == child
    call("POST", url, {**terms, "quantity": 4500}, 409)
    assert call("GET", path) == edit
    assert call("GET", "evaluations/" + parent["id"]) == parent
    (link,) = call("GET", url)
    assert link["evaluation_id"] == child["id"]
    version = call("GET", "versions/" + child["version_id"])
    assert version["resolved_inputs"]["scenario_source"] == parent["id"]
    assert version["draft_revision"] == 1
    assert version["input_snapshot"]["draft"]["customer_id"] == "C007"
    assert len(call("GET", path + "/versions")) == 2


def test_saved_evidence_is_frozen(call, payload):
    body = {**payload, "quantity": 23000}
    draft = call("POST", "drafts", {"customer_id": "C007", "payload": body}, 201)
    key = "drafts/" + draft["id"]
    saved = call("POST", key + "/evaluate", command())
    path = "versions/" + saved["version_id"]
    evidence = call("GET", path)["resolved_inputs"]["inventory"]
    assert evidence["production_starts"] == 1021
    assert len(evidence["materials"]) == 4
    current = call("GET", "products/BOX005/inventory?quantity=23000")
    assert current["materials"] == evidence["materials"]
    call("PATCH", key, {"expected_revision": 1, "payload": payload})
    assert call("GET", path)["resolved_inputs"]["inventory"] == evidence
    call("GET", "products/BOX005/inventory?quantity=0", status=422)
    call("GET", "products/UNKNOWN/inventory?quantity=1", status=404)


def test_form_prospect_site_and_edit(call, payload):
    name = "Intake " + str(uuid4())
    delivery = {**payload["delivery"], "receiving_site": {"address": "Dock A"}}
    body = {
        "new_prospect": {"company_name": name},
        "remember_site": True,
        "payload": {**payload, "delivery": delivery},
    }
    saved = call("POST", "intake/drafts", body)
    assert saved["prospect_id"] and saved["site_id"]
    assert "receiving_site" not in saved["payload"]["delivery"]
    site = call("GET", "sites/" + saved["site_id"])
    assert site["prospect_id"] == saved["prospect_id"]
    assert site["conditions"] == {"address": "Dock A"}
    result = call("POST", f"drafts/{saved['id']}/preview")
    assert result["recommendation"] == "NEEDS_CLARIFICATION"
    assert result["production_feasibility"]
    edit = {
        "draft_id": saved["id"],
        "expected_revision": 1,
        "customer_id": "C007",
        "payload": payload,
    }
    updated = call("POST", "intake/drafts", edit)
    assert updated["revision"] == 2 and updated["site_id"] is None
    assert updated["prospect_id"] is None and updated["customer_id"] == "C007"
    call("POST", "intake/drafts", edit, 409)
    record = call("POST", f"drafts/{saved['id']}/evaluate", command(2))
    assert record["result"]["recommendation"] == "ACCEPT"


def test_form_errors_leave_no_partial_profile(call):
    key = str(uuid4())
    body = {"new_prospect": {"company_name": key}, "payload": {}}
    call("POST", "intake/drafts", {**body, "customer_id": "C007"}, 422)
    call("POST", "intake/drafts", {**body, "remember_site": True}, 422)
    call("POST", "intake/drafts", {**body, "site_id": str(uuid4())}, 404)
    assert call("GET", "prospects?q=" + key) == []


def test_form_reuses_site_and_protects_source(call):
    original = call("POST", "drafts", {"source_order_id": "CMD007"}, 201)
    site = call("POST", "sites", {"customer_id": "C007", "city": "Fez"}, 201)
    edit = {
        "draft_id": original["id"],
        "expected_revision": 1,
        "customer_id": "C007",
        "site_id": site["id"],
        "payload": {"quantity": 3000},
    }
    call("POST", "intake/drafts", {**edit, "customer_id": "C001"}, 422)
    updated = call("POST", "intake/drafts", edit)
    assert updated["site_id"] == site["id"] and updated["source_order_id"] == "CMD007"
    assert updated["payload"] == {"quantity": 3000}


def test_documented_preview_examples(call):
    examples = app.openapi()["paths"]["/api/requests/evaluate"]["post"]["requestBody"]["content"][
        "application/json"
    ]["examples"]
    priced = call("POST", "requests/evaluate", examples["inclusive"]["value"])
    assert priced["recommendation"] == "ACCEPT" and priced["margin_ratio"] == "31.62"
    partial = call("POST", "requests/evaluate", examples["prospect"]["value"])
    assert partial["recommendation"] == "NEEDS_CLARIFICATION"
    assert partial["missing_fields"] == ["receiving_site.notice_hours"]
    assert partial["production_starts"] == 1021 and partial["margin_ratio"] is None


def test_catalog_and_bound_queries(call):
    (buyer,) = call("GET", "customers?q=c007")
    details = call("GET", "customers/C007")
    assert details["buyer"] == buyer and details["registered_site"]["city"] == "Fez"
    assert details["contract"]["customer_id"] == "C007"
    assert details["history"] and all(h["customer_id"] == "C007" for h in details["history"])
    assert call("GET", "products?q=BOX005") == [call("GET", "products/BOX005")]
    assert call("GET", "customers/C007/prices/BOX005")["negotiated_price"] == "3.99"
    assert call("GET", "products?limit=1&offset=1") == call("GET", "products?limit=2")[1:]
    assert call("GET", "customers?q=%25") == []
    call("GET", "products?limit=101", status=422)
    call("GET", "customers/UNKNOWN", status=404)
    call("GET", "customers/C007/prices/UNKNOWN", status=404)


def test_workspace_prospect_site_and_conditional_review(call, payload):
    name = "API test " + str(uuid4())
    buyer = call("POST", "prospects", {"company_name": name}, 201)
    path = "prospects/" + buyer["id"]
    assert call("GET", path) == buyer
    updated = call("PATCH", path, {"expected_revision": 1, "contact_name": "Example"})
    assert updated["revision"] == 2
    assert call("GET", "prospects?q=" + buyer["company_name"].split()[-1]) == [updated]
    call("PATCH", path, {"expected_revision": 1, "phone": "123"}, 409)
    call("PATCH", path, {"expected_revision": 2, "company_name": None}, 422)
    site = call("POST", "sites", {"prospect_id": buyer["id"], "city": "Fez"}, 201)
    path = "sites/" + site["id"]
    assert call("GET", path) == site
    assert call("GET", "sites?prospect_id=" + buyer["id"]) == [site]
    req = {
        **payload,
        "customer": {"type": "PROSPECT", "prospect_id": buyer["id"], "company_name": name},
    }
    route = "requests/evaluate?site_id=" + site["id"]
    partial = call("POST", route, req)
    assert partial["recommendation"] == "NEEDS_CLARIFICATION" and partial["production_feasibility"]
    assert partial["proposed_unit_price"] is None
    conditions = {
        "address": "Example warehouse",
        "receiving_days": [1, 2, 3, 4, 5, 6],
        "opens_at": "09:00",
        "closes_at": "16:00",
        "unloading_minutes": 90,
        "max_pallets_per_drop": 32,
        "appointment_required": True,
        "notice_hours": 24,
        "vehicle_restrictions": ["Tail lift required"],
    }
    assert call("PATCH", path, {"expected_revision": 1, "conditions": conditions})["revision"] == 2
    result = call("POST", route, req)
    assert result["recommendation"] == "REVIEW" and result["financial_feasibility"]
    assert result["quotation"]["factory_price_source"] == "SKU_STANDARD"
    assert f"WORKSPACE_SITE:{site['id']}:v2" in result["evidence_ids"]
    saved_draft = call(
        "POST",
        "drafts",
        {"prospect_id": buyer["id"], "site_id": site["id"], "payload": payload},
        201,
    )
    saved = call("POST", f"drafts/{saved_draft['id']}/evaluate", command())
    assert saved["result"]["quotation"] == result["quotation"]
    version = call("GET", "versions/" + saved["version_id"])
    assert version["input_snapshot"]["prospect"] == updated
    assert version["input_snapshot"]["site"]["revision"] == 2
    assert version["resolved_inputs"]["context"]["pricing"]["source"] == "SKU_STANDARD"


def test_draft_save_preview_retry_and_immutable_history(call, draft, payload, monkeypatch):
    key = draft["id"]
    path = f"drafts/{key}"
    assert call("GET", path) == draft
    assert draft in call("GET", "drafts")
    preview = call("POST", path + "/preview?expected_revision=1")
    assert preview["quotation"]["selling_unit_price"] == "4.12"
    assert call("GET", f"evaluations?draft_id={key}") == call("GET", path + "/versions") == []
    first = command()
    saved = call("POST", path + "/evaluate", first)
    assert saved["result"] == preview and saved["engine_version"] == "0.1.1"
    assert saved["factory_snapshot"].startswith("2027-03-07T08:00:00")
    assert call("GET", "evaluations/" + saved["id"]) == saved
    version = call("GET", "versions/" + saved["version_id"])
    assert version["input_snapshot"]["draft"] == draft
    assert version["resolved_inputs"]["request"]["quantity"] == 3000
    assert version["resolved_inputs"]["context"]["pricing"]["negotiated_price"] == "3.99"
    assert call("GET", path + "/versions") == [version]
    call("POST", path + "/evaluate", command(parent_evaluation_id=saved["id"]), 422)
    changed = {**payload, "quantity": 4000}
    edit = {"expected_revision": 1, "payload": changed}
    assert call("PATCH", path, edit)["revision"] == 2
    call("PATCH", path, edit, 409)
    call("POST", path + "/preview?expected_revision=1", status=409)
    call("POST", path + "/evaluate", command(), 409)
    call("POST", path + "/evaluate", {**first, "expected_revision": 2}, 409)
    second = command(2, parent_evaluation_id=saved["id"])
    child = call("POST", path + "/evaluate", second)
    assert child["result"]["quantity"] == 4000 and child["version_id"] != saved["version_id"]
    (link,) = call("GET", "evaluations/" + saved["id"] + "/scenarios")
    assert link["evaluation_id"] == child["id"]
    assert link["changes"]["payload"]["before"]["quantity"] == 3000
    assert link["changes"]["payload"]["after"]["quantity"] == 4000
    assert call("GET", "versions/" + saved["version_id"]) == version

    def no_recompute():
        pytest.fail("A retry must use the saved decision")

    monkeypatch.setattr(history, "read_snapshot", no_recompute)
    assert call("POST", path + "/evaluate", first) == saved
    assert call("POST", path + "/evaluate", second) == child
    assert call("GET", f"evaluations?draft_id={key}") == [child, saved]
    assert call("GET", path + "/versions?limit=1&offset=1") == [version]


def test_stale_change_during_evaluation_prevents_writes(call, draft, monkeypatch):
    path = "drafts/" + draft["id"]
    original = history.decide_context

    def race(*args):
        result = original(*args)
        with history.workspace_transaction() as repo:
            repo.update_draft(draft["id"], 1, payload={"quantity": 5000})
        return result

    monkeypatch.setattr(history, "decide_context", race)
    call("POST", path + "/evaluate", command(), 409)
    assert call("GET", path + "/versions") == []
    assert call("GET", "evaluations?draft_id=" + draft["id"]) == []


def test_invalid_links_and_workspace_ownership(call, payload, draft):
    site = call("POST", "sites", {"customer_id": "C008", "city": "Fez"}, 201)
    call("GET", "sites", status=422)
    call("POST", "sites", {"customer_id": "UNKNOWN", "city": "Fez"}, 404)
    call("POST", "sites", {"customer_id": "C007", "prospect_id": str(uuid4()), "city": "Fez"}, 422)
    call("POST", "drafts", {"customer_id": "C007", "site_id": site["id"]}, 422)
    call("PATCH", "drafts/" + draft["id"], {"expected_revision": 1, "site_id": site["id"]}, 422)
    assert call("GET", "drafts/" + draft["id"]) == draft
    req = {**payload, "customer": {"type": "EXISTING", "customer_id": "C007"}}
    call("POST", "requests/evaluate?site_id=" + site["id"], req, 422)
    saved = call("POST", f"drafts/{draft['id']}/evaluate", command())
    other = call("POST", "drafts", {"customer_id": "C007", "payload": payload}, 201)
    call("POST", f"drafts/{other['id']}/evaluate", command(parent_evaluation_id=saved["id"]), 422)
    assert call("GET", f"drafts/{other['id']}/versions") == []


@pytest.mark.parametrize(
    "payload",
    [
        {"customer": {"type": "EXISTING", "customer_id": "C007"}},
        {"order_id": "CMD007"},
        {"quantity": True},
        {"commercial": {"negotiated_price": "1.20"}},
        {"product": {}, "product_id": "BOX005"},
        {"delivery": False},
    ],
)
def test_server_fields_and_malformed_drafts(call, payload):
    call("POST", "drafts", {"payload": payload}, 422)


def test_incomplete_draft_and_unknown_ids(call):
    saved = call("POST", "drafts", {"payload": {"product_id": "BOX005"}}, 201)
    assert saved["payload"] == {"product": {"product_id": "BOX005"}}
    path = "drafts/" + saved["id"]
    call("POST", path + "/evaluate", command(), 422)
    call("POST", path + "/evaluate", {**command(), "result": {"recommendation": "ACCEPT"}}, 422)
    assert call("GET", path + "/versions") == []
    for name in ("prospects", "sites", "drafts", "evaluations", "versions"):
        call("GET", name + "/" + str(uuid4()), status=404)
    call("POST", f"drafts/{uuid4()}/evaluate", command(), 404)


def test_workspace_error_is_safe(call, monkeypatch):
    def unavailable():
        raise WorkspaceError("private database details")

    monkeypatch.setattr(api, "workspace_transaction", unavailable)
    error = call("GET", "drafts", status=503)
    assert "private" not in error["detail"]
