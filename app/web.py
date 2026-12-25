"""Local English workspace. Opening recommendations are a report, never a live run."""

import csv
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.config import LAST_TRANSPORT_DEPARTURE, SNAPSHOT
from app.database import read_snapshot
from app.integrations.transport import VEHICLE_RULES
from app.repositories import FactoryRepository
from app.schemas.api import DraftPayload
from app.services.intake import IntakeError
from app.workspace.database import WorkspaceError, workspace_transaction

BASE = Path(__file__).resolve().parent
REPORT = BASE.parent / "reports" / "orders.csv"
router = APIRouter(include_in_schema=False)
templates = Jinja2Templates(directory=BASE / "templates")
PAGES = {
    "/": ("Dashboard", "grid", "Opening batch"),
    "/orders": ("Opening orders", "orders", "Independent recommendations from the opening batch"),
    "/drafts": ("Drafts", "draft", "Saved requests, most recently edited first"),
    "/evaluations": ("Evaluations", "history", "Saved workspace results, newest first"),
    "/compare": (
        "Compare",
        "compare",
        "Check versions of one request or compare independent orders.",
    ),
    "/customers": ("Customers", "people", "Registered factory accounts"),
    "/prospects": ("Prospects", "person", "First orders require commercial approval"),
    "/products": ("Products", "box", "Catalog prices in MAD per box, excluding tax and freight"),
}
DECISIONS = {
    "ACCEPT": "Accept",
    "REVIEW": "Review",
    "RENEGOTIATE": "Renegotiate",
    "NEEDS_CLARIFICATION": "Needs clarification",
    "REJECT": "Reject",
}
PAGE_SIZE = 10


class ReportError(Exception):
    pass


def opening_orders():
    with read_snapshot() as db:
        orders = (
            db.execute(
                text("""
            SELECT order_id, customer_id, customer_name, destination, quantity,
                   product_id, last_delivery_date
            FROM ordermind.v_order_context ORDER BY order_id
        """)
            )
            .mappings()
            .all()
        )
    try:
        with REPORT.open(encoding="utf-8-sig", newline="") as source:
            rows = list(csv.DictReader(source, strict=True))
        by_id = {row["order_id"]: row for row in rows}
        if not orders or len(rows) != len(orders) or len(by_id) != len(rows):
            raise ReportError
        result = []
        for order in orders:
            row = by_id[order.order_id]
            if (
                row["recommendation"] not in DECISIONS
                or row["quantity"] != str(order.quantity)
                or row["product_id"] != (order.product_id or "")
                or row["opening_deadline"] != order.last_delivery_date.isoformat()
                or not row["justification"]
            ):
                raise ReportError
            result.append({**row, **order})
        return result
    except (OSError, UnicodeError, csv.Error, KeyError) as exc:
        raise ReportError from exc


def charts(rows):
    counts = Counter(row["recommendation"] for row in rows)
    segments = []
    offset = 0
    for code, label in DECISIONS.items():
        share = 100 * counts[code] / len(rows)
        segments.append(
            {"code": code, "label": label, "count": counts[code], "share": share, "offset": offset}
        )
        offset += share
    days = defaultdict(lambda: {"orders": 0, "boxes": 0})
    for row in rows:
        day = days[row["last_delivery_date"]]
        day["orders"] += 1
        day["boxes"] += row["quantity"]
    return {
        "segments": segments,
        "days": sorted(days.items()),
        "boxes": sum(d["boxes"] for d in days.values()),
    }


def list_page(path, q, start):
    paging = {"limit": PAGE_SIZE + 1, "offset": start}
    if path in ("/products", "/customers"):
        with read_snapshot() as db:
            factory = FactoryRepository(db)
            search = factory.search_customers if path == "/customers" else factory.search_products
            return search(q, **paging)
    with workspace_transaction() as repo:
        if path == "/prospects":
            return repo.search_prospects(q, **paging)
        if path == "/drafts":
            return repo.list_drafts(**paging)
        return repo.list_evaluations(**paging)


def page(request: Request, q: str = "", status: str = "", deadline: str = "", page: str = "1"):
    path = request.url.path
    title, icon, subtitle = PAGES[path]
    context = {
        "path": path,
        "pages": PAGES,
        "title": title,
        "icon_name": icon,
        "subtitle": subtitle,
        "snapshot": SNAPSHOT,
        "cutoff": LAST_TRANSPORT_DEPARTURE,
        "decisions": DECISIONS,
    }
    code = 200
    try:
        number = int(page) if page.isascii() and page.isdigit() and len(page) <= 7 else 1
        number = max(1, number)
        start = (number - 1) * PAGE_SIZE
        q = q.strip()
        filters = {"q": q} if q else {}
        if path == "/compare":
            with workspace_transaction() as repo:
                context["choices"] = repo.comparison_choices()
            with read_snapshot() as db:
                context["opening"] = (
                    db.execute(
                        text(
                            "SELECT order_id, customer_id, customer_name, destination, product_id, quantity "
                            "FROM ordermind.v_order_context ORDER BY order_id"
                        )
                    )
                    .mappings()
                    .all()
                )
            rows = []
        elif path in ("/", "/orders"):
            rows = opening_orders()
            if path == "/":
                context.update(charts(rows))
                context.update(total=len(rows))
                rows = rows[:5]
            else:
                if status in DECISIONS:
                    filters["status"] = status
                    rows = [row for row in rows if row["recommendation"] == status]
                if deadline:
                    try:
                        selected = date.fromisoformat(deadline)
                    except ValueError:
                        raise ReportError("Use a valid deadline in YYYY-MM-DD format.") from None
                    filters["deadline"] = selected.isoformat()
                    rows = [row for row in rows if row["last_delivery_date"] == selected]
                if q:
                    rows = [
                        row
                        for row in rows
                        if any(
                            q.casefold() in (row[field] or "").casefold()
                            for field in (
                                "customer_name",
                                "customer_id",
                                "order_id",
                                "product_id",
                                "destination",
                            )
                        )
                    ]
                context.update(total=len(rows))
                rows = rows[start:]
        else:
            rows = list_page(path, q, start)
        context.update(
            rows=rows[:PAGE_SIZE],
            filters=filters,
            q=q,
            number=number,
            previous="?" + urlencode(dict(filters, page=number - 1)) if number > 1 else None,
            following="?" + urlencode(dict(filters, page=number + 1))
            if len(rows) > PAGE_SIZE
            else None,
        )
    except ReportError as exc:
        code = 400 if str(exc) else 503
        context["error"] = (
            str(exc)
            or "Opening report missing or inconsistent. Check reports/orders.csv against the factory snapshot."
        )
    except (WorkspaceError, SQLAlchemyError):
        code = 503
        context["error"] = "Data unavailable. Check the local database and try again."
    return templates.TemplateResponse(
        request=request,
        name="page.html",
        context=context,
        status_code=code,
        headers={"Cache-Control": "no-store"},
    )


@router.get("/intake")
def intake(request: Request, draft: UUID | None = None):
    context = {
        "path": "/drafts",
        "pages": PAGES,
        "title": "Edit draft" if draft else "New order",
        "subtitle": "Save incomplete details or preview an independent evaluation.",
        "snapshot": SNAPSHOT,
        "cutoff": LAST_TRANSPORT_DEPARTURE,
        "decisions": DECISIONS,
        "intake": True,
        "initial": None,
        "restrictions": list(VEHICLE_RULES),
    }
    code = 200
    if draft:
        try:
            with workspace_transaction() as repo:
                saved = repo.get_draft(draft)
            if saved is None:
                context["error"] = "This draft could not be found."
                code = 404
            else:
                data = saved.model_dump(mode="json")
                data["payload"] = DraftPayload.model_validate(saved.payload).model_dump(
                    mode="json", exclude_unset=True
                )
                context["initial"] = data
        except (ValidationError, IntakeError):
            code = 422
            context["error"] = "This draft contains unsupported inputs. It has been left unchanged."
        except WorkspaceError:
            code = 503
            context["error"] = "Draft unavailable. Check the local workspace."
    return templates.TemplateResponse(
        request=request,
        name="page.html",
        context=context,
        status_code=code,
        headers={"Cache-Control": "no-store"},
    )


for route in PAGES:
    router.add_api_route(route, page, methods=["GET"])
