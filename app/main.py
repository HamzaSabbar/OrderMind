"""OrderMind local API. Factory evaluation is read-only, workspace saves are explicit."""

from typing import Annotated

import httpx
from fastapi import FastAPI, HTTPException, Path, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError
from sqlalchemy import text
from sqlalchemy.exc import InterfaceError, OperationalError, SQLAlchemyError, TimeoutError

from app.api import router
from app.config import SNAPSHOT, config
from app.database import read_snapshot
from app.schemas.decision import EvaluationResult
from app.services.evaluation import evaluate_order
from app.services.history import ENGINE_VERSION, NotFound
from app.services.intake import IntakeError
from app.web import BASE
from app.web import router as web_router
from app.workspace.database import WorkspaceError
from app.workspace.repository import WorkspaceConflict

app = FastAPI(title="OrderMind", version=ENGINE_VERSION)
app.include_router(router)
app.include_router(web_router)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.exception_handler(NotFound)
async def missing_record(request: Request, exc: NotFound):
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(WorkspaceConflict)
async def edit_conflict(request: Request, exc: WorkspaceConflict):
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.exception_handler(WorkspaceError)
@app.exception_handler(SQLAlchemyError)
async def storage_failure(request: Request, exc: Exception):
    message = (
        "Workspace unavailable. Check saved state before retrying."
        if isinstance(exc, WorkspaceError)
        else "Factory database unavailable"
    )
    return JSONResponse(status_code=503, content={"detail": message})


@app.exception_handler(ValidationError)
async def invalid_inputs(request: Request, exc: ValidationError):
    errors = exc.errors(include_context=False, include_input=False, include_url=False)
    return JSONResponse(status_code=422, content={"detail": errors})


@app.exception_handler(IntakeError)
async def invalid_request(request: Request, exc: IntakeError):
    return JSONResponse(status_code=422, content={"detail": str(exc)})


class ErrorResponse(BaseModel):
    detail: str


@app.post(
    "/orders/{order_id}/evaluate",
    summary="Evaluate one pending order",
    response_model=EvaluationResult,
    responses={
        404: {"model": ErrorResponse, "description": "Unknown pending order"},
        503: {"model": ErrorResponse, "description": "Factory database unavailable"},
    },
)
def evaluate_pending_order(
    order_id: Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]+$", examples=["CMD007"])],
) -> EvaluationResult:
    """Evaluate the stored terms against the opening factory snapshot.

    Each call is independent and creates no reservations. All five recommendations
    return HTTP 200. Costs and margin at the top level describe the original
    proposal. See alternatives for rechecked changes and required approvals.
    Decimal amounts are strings in MAD excluding tax. Margin is a percentage.
    """
    try:
        result = evaluate_order(order_id)
    except (OperationalError, InterfaceError, TimeoutError) as exc:
        raise HTTPException(status_code=503, detail="Factory database unavailable") from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Unknown pending order")
    return result


def database_ready():
    try:
        with read_snapshot() as connection:
            return connection.scalar(
                text("SELECT EXISTS (SELECT 1 FROM ordermind.v_order_context)")
            )
    except SQLAlchemyError:
        return False


def partner_ready(url: str, path: str):
    try:
        response = httpx.get(f"{url}/openapi.json", timeout=3, trust_env=False)
        response.raise_for_status()
        return "get" in response.json()["paths"][path]
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        return False


@app.get("/health")
def health(response: Response):
    checks = {
        "database": database_ready(),
        "supplier": partner_ready(config["SUPPLIER_URL"], "/get_supplier_availability"),
        "transport": partner_ready(config["TRANSPORT_URL"], "/get_transport_quotes"),
    }
    ready = all(checks.values())
    if not ready:
        response.status_code = 503
    return {"status": "ok" if ready else "degraded", "checks": checks, "snapshot": SNAPSHOT}
