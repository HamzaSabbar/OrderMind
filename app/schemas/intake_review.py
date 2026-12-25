"""In-memory evidence for assisted intake. Only Claim is a model input to review."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)

Text = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]
Name = Literal[
    "order_id",
    "customer_id",
    "company_name",
    "product_id",
    "product_description",
    "design_reference",
    "quantity",
    "quantity_unit",
    "currency",
    "budget_amount",
    "factory_unit_price",
    "max_unit_price",
    "proposed_unit_price",
    "price_basis",
    "tax_basis",
    "shipping_included",
    "destination",
    "deadline",
    "deadline_type",
]
Value = str | int | bool | Decimal | date


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Source(Contract):
    source_id: Text
    text: Text
    kind: Literal["MESSAGE", "DATE_CONTEXT"] = "MESSAGE"


class Span(Contract):
    source_id: Text
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    quote: Text

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.end - self.start != len(self.quote):
            raise ValueError("Offsets must cover the exact quote")
        return self


class LookupReference(Contract):
    call_id: Text
    record_id: Text


class Claim(Contract):
    """Untrusted suggestion. Never accept a manager action or validation status here."""

    field: Name
    evidence: Span | LookupReference
    value: str | int | bool | None = None


class Fact(Contract):
    field: Name
    value: Value

    @field_validator("value", mode="before")
    @classmethod
    def read_wire_value(cls, value, info: ValidationInfo):
        if info.mode == "json" and isinstance(value, str):
            field = info.data.get("field")
            if field == "deadline":
                return date.fromisoformat(value)
            if field in (
                "budget_amount",
                "max_unit_price",
                "proposed_unit_price",
                "factory_unit_price",
            ):
                from decimal import InvalidOperation

                try:
                    return Decimal(value)
                except InvalidOperation as exc:
                    raise ValueError("Invalid decimal") from exc
        return value

    @model_validator(mode="after")
    def typed(self) -> Self:
        allowed = {
            "deadline_type": {"BY", "BEFORE"},
            "design_reference": {"PREVIOUS_ORDER"},
            "tax_basis": {"INCLUDED", "EXCLUDED"},
            "price_basis": {"PER_BOX", "TOTAL", "PER_PALLET"},
            "quantity_unit": {"BOX", "PALLET", "PIECE"},
        }
        v = self.value
        if self.field == "quantity":
            valid = type(v) is int and v > 0
        elif self.field == "deadline":
            valid = type(v) is date
        elif self.field == "shipping_included":
            valid = type(v) is bool
        elif self.field in (
            "budget_amount",
            "max_unit_price",
            "proposed_unit_price",
            "factory_unit_price",
        ):
            valid = (
                isinstance(v, Decimal) and v.is_finite() and v > 0 and v.as_tuple().exponent >= -2
            )
        elif self.field == "currency":
            valid = (
                isinstance(v, str) and len(v) == 3 and v.isascii() and v.isalpha() and v.isupper()
            )
        else:
            valid = (
                isinstance(v, str)
                and bool(v.strip())
                and (self.field not in allowed or v in allowed[self.field])
            )
        if not valid:
            raise ValueError(f"Invalid normalized {self.field}")
        return self


class LookupResult(Contract):
    """Supplied by the application for this run only."""

    reference: LookupReference
    buyer_id: Text | None = None
    facts: tuple[Fact, ...]


class ManagerCorrection(Fact):
    action_id: Text


class CandidateField(Fact):
    origin: Literal["EXPLICIT", "LOOKUP", "MANAGER_CORRECTED"]
    evidence: Span | LookupReference | ManagerCorrection
    context: Span | None = None
    status: Literal["SUPPORTED", "CORRECTED"]

    @model_validator(mode="after")
    def provenance(self) -> Self:
        kind = {"EXPLICIT": Span, "LOOKUP": LookupReference, "MANAGER_CORRECTED": ManagerCorrection}
        if type(self.evidence) is not kind[self.origin]:
            raise ValueError("Mismatched evidence")
        if (self.status == "CORRECTED") != isinstance(self.evidence, ManagerCorrection):
            raise ValueError("Only a manager correction has corrected status")
        if isinstance(self.evidence, ManagerCorrection) and (
            self.field != self.evidence.field or self.value != self.evidence.value
        ):
            raise ValueError("Correction must match the action")
        if self.context and (self.origin != "EXPLICIT" or self.field != "deadline"):
            raise ValueError("Only explicit dates use year context")
        return self


class Conflict(Contract):
    field: Name
    alternatives: tuple[CandidateField, ...] = Field(min_length=2)

    @model_validator(mode="after")
    def competing(self) -> Self:
        if (
            any(item.field != self.field for item in self.alternatives)
            or len({item.value for item in self.alternatives}) < 2
        ):
            raise ValueError("Conflict requires distinct values for the same field")
        return self


class Clarification(Contract):
    field: Name
    status: Literal["MISSING", "AMBIGUOUS", "CONFLICTING", "UNSUPPORTED"]
    reason: Text
    question: Text
    evidence: tuple[Span, ...] = ()


class RunResult(Contract):
    run_id: UUID
    candidates: tuple[CandidateField, ...]
    conflicts: tuple[Conflict, ...]
    clarifications: tuple[Clarification, ...]
    requires_manager_review: Literal[True] = True

    @model_validator(mode="after")
    def consistent(self) -> Self:
        selected = [c.field for c in self.candidates]
        pending = [q.field for q in self.clarifications]
        conflicts = [c.field for c in self.conflicts]
        if any(len(items) != len(set(items)) for items in (selected, pending, conflicts)) or set(
            selected
        ) & set(pending):
            raise ValueError("Each field has one review state")
        if set(conflicts) != {q.field for q in self.clarifications if q.status == "CONFLICTING"}:
            raise ValueError("Every conflict requires a clarification")
        return self
