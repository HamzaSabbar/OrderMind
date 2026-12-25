"""Explicit evaluation saves. Never hold a workspace transaction during planning."""

from uuid import UUID

from app.config import SNAPSHOT
from app.database import read_snapshot
from app.repositories import FactoryRepository
from app.schemas.api import EvaluationSave, ScenarioSave
from app.schemas.request import CommercialTerms
from app.services.commercial import resolve_context
from app.services.decision import decide_context
from app.services.intake import IntakeError, normalize_payload, request_from_draft, site_evidence
from app.services.inventory import InventoryDataError, inventory_snapshot
from app.workspace.database import workspace_transaction
from app.workspace.records import DraftSnapshot, Evaluation
from app.workspace.repository import WorkspaceConflict

ENGINE_VERSION = "0.1.1"


class NotFound(Exception):
    """A requested workspace or catalog record does not exist."""


def required(value, name: str):
    if value is None:
        raise NotFound(f"Unknown {name}")
    return value


def draft_inputs(repo, draft_id: UUID, expected_revision: int | None = None) -> DraftSnapshot:
    required(repo.get_draft(draft_id), "draft")
    inputs = repo.load_inputs(draft_id)
    if expected_revision is not None and inputs.draft.revision != expected_revision:
        raise WorkspaceConflict("Draft changed. Reload before evaluating.")
    return inputs


def _changes(before: DraftSnapshot, after: DraftSnapshot) -> dict:
    def values(inputs):
        draft = inputs.draft
        return {
            "customer_id": draft.customer_id,
            "prospect": inputs.prospect.model_dump(
                mode="json", exclude={"created_at", "updated_at", "revision"}
            )
            if inputs.prospect
            else None,
            "site": inputs.site.model_dump(
                mode="json", exclude={"created_at", "updated_at", "revision"}
            )
            if inputs.site
            else None,
            "payload": draft.payload,
        }

    old, new = values(before), values(after)
    if (
        old["customer_id"] != new["customer_id"]
        or before.draft.prospect_id != after.draft.prospect_id
    ):
        raise IntakeError("Scenarios must keep the original buyer")
    changes = {key: {"before": old[key], "after": new[key]} for key in new if old[key] != new[key]}
    if not changes:
        raise IntakeError("A scenario requires changed inputs")
    return changes


def save_draft_evaluation(draft_id: UUID, command: EvaluationSave) -> Evaluation:
    parent_id = command.parent_evaluation_id
    changes = None
    with workspace_transaction() as repo:
        prior = repo.by_request(command.request_id)
        if prior:
            version = repo.get_version(prior.version_id)
            link = repo.scenario_for(prior.id)
            if (
                "scenario_source" in version.resolved_inputs
                or version.draft_id != draft_id
                or version.draft_revision != command.expected_revision
                or (link.parent_evaluation_id if link else None) != parent_id
            ):
                raise WorkspaceConflict("Request ID already used for another evaluation")
            return prior
        inputs = draft_inputs(repo, draft_id, command.expected_revision)
        if parent_id:
            parent = required(repo.get_evaluation(parent_id), "parent evaluation")
            base = repo.get_version(parent.version_id)
            if base.draft_id != draft_id:
                raise IntakeError("A scenario must belong to the same draft as its parent")
            changes = _changes(base.input_snapshot, inputs)

    return _evaluate_and_save(inputs, command.request_id, parent_id, changes)


def save_scenario(parent_id: UUID, command: ScenarioSave) -> Evaluation:
    """Branch from immutable inputs, even when the editable draft has moved on."""
    with workspace_transaction() as repo:
        parent = required(repo.get_evaluation(parent_id), "parent evaluation")
        base = repo.get_version(parent.version_id).input_snapshot
        prior = repo.by_request(command.request_id)
        if prior:
            version = repo.get_version(prior.version_id)
            if version.resolved_inputs.get("scenario_source") != str(
                parent_id
            ) or version.resolved_inputs.get("scenario_command") != command.model_dump(mode="json"):
                raise WorkspaceConflict("Request ID already used for another scenario")
            return prior

    original = request_from_draft(base)
    terms = CommercialTerms(
        currency=original.commercial.currency,
        max_unit_price=command.max_unit_price,
        shipping_included=command.shipping_included,
        pricing_mode=command.pricing_mode,
        proposed_unit_price=command.proposed_unit_price,
    )
    if terms.pricing_mode == "MANUAL" and terms.proposed_unit_price is None:
        raise IntakeError("Enter a manual selling price")
    if (
        original.quantity == command.quantity
        and original.commercial == terms
        and original.delivery.deadline == command.deadline
        and original.delivery.deadline_type == command.deadline_type
    ):
        raise IntakeError("Change at least one term before saving a scenario")
    payload = normalize_payload(base.draft.payload)
    payload.update(quantity=command.quantity, commercial=terms.model_dump(mode="json"))
    payload["delivery"].update(
        deadline=command.deadline.isoformat(), deadline_type=command.deadline_type
    )
    inputs = base.model_copy(update={"draft": base.draft.model_copy(update={"payload": payload})})
    return _evaluate_and_save(
        inputs, command.request_id, parent_id, _changes(base, inputs), command
    )


def _evaluate_and_save(inputs, request_id, parent_id, changes, scenario=None):
    request = request_from_draft(inputs)
    with read_snapshot() as connection:
        factory = FactoryRepository(connection)
        context = resolve_context(factory, request, site_key=site_evidence(inputs.site))
        decision = decide_context(factory, context)
        resolved = {
            "request": request.model_dump(mode="json"),
            "context": context.model_dump(mode="json", exclude={"source"}),
        }
        if decision.product_id and decision.available_finished_stock is not None:
            try:
                inventory = inventory_snapshot(
                    factory, decision.order_id, decision.product_id, decision.quantity
                )
                resolved["inventory"] = inventory.model_dump(mode="json")
            except InventoryDataError:
                # Never replace an engine review with a failure to display supporting data.
                resolved["inventory"] = None
    if scenario:
        resolved.update(
            scenario_source=str(parent_id), scenario_command=scenario.model_dump(mode="json")
        )
    with workspace_transaction() as repo:
        return repo.save_evaluation(
            inputs,
            resolved_inputs=resolved,
            result=decision.model_dump(mode="json"),
            engine_version=ENGINE_VERSION,
            factory_snapshot=SNAPSHOT,
            request_id=request_id,
            parent_evaluation_id=parent_id,
            changes=changes,
            branch_from_version=bool(scenario),
        )
