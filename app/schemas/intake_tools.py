"""Allowlisted arguments and minimal responses for the assisted intake session."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import StringConstraints, model_validator

from app.schemas.evaluation import Recommendation
from app.schemas.intake_review import Contract

Key = Annotated[str, StringConstraints(min_length=1, max_length=100, pattern=r"^\S+$")]


class Search(Contract):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=100)]


class Context(Contract):
    site_id: Key | None = None


class Price(Contract):
    product_id: Key


class Design(Contract):
    mode: Literal["SKU", "PREVIOUS_ORDER", "HISTORY", "CUSTOM"]
    product_id: Key | None = None
    history_id: Key | None = None

    @model_validator(mode="after")
    def exact_reference(self) -> Self:
        if (self.mode == "SKU") != (self.product_id is not None) or (self.mode == "HISTORY") != (
            self.history_id is not None
        ):
            raise ValueError("Supply only the identifier required by the selected mode")
        return self


class Preview(Contract):
    """No model-controlled order, site or confirmation flag."""


class Reply(Contract):
    call_id: Key


class Match(Contract):
    kind: Literal["EXISTING", "PROSPECT"]
    buyer_id: Key
    name: str


class Matches(Reply):
    matches: tuple[Match, ...]


class Delivered(Contract):
    record_id: Key
    product_id: Key
    ordered: date


class Site(Contract):
    record_id: Key
    site_id: Key
    city: str


class BuyerContext(Reply):
    buyer: Match
    history: tuple[Delivered, ...]
    sites: tuple[Site, ...]


class VerifiedDesign(Reply):
    record_id: Key
    product_id: Key
    name: str
    status: Literal["CATALOG", "DELIVERED"]


class ReviewNeeded(Reply):
    status: Literal["TECHNICAL_REVIEW_REQUIRED", "PRICE_REVIEW_REQUIRED"]


class FactoryBasis(Reply):
    record_id: Key
    product_id: Key
    source: Literal["NEGOTIATED", "SKU_STANDARD"]
    factory_unit_price: Decimal
    currency: Literal["MAD"] = "MAD"


class PreviewSummary(Reply):
    recommendation: Recommendation
    missing_fields: tuple[str, ...]
    constraints: tuple[str, ...]
    required_approvals: tuple[str, ...]
