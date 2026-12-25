"""Buyer profiles and factory price sources for structured order intake."""

from decimal import Decimal
from typing import Literal

from app.repositories import FactoryRepository
from app.schemas.records import Contract, Customer, History, Pricing, Product, ReceivingSite, Record
from app.schemas.request import ExistingCustomer, ProspectReference

FIRST_ORDER_APPROVAL = "Commercial approval for first order"


class BuyerProfile(Record):
    buyer: Customer | ProspectReference
    contract: Contract | None = None
    registered_site: ReceivingSite | None = None
    history: tuple[History, ...] = ()

    @property
    def customer_id(self) -> str | None:
        return self.buyer.customer_id if isinstance(self.buyer, Customer) else None


def resolve_buyer(
    factory: FactoryRepository,
    reference: ExistingCustomer | ProspectReference,
    *,
    include_history: bool = True,
) -> BuyerProfile | None:
    """A prospect never inherits terms, history or a site by matching a name."""
    if isinstance(reference, ProspectReference):
        return BuyerProfile(buyer=reference)
    key = reference.customer_id
    customer = factory.get_customer(key)
    if customer is None:
        return None
    return BuyerProfile(
        buyer=customer,
        contract=factory.get_contract_constraints(key),
        registered_site=factory.get_receiving_site(key),
        history=tuple(factory.get_order_history(key)) if include_history else (),
    )


class FactoryPrice(Record):
    source: Literal["NEGOTIATED", "SKU_STANDARD"]
    product_id: str
    standard_price: Decimal
    negotiated_price: Decimal | None = None
    currency: str

    @property
    def starting_price(self) -> Decimal:
        return self.negotiated_price if self.negotiated_price is not None else self.standard_price


def resolve_factory_price(
    factory: FactoryRepository, profile: BuyerProfile, product: Product, *, stored: bool = False
) -> FactoryPrice | None:
    """Only an absent agreement allows a new request to use the catalog rate."""
    rate: Pricing | None = (
        factory.get_customer_pricing(profile.customer_id, product.product_id)
        if profile.customer_id is not None
        else None
    )
    if rate is None:
        if (
            stored
            or not product.standard_unit_price.is_finite()
            or product.standard_unit_price <= 0
        ):
            return None
        return FactoryPrice(
            source="SKU_STANDARD",
            product_id=product.product_id,
            standard_price=product.standard_unit_price,
            currency="MAD",
        )
    if (
        rate.customer_id != profile.customer_id
        or rate.product_id != product.product_id
        or not rate.standard_price.is_finite()
        or not rate.negotiated_price.is_finite()
        or rate.standard_price <= 0
        or rate.negotiated_price <= 0
    ):
        return None
    return FactoryPrice(
        source="NEGOTIATED",
        product_id=rate.product_id,
        standard_price=rate.standard_price,
        negotiated_price=rate.negotiated_price,
        currency=rate.currency,
    )
