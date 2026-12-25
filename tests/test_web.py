"""Browser views use the opening report and keep workspace data separate."""

import asyncio
from html import unescape
from uuid import uuid4

import httpx
import pytest

from app import web
from app.main import app
from app.workspace.database import WorkspaceError


def get(path, status=200):
    async def send():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            return await client.get(path)

    response = asyncio.run(send())
    assert response.status_code == status
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-store"
    return response.text


@pytest.mark.parametrize("path", web.PAGES)
def test_layout(path):
    html = get(path)
    assert f'<a href="{path}" aria-current="page"' in html
    assert "07 Mar 2027" in html and "24 Mar 2027" in html
    assert '<html lang="en">' in html
    assert 'href="/intake"' in html


def test_intake_page_and_missing_draft():
    html = get("/intake")
    for field in (
        "company_name",
        "product_id",
        "history_id",
        "deadline_type",
        "max_unit_price",
        "site",
    ):
        assert f'id="{field}"' in html
    assert "Save and evaluate" in html and "Preview saves nothing" in html
    assert "could not be found" in get(f"/intake?draft={uuid4()}", 404)


def test_legacy_draft_is_normalized_and_safe(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    saved = SimpleNamespace(
        model_dump=lambda **kwargs: {},
        payload={
            "product_id": "BOX005",
            "product_description": "</script><script>alert(1)</script>",
            "delivery_deadline": "2027-03-19",
            "deadline_inclusive": False,
        },
    )
    monkeypatch.setattr(
        web,
        "workspace_transaction",
        lambda: nullcontext(SimpleNamespace(get_draft=lambda key: saved)),
    )
    html = get(f"/intake?draft={uuid4()}")
    assert '"deadline_type": "BEFORE"' in html and '"product_id": "BOX005"' in html
    assert "<script>alert(1)</script>" not in html


def test_opening_charts():
    rows = web.opening_orders()
    data = web.charts(rows)
    assert data["boxes"] == 1_608_000
    assert sum(d["orders"] for _, d in data["days"]) == len(rows) == 100
    assert {s["code"]: s["count"] for s in data["segments"]} == {
        "ACCEPT": 28,
        "REVIEW": 31,
        "RENEGOTIATE": 21,
        "NEEDS_CLARIFICATION": 14,
        "REJECT": 6,
    }
    assert "1,608,000 boxes" in " ".join(unescape(get("/")).split())


def test_order_filters_and_terms():
    html = get("/orders?status=RENEGOTIATE&deadline=2027-03-14&q=cmd054")
    assert html.count("data-row=") == 1
    assert "19.23 MAD" in html and "18.56 MAD" in html
    assert "Written buyer consent" in html
    assert "No matching records" in get("/orders?status=ACCEPT&q=cmd054")
    assert "Unknown" in get("/orders?q=cmd015")
    assert "Use a valid deadline" in get("/orders?deadline=wrong", 400)


def test_filters_survive_pagination_and_are_escaped():
    html = get("/orders?status=REVIEW&page=2")
    assert "?status=REVIEW&amp;page=3" in html
    assert "?status=REVIEW&amp;page=1" in html
    assert html.count("data-row=") == 10
    assert "&lt;script&gt;" in get("/customers?q=%3Cscript%3E")
    assert "Produce case Classic" in get("/products?q=BOX001")
    assert "Saffrane E-commerce" in get("/customers?q=C007")


def test_report_failure_is_local(monkeypatch, tmp_path):
    original = web.REPORT.read_text(encoding="utf-8-sig")
    report = tmp_path / "broken.csv"
    monkeypatch.setattr(web, "REPORT", report)
    for bad in (None, original.replace("CMD001", "CMD002"), original.replace("50000", "50001", 1)):
        if bad is not None:
            report.write_text(bad, encoding="utf-8")
        assert "Opening report missing" in get("/", 503)
    assert "BOX001" in get("/products")


def test_workspace_failure_is_local(monkeypatch):
    def unavailable():
        raise WorkspaceError("private error")

    monkeypatch.setattr(web, "workspace_transaction", unavailable)
    html = get("/drafts", 503)
    assert "Data unavailable" in html and "private error" not in html
    assert "CMD001" in get("/")
