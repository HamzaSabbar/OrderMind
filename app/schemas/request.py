"""Frozen business inputs shared by factory orders, direct requests and workspace drafts."""

from datetime import date, time
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictBool, StrictInt, StringConstraints, model_validator

from app.config import SNAPSHOT
from app.schemas.records import Order, Record

Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Price = Annotated[Decimal, Field(gt=0, decimal_places=2, allow_inf_nan=False)]


class ExistingCustomer(Record):
    type: Literal["EXISTING"] = "EXISTING"
    customer_id: Identifier


class ProspectReference(Record):
    type: Literal["PROSPECT"] = "PROSPECT"
    company_name: Identifier
    prospect_id: UUID | None = None


class ProductReference(Record):
    resolution: Literal["EXPLICIT", "PREVIOUS_ORDER", "HISTORY", "CUSTOM", "UNRESOLVED"] = (
        "EXPLICIT"
    )
    product_id: Identifier | None = None
    history_id: Identifier | None = None
    description: str | None = None

    @model_validator(mode="after")
    def check_reference(self):
        if self.history_id and self.resolution not in ("PREVIOUS_ORDER", "HISTORY"):
            raise ValueError("A history ID requires PREVIOUS_ORDER or HISTORY")
        if self.resolution == "HISTORY" and not self.history_id:
            raise ValueError("Select a delivered order by history ID")
        if self.resolution in ("UNRESOLVED", "CUSTOM") and self.product_id:
            raise ValueError("A design without a catalog match cannot specify a SKU")
        return self


class CommercialTerms(Record):
    currency: Identifier = "MAD"
    max_unit_price: Price | None = None
    shipping_included: StrictBool | None = None
    proposed_unit_price: Price | None = None
    pricing_mode: Literal["MANUAL", "AUTOMATIC"] = "MANUAL"

    @model_validator(mode="after")
    def check_price_source(self):
        if self.pricing_mode == "AUTOMATIC" and self.proposed_unit_price is not None:
            raise ValueError("Choose MANUAL to supply a selling price")
        return self


class ReceivingConditions(Record):
    address: str | None = None
    receiving_days: tuple[Annotated[StrictInt, Field(ge=1, le=7)], ...] | None = None
    opens_at: time | None = None
    closes_at: time | None = None
    unloading_minutes: StrictInt | None = Field(default=None, gt=0)
    max_pallets_per_drop: StrictInt | None = Field(default=None, gt=0)
    appointment_required: StrictBool | None = None
    notice_hours: StrictInt | None = Field(default=None, ge=0)
    vehicle_restrictions: tuple[Identifier, ...] | None = None


class DeliveryRequest(Record):
    destination: str = ""
    deadline: date = Field(gt=date.min)
    deadline_type: Literal["BY", "BEFORE"]
    receiving_site: ReceivingConditions | None = None


class OrderRequest(Record):
    # A correlation label only. Direct requests never load an order by this value.
    order_id: Identifier = "DIRECT"
    received_at: AwareDatetime = SNAPSHOT
    customer: (
        Annotated[ExistingCustomer | ProspectReference, Field(discriminator="type")] | None
    ) = None
    product: ProductReference = ProductReference()
    quantity: StrictInt
    commercial: CommercialTerms = CommercialTerms()
    delivery: DeliveryRequest

    @classmethod
    def from_order(cls, order: Order):
        """Preserve the original terms, including any history claims to verify."""
        return cls(
            order_id=order.order_id,
            received_at=order.received_at,
            customer=ExistingCustomer(customer_id=order.customer_id)
            if order.customer_id.strip()
            else None,
            product=ProductReference(
                resolution=order.product_resolution.upper(),
                product_id=order.product_id,
                history_id=order.history_id,
                description=order.product_description,
            ),
            quantity=order.quantity,
            commercial=CommercialTerms(
                currency=order.currency,
                max_unit_price=order.max_unit_price,
                proposed_unit_price=order.proposed_unit_price,
                shipping_included=order.shipping_included,
            ),
            delivery=DeliveryRequest(
                destination=order.destination,
                deadline=order.delivery_deadline,
                deadline_type="BY" if order.deadline_inclusive else "BEFORE",
            ),
        )
