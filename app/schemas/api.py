"""Write contracts. Server-managed identities, approvals and results are never inputs."""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictBool, StrictInt, model_validator

from app.schemas.records import Record
from app.schemas.request import (
    CommercialTerms,
    Identifier,
    Price,
    ProductReference,
    ReceivingConditions,
)
from app.services.intake import normalize_payload

Revision = Annotated[StrictInt, Field(ge=1)]


class ProspectCreate(Record):
    company_name: Identifier
    contact_name: Identifier | None = None
    email: Identifier | None = None
    phone: Identifier | None = None


class Edit(Record):
    expected_revision: Revision

    @model_validator(mode="after")
    def check_edit(self):
        fields = self.model_fields_set - {"expected_revision"}
        if not fields:
            raise ValueError("Supply at least one field to edit")
        for field in fields & {"company_name", "city", "conditions", "payload"}:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self

    def changes(self):
        return self.model_dump(exclude={"expected_revision"}, exclude_unset=True)


class ProspectEdit(Edit):
    company_name: Identifier | None = None
    contact_name: Identifier | None = None
    email: Identifier | None = None
    phone: Identifier | None = None


class SiteCreate(Record):
    customer_id: Identifier | None = None
    prospect_id: UUID | None = None
    city: Identifier
    conditions: ReceivingConditions = ReceivingConditions()


class SiteEdit(Edit):
    city: Identifier | None = None
    conditions: ReceivingConditions | None = None


class DraftDelivery(Record):
    destination: str = ""
    deadline: date | None = Field(default=None, gt=date.min)
    deadline_type: Literal["BY", "BEFORE"] | None = None
    receiving_site: ReceivingConditions | None = None


class DraftPayload(Record):
    received_at: AwareDatetime | None = None
    product: ProductReference = ProductReference()
    quantity: StrictInt | None = None
    commercial: CommercialTerms = CommercialTerms()
    delivery: DraftDelivery = DraftDelivery()

    @model_validator(mode="before")
    @classmethod
    def accept_flat_fields(cls, value):
        return normalize_payload(value) if isinstance(value, dict) else value


class DraftCreate(Record):
    customer_id: Identifier | None = None
    prospect_id: UUID | None = None
    site_id: UUID | None = None
    source_order_id: Identifier | None = None
    payload: DraftPayload = DraftPayload()


class DraftEdit(Edit):
    customer_id: Identifier | None = None
    prospect_id: UUID | None = None
    site_id: UUID | None = None
    payload: DraftPayload | None = None


class EvaluationSave(Record):
    expected_revision: Revision
    request_id: UUID
    parent_evaluation_id: UUID | None = None


class ScenarioSave(Record):
    request_id: UUID
    quantity: StrictInt = Field(gt=0, le=2147483647)
    deadline: date = Field(gt=date.min)
    deadline_type: Literal["BY", "BEFORE"]
    max_unit_price: Price | None
    shipping_included: StrictBool | None
    pricing_mode: Literal["AUTOMATIC", "MANUAL"]
    proposed_unit_price: Price | None = None


class IntakeSave(Record):
    """One explicit form save, including optional new workspace records."""

    draft_id: UUID | None = None
    expected_revision: Revision | None = None
    customer_id: Identifier | None = None
    prospect_id: UUID | None = None
    new_prospect: ProspectCreate | None = None
    site_id: UUID | None = None
    remember_site: StrictBool = False
    payload: DraftPayload

    @model_validator(mode="after")
    def check_selection(self):
        if (self.draft_id is None) != (self.expected_revision is None):
            raise ValueError("An edited draft requires its ID and revision")
        if sum(x is not None for x in (self.customer_id, self.prospect_id, self.new_prospect)) > 1:
            raise ValueError("Select only one buyer")
        delivery = self.payload.delivery
        if self.remember_site and (
            self.site_id
            or not delivery.destination.strip()
            or delivery.receiving_site is None
            or not (self.customer_id or self.prospect_id or self.new_prospect)
        ):
            raise ValueError("A reusable site requires a buyer, city and new site details")
        return self
