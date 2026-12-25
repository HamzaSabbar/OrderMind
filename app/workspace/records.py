"""Workspace records. JSON documents preserve partial inputs and engine evidence."""

from typing import Any
from uuid import UUID

from pydantic import AwareDatetime

from app.schemas.records import Record

Document = dict[str, Any]


class Stored(Record):
    id: UUID
    created_at: AwareDatetime


class Editable(Stored):
    revision: int
    updated_at: AwareDatetime


class Prospect(Editable):
    company_name: str
    contact_name: str | None
    email: str | None
    phone: str | None


class ReceivingSite(Editable):
    customer_id: str | None
    prospect_id: UUID | None
    city: str
    conditions: Document


class Draft(Editable):
    customer_id: str | None
    prospect_id: UUID | None
    site_id: UUID | None
    source_order_id: str | None
    payload: Document


class DraftSnapshot(Record):
    draft: Draft
    prospect: Prospect | None
    site: ReceivingSite | None


class OrderVersion(Stored):
    draft_id: UUID
    draft_revision: int
    input_snapshot: DraftSnapshot
    resolved_inputs: Document


class Evaluation(Stored):
    version_id: UUID
    request_id: UUID
    engine_version: str
    factory_snapshot: AwareDatetime
    result: Document


class Scenario(Stored):
    parent_evaluation_id: UUID
    evaluation_id: UUID
    changes: Document
