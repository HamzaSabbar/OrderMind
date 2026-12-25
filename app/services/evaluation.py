"""One factory snapshot per evaluation. These entry points never save a result."""

from uuid import UUID

from app.database import read_snapshot
from app.repositories import FactoryRepository
from app.schemas.decision import EvaluationResult
from app.schemas.request import OrderRequest, ProspectReference
from app.services.decision import decide_request, make_decision
from app.services.intake import IntakeError, request_from_draft, site_evidence, with_saved_site
from app.workspace.database import workspace_transaction
from app.workspace.records import Document, DraftSnapshot, ReceivingSite


def evaluate_order(order_id: str) -> EvaluationResult | None:
    """Evaluate the stored request and all revised offers, or return None if absent."""
    with read_snapshot() as connection:
        return make_decision(FactoryRepository(connection), order_id)


def evaluate_request(
    request: OrderRequest | Document,
    *,
    site_id: UUID | None = None,
    expected_site_revision: int | None = None,
) -> EvaluationResult:
    """Evaluate a structured request directly, without a pending-order lookup."""
    parsed = OrderRequest.model_validate(request)
    if expected_site_revision is not None and site_id is None:
        raise IntakeError("A site revision needs a selected site")
    buyer = parsed.customer
    prospect_id = buyer.prospect_id if isinstance(buyer, ProspectReference) else None
    site = None
    if prospect_id is not None or site_id is not None:
        with workspace_transaction() as repo:
            if prospect_id is not None:
                profile = repo.get_prospect(prospect_id)
                if profile is None or profile.company_name.strip() != buyer.company_name:
                    raise IntakeError("Prospect reference does not match a saved profile")
            if site_id is not None:
                site = repo.get_site(site_id)
                if site is None:
                    raise IntakeError("Selected receiving site does not exist")
                if expected_site_revision is not None and site.revision != expected_site_revision:
                    raise IntakeError("Receiving site changed. Confirm the new conditions.")
                parsed = with_saved_site(parsed, site)
    return _evaluate(parsed, site)


def _evaluate(parsed: OrderRequest, site: ReceivingSite | None) -> EvaluationResult:
    with read_snapshot() as connection:
        return decide_request(FactoryRepository(connection), parsed, site_key=site_evidence(site))


def evaluate_draft(draft: UUID | DraftSnapshot) -> EvaluationResult:
    """Release workspace locks before factory planning and simulator requests."""
    if isinstance(draft, UUID):
        with workspace_transaction() as repo:
            draft = repo.load_inputs(draft)
    # The detached snapshot has already established profile identity and revision.
    return _evaluate(request_from_draft(draft), draft.site)
