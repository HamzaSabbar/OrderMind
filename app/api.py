"""Local intake and history API. Only explicit workspace operations write data."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, HTTPException, Query

from app.database import read_snapshot
from app.repositories import FactoryRepository
from app.schemas.api import (
    DraftCreate,
    DraftEdit,
    EvaluationSave,
    IntakeSave,
    ProspectCreate,
    ProspectEdit,
    ScenarioSave,
    SiteCreate,
    SiteEdit,
)
from app.schemas.decision import EvaluationResult, QuotedEvaluation
from app.schemas.inventory import InventoryPlan
from app.schemas.records import Customer, Product
from app.schemas.request import ExistingCustomer, OrderRequest
from app.services.buyers import BuyerProfile, FactoryPrice, resolve_buyer, resolve_factory_price
from app.services.evaluation import evaluate_draft, evaluate_request
from app.services.history import draft_inputs, required, save_draft_evaluation, save_scenario
from app.services.inventory import InventoryDataError, inventory_snapshot
from app.workspace.database import workspace_transaction
from app.workspace.records import Draft, Evaluation, OrderVersion, Prospect, ReceivingSite, Scenario
from app.workspace.repository import WorkspaceConflict

router = APIRouter(
    prefix="/api",
    responses={
        404: {"description": "Unknown record"},
        409: {"description": "Conflicting edit or retry"},
        503: {"description": "Database unavailable"},
    },
)
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]
Decision = QuotedEvaluation | EvaluationResult
REQUEST_EXAMPLES = {
    "inclusive": {
        "summary": "Registered customer, automatic price including delivery",
        "value": {
            "customer": {"type": "EXISTING", "customer_id": "C007"},
            "product": {"product_id": "BOX005"},
            "quantity": 3000,
            "commercial": {
                "pricing_mode": "AUTOMATIC",
                "max_unit_price": "4.35",
                "shipping_included": True,
            },
            "delivery": {"destination": "Fez", "deadline": "2027-03-19", "deadline_type": "BY"},
        },
    },
    "prospect": {
        "summary": "New prospect, missing appointment notice",
        "value": {
            "customer": {"type": "PROSPECT", "company_name": "Example buyer"},
            "product": {"product_id": "BOX005"},
            "quantity": 23000,
            "commercial": {
                "pricing_mode": "AUTOMATIC",
                "max_unit_price": "4.35",
                "shipping_included": False,
            },
            "delivery": {
                "destination": "Agadir",
                "deadline": "2027-03-19",
                "deadline_type": "BY",
                "receiving_site": {
                    "address": "Example warehouse",
                    "receiving_days": [1, 2, 3, 4, 5, 6],
                    "opens_at": "08:00",
                    "closes_at": "18:00",
                    "unloading_minutes": 60,
                    "max_pallets_per_drop": 32,
                    "appointment_required": True,
                    "vehicle_restrictions": [],
                },
            },
        },
    },
}


@router.get("/customers", tags=["Catalog"])
def customers(q: str = "", limit: Limit = 25, offset: Offset = 0) -> list[Customer]:
    with read_snapshot() as db:
        return FactoryRepository(db).search_customers(q, limit=limit, offset=offset)


@router.get("/customers/{customer_id}", tags=["Catalog"])
def customer_profile(customer_id: str) -> BuyerProfile:
    """Return registered receiving conditions, validated contract and delivered designs."""
    with read_snapshot() as db:
        return required(
            resolve_buyer(FactoryRepository(db), ExistingCustomer(customer_id=customer_id)),
            "customer",
        )


@router.get("/products", tags=["Catalog"])
def products(q: str = "", limit: Limit = 25, offset: Offset = 0) -> list[Product]:
    with read_snapshot() as db:
        return FactoryRepository(db).search_products(q, limit=limit, offset=offset)


@router.get("/products/{product_id}", tags=["Catalog"])
def product_details(product_id: str) -> Product:
    with read_snapshot() as db:
        return required(FactoryRepository(db).get_product(product_id), "product")


@router.get("/products/{product_id}/inventory", tags=["Catalog"])
def inventory_evidence(
    product_id: str, quantity: Annotated[int, Query(gt=0, le=2147483647)]
) -> InventoryPlan:
    """Supplement a live preview with the opening recipe and stock calculations."""
    with read_snapshot() as db:
        factory = FactoryRepository(db)
        required(factory.get_product(product_id), "product")
        try:
            return inventory_snapshot(factory, "PREVIEW", product_id, quantity)
        except InventoryDataError as exc:
            raise HTTPException(422, "Inventory evidence unavailable") from exc


@router.get("/customers/{customer_id}/prices/{product_id}", tags=["Catalog"])
def factory_price(customer_id: str, product_id: str) -> FactoryPrice:
    """Starting factory rate before transport, discounts and feasibility checks."""
    with read_snapshot() as db:
        factory = FactoryRepository(db)
        buyer = required(
            resolve_buyer(
                factory, ExistingCustomer(customer_id=customer_id), include_history=False
            ),
            "customer",
        )
        product = required(factory.get_product(product_id), "product")
        price = resolve_factory_price(factory, buyer, product)
        if price is None or price.currency != "MAD":
            raise HTTPException(422, "Factory pricing requires review")
        return price


@router.get("/prospects", tags=["Prospects"])
def prospects(q: str = "", limit: Limit = 25, offset: Offset = 0) -> list[Prospect]:
    with workspace_transaction() as repo:
        return repo.search_prospects(q, limit=limit, offset=offset)


@router.post("/prospects", status_code=201, tags=["Prospects"])
def create_prospect(body: ProspectCreate) -> Prospect:
    with workspace_transaction() as repo:
        return repo.create_prospect(**body.model_dump())


@router.get("/prospects/{prospect_id}", tags=["Prospects"])
def prospect_details(prospect_id: UUID) -> Prospect:
    with workspace_transaction() as repo:
        return required(repo.get_prospect(prospect_id), "prospect")


@router.patch("/prospects/{prospect_id}", tags=["Prospects"])
def edit_prospect(prospect_id: UUID, body: ProspectEdit) -> Prospect:
    with workspace_transaction() as repo:
        required(repo.get_prospect(prospect_id), "prospect")
        return repo.update_prospect(prospect_id, body.expected_revision, **body.changes())


def _buyer(repo, customer_id, prospect_id, *, optional=False):
    if optional and customer_id is None and prospect_id is None:
        return
    if (customer_id is None) == (prospect_id is None):
        raise HTTPException(422, "Select exactly one customer or prospect")
    if prospect_id:
        required(repo.get_prospect(prospect_id), "prospect")
    else:
        with read_snapshot() as db:
            required(FactoryRepository(db).get_customer(customer_id), "customer")


@router.get("/sites", tags=["Receiving sites"])
def saved_sites(
    customer_id: str | None = None, prospect_id: UUID | None = None
) -> list[ReceivingSite]:
    """List workspace locations for exactly one buyer. Registered sites are in customer profiles."""
    with workspace_transaction() as repo:
        _buyer(repo, customer_id, prospect_id)
        return repo.list_sites(customer_id=customer_id, prospect_id=prospect_id)


@router.post("/sites", status_code=201, tags=["Receiving sites"])
def create_site(body: SiteCreate) -> ReceivingSite:
    with workspace_transaction() as repo:
        _buyer(repo, body.customer_id, body.prospect_id)
        return repo.create_site(
            body.city,
            customer_id=body.customer_id,
            prospect_id=body.prospect_id,
            conditions=body.conditions.model_dump(mode="json", exclude_unset=True),
        )


@router.get("/sites/{site_id}", tags=["Receiving sites"])
def site_details(site_id: UUID) -> ReceivingSite:
    with workspace_transaction() as repo:
        return required(repo.get_site(site_id), "site")


@router.patch("/sites/{site_id}", tags=["Receiving sites"])
def edit_site(site_id: UUID, body: SiteEdit) -> ReceivingSite:
    """Replace supplied fields. A conditions object replaces the entire prior object."""
    with workspace_transaction() as repo:
        required(repo.get_site(site_id), "site")
        return repo.update_site(site_id, body.expected_revision, **body.changes())


def _check_draft(repo, draft: DraftCreate):
    _buyer(repo, draft.customer_id, draft.prospect_id, optional=True)
    if draft.site_id:
        site = required(repo.get_site(draft.site_id), "site")
        if (site.customer_id, site.prospect_id) != (draft.customer_id, draft.prospect_id):
            raise HTTPException(422, "Selected site belongs to a different buyer")
        delivery = draft.payload.delivery
        city = delivery.destination.strip()
        if delivery.receiving_site is not None or (
            city and city.casefold() != site.city.strip().casefold()
        ):
            raise HTTPException(422, "Delivery conflicts with the selected workspace site")


@router.post("/intake/drafts", tags=["Drafts"])
def save_intake(body: IntakeSave) -> Draft:
    """Save the whole form atomically. Keep any existing source order reference."""
    with workspace_transaction() as repo:
        if body.draft_id:
            current = required(repo.get_draft(body.draft_id), "draft")
            if current.revision != body.expected_revision:
                raise WorkspaceConflict("Draft changed. Reload before editing.")
        prospect_id = body.prospect_id
        if body.new_prospect:
            prospect_id = repo.create_prospect(**body.new_prospect.model_dump()).id
        draft = DraftCreate(
            customer_id=body.customer_id,
            prospect_id=prospect_id,
            site_id=body.site_id,
            payload=body.payload,
        )
        _check_draft(repo, draft)
        values = draft.model_dump(mode="json", exclude={"source_order_id"}, exclude_unset=True)
        if body.remember_site:
            delivery = values["payload"]["delivery"]
            site = repo.create_site(
                delivery["destination"].strip(),
                customer_id=body.customer_id,
                prospect_id=prospect_id,
                conditions=delivery.pop("receiving_site"),
            )
            values["site_id"] = site.id
        if body.draft_id:
            return repo.update_draft(body.draft_id, body.expected_revision, **values)
        return repo.create_draft(**values)


@router.get("/drafts", tags=["Drafts"])
def drafts(limit: Limit = 25, offset: Offset = 0) -> list[Draft]:
    with workspace_transaction() as repo:
        return repo.list_drafts(limit=limit, offset=offset)


@router.post("/drafts", status_code=201, tags=["Drafts"])
def create_draft(body: DraftCreate) -> Draft:
    """Save incomplete inputs. A source order ID is provenance only."""
    with workspace_transaction() as repo:
        _check_draft(repo, body)
        return repo.create_draft(
            body.payload.model_dump(mode="json", exclude_unset=True),
            customer_id=body.customer_id,
            prospect_id=body.prospect_id,
            site_id=body.site_id,
            source_order_id=body.source_order_id,
        )


@router.get("/drafts/{draft_id}", tags=["Drafts"])
def draft_details(draft_id: UUID) -> Draft:
    with workspace_transaction() as repo:
        return required(repo.get_draft(draft_id), "draft")


@router.patch("/drafts/{draft_id}", tags=["Drafts"])
def edit_draft(draft_id: UUID, body: DraftEdit) -> Draft:
    """Replace supplied fields. Send the complete payload when editing order terms."""
    with workspace_transaction() as repo:
        draft = required(repo.get_draft(draft_id), "draft")
        if draft.revision != body.expected_revision:
            raise WorkspaceConflict("Draft changed. Reload before editing.")
        changes = body.changes()
        current = draft.model_dump(include=set(DraftCreate.model_fields))
        _check_draft(repo, DraftCreate.model_validate({**current, **changes}))
        return repo.update_draft(draft_id, body.expected_revision, **changes)


@router.post("/requests/evaluate", tags=["Evaluation"])
def preview_request(
    body: Annotated[OrderRequest, Body(openapi_examples=REQUEST_EXAMPLES)],
    site_id: UUID | None = None,
) -> Decision:
    """Evaluate one request including its quotation. No workspace write."""
    return evaluate_request(body, site_id=site_id)


@router.post("/drafts/{draft_id}/preview", tags=["Evaluation"])
def preview_draft(
    draft_id: UUID, expected_revision: Annotated[int, Query(ge=1)] | None = None
) -> Decision:
    """Preview the selected draft and release workspace locks before planning."""
    with workspace_transaction() as repo:
        inputs = draft_inputs(repo, draft_id, expected_revision)
    return evaluate_draft(inputs)


@router.post("/drafts/{draft_id}/evaluate", tags=["Evaluation"])
def save_evaluation(draft_id: UUID, body: EvaluationSave) -> Evaluation:
    """Evaluate and append a version. Repeat the same request UUID to retry safely."""
    return save_draft_evaluation(draft_id, body)


@router.get("/evaluations", tags=["History"])
def evaluation_history(
    draft_id: UUID | None = None, limit: Limit = 25, offset: Offset = 0
) -> list[Evaluation]:
    with workspace_transaction() as repo:
        if draft_id:
            required(repo.get_draft(draft_id), "draft")
        return repo.list_evaluations(draft_id, limit=limit, offset=offset)


@router.get("/evaluations/{evaluation_id}", tags=["History"])
def evaluation_details(evaluation_id: UUID) -> Evaluation:
    with workspace_transaction() as repo:
        return required(repo.get_evaluation(evaluation_id), "evaluation")


@router.get("/drafts/{draft_id}/versions", tags=["History"])
def draft_versions(draft_id: UUID, limit: Limit = 25, offset: Offset = 0) -> list[OrderVersion]:
    with workspace_transaction() as repo:
        required(repo.get_draft(draft_id), "draft")
        return repo.list_versions(draft_id, limit=limit, offset=offset)


@router.get("/versions/{version_id}", tags=["History"])
def version_details(version_id: UUID) -> OrderVersion:
    with workspace_transaction() as repo:
        return required(repo.get_version(version_id), "version")


@router.get("/evaluations/{evaluation_id}/scenarios", tags=["History"])
def scenarios(evaluation_id: UUID) -> list[Scenario]:
    with workspace_transaction() as repo:
        required(repo.get_evaluation(evaluation_id), "evaluation")
        return repo.list_scenarios(evaluation_id)


@router.post("/evaluations/{evaluation_id}/scenarios", tags=["History"])
def create_scenario(evaluation_id: UUID, body: ScenarioSave) -> Evaluation:
    """Evaluate changed terms from a saved version without editing the current draft."""
    return save_scenario(evaluation_id, body)
