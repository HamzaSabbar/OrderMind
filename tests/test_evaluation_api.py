"""Phase 10 checks for the Python and HTTP evaluation interfaces."""

import asyncio

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from app.database import read_snapshot
from app.integrations.transport import TransportClient, TransportError
from app.main import app
from app.repositories import FactoryRepository
from app.services import evaluation
from app.services.decision import make_decision
from app.services.evaluation import evaluate_order


@pytest.fixture(scope="module")
def live():
    with httpx.Client(base_url="http://127.0.0.1:8000", trust_env=False, timeout=30) as client:
        yield client


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("CMD007", "ACCEPT"),
        ("CMD054", "RENEGOTIATE"),
        ("CMD001", "REVIEW"),
        ("CMD006", "REJECT"),
        ("CMD015", "NEEDS_CLARIFICATION"),
    ],
)
def test_live_decision_matches_engine(live, key, expected):
    response = live.post(f"/orders/{key}/evaluate")
    assert response.status_code == 200
    data = response.json()
    assert data["recommendation"] == expected
    with read_snapshot() as db:
        decision = make_decision(FactoryRepository(db), key)
    assert data == decision.model_dump(mode="json")


def test_openapi(live):
    schema = live.get("/openapi.json").raise_for_status().json()
    endpoint = schema["paths"]["/orders/{order_id}/evaluate"]["post"]
    assert "requestBody" not in endpoint
    assert set(endpoint["responses"]) == {"200", "404", "422", "503"}
    success = endpoint["responses"]["200"]["content"]["application/json"]["schema"]
    assert success["$ref"] == "#/components/schemas/EvaluationResult"


def test_lookup_and_method_errors(live):
    assert evaluate_order("CMD999") is None
    response = live.post("/orders/CMD999/evaluate")
    assert response.status_code == 404
    assert response.json() == {"detail": "Unknown pending order"}
    assert live.post("/orders/bad%20id/evaluate").status_code == 422
    assert live.get("/orders/CMD007/evaluate").status_code == 405


def test_single_snapshot_and_quote_lookups_only(monkeypatch):
    snapshots = []

    def track():
        snapshots.append(read_snapshot())
        return snapshots[-1]

    monkeypatch.setattr(evaluation, "read_snapshot", track)
    send = httpx.Client.send
    paths = []

    def quotes(client, request, **kwargs):
        assert request.method == "GET"
        assert request.url.path in {"/get_supplier_availability", "/get_transport_quotes"}
        paths.append(request.url.path)
        return send(client, request, **kwargs)

    monkeypatch.setattr(httpx.Client, "send", quotes)
    decision = evaluate_order("CMD054")
    assert decision.alternatives[0].changes == ("PRICE", "DEADLINE", "SPLIT")
    assert len(snapshots) == 1
    assert "/get_transport_quotes" in paths


async def local_post():
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.post("/orders/CMD007/evaluate")


def test_database_outage(monkeypatch):
    def unavailable():
        raise OperationalError("private statement", {}, RuntimeError("private connection details"))

    monkeypatch.setattr(evaluation, "read_snapshot", unavailable)
    response = asyncio.run(local_post())
    assert response.status_code == 503
    assert response.json() == {"detail": "Factory database unavailable"}


def test_quote_outage_returns_review(monkeypatch):
    def unavailable(*args):
        raise TransportError("TRANSPORT_SERVICE_UNAVAILABLE")

    monkeypatch.setattr(TransportClient, "get_transport_quotes", unavailable)
    response = asyncio.run(local_post())
    assert response.status_code == 200
    assert response.json()["recommendation"] == "REVIEW"
    assert "TRANSPORT_SERVICE_UNAVAILABLE" in response.json()["constraints"]
