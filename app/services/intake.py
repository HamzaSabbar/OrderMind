"""Adapt workspace drafts without fetching or editing a referenced factory order."""

from app.schemas.request import (
    CommercialTerms,
    ExistingCustomer,
    OrderRequest,
    ProspectReference,
    ReceivingConditions,
)
from app.workspace.records import DraftSnapshot, ReceivingSite


class IntakeError(ValueError):
    """A public message about inconsistent order inputs."""


def site_evidence(site: ReceivingSite | None) -> str | None:
    return f"WORKSPACE_SITE:{site.id}:v{site.revision}" if site else None


def with_saved_site(request: OrderRequest, site: ReceivingSite) -> OrderRequest:
    """A saved site supplies the whole address and never merges with inline conditions."""
    buyer = request.customer
    customer_id = buyer.customer_id if isinstance(buyer, ExistingCustomer) else None
    prospect_id = buyer.prospect_id if isinstance(buyer, ProspectReference) else None
    if (not customer_id and not prospect_id) or (customer_id, prospect_id) != (
        site.customer_id,
        site.prospect_id,
    ):
        raise IntakeError("Selected receiving site does not match its buyer")
    delivery = request.delivery
    city = delivery.destination.strip()
    if delivery.receiving_site is not None or (
        city and city.casefold() != site.city.strip().casefold()
    ):
        raise IntakeError("Delivery conflicts with the selected workspace site")
    selected = delivery.model_copy(
        update={
            "destination": site.city.strip(),
            "receiving_site": ReceivingConditions.model_validate(site.conditions),
        }
    )
    return request.model_copy(update={"delivery": selected})


def _section(data, key, fields):
    # Phase 2 examples stored partial drafts using flat factory field names.
    flat = {name: data.pop(name) for name in fields if name in data}
    if flat and key in data:
        raise IntakeError(f"Draft mixes flat and nested {key} fields")
    return data.pop(key, flat)


def normalize_payload(payload: dict) -> dict:
    """Accept the original flat format and the nested intake format."""
    data = dict(payload)
    if "customer" in data or "order_id" in data:
        raise IntakeError("Draft identity and buyer belong on the draft, outside its payload")

    product = _section(
        data, "product", ("product_id", "product_resolution", "history_id", "product_description")
    )
    if "product" not in payload:
        product = dict(product)
        if "product_resolution" in product:
            product["resolution"] = str(product.pop("product_resolution")).upper()
        if "product_description" in product:
            product["description"] = product.pop("product_description")
    terms = _section(data, "commercial", CommercialTerms.model_fields)
    delivery = _section(
        data, "delivery", ("destination", "delivery_deadline", "deadline_inclusive")
    )
    if not isinstance(delivery, dict):
        raise IntakeError("Draft delivery must be an object")
    delivery = dict(delivery)
    if "delivery" not in payload and "delivery_deadline" in delivery:
        delivery["deadline"] = delivery.pop("delivery_deadline")
    if "delivery" not in payload and "deadline_inclusive" in delivery:
        inclusive = delivery.pop("deadline_inclusive")
        if type(inclusive) is not bool:
            raise IntakeError("deadline_inclusive must be a boolean")
        delivery["deadline_type"] = "BY" if inclusive else "BEFORE"
    for key, section in (("product", product), ("commercial", terms), ("delivery", delivery)):
        if section or key in payload:
            data[key] = section
    return data


def request_from_draft(snapshot: DraftSnapshot) -> OrderRequest:
    """Keep workspace ownership authoritative. Never mutate a saved input document."""
    draft = snapshot.draft
    data = normalize_payload(draft.payload)
    customer = None
    if draft.customer_id:
        customer = ExistingCustomer(customer_id=draft.customer_id)
    elif draft.prospect_id:
        buyer = snapshot.prospect
        if buyer is None or buyer.id != draft.prospect_id:
            raise IntakeError("Draft prospect does not match the loaded profile")
        customer = ProspectReference(company_name=buyer.company_name, prospect_id=buyer.id)

    request = OrderRequest(
        order_id=f"DRAFT-{draft.id}",
        customer=customer,
        **data,
    )
    site = snapshot.site
    if draft.site_id != (site.id if site else None):
        raise IntakeError("Draft receiving site does not match the loaded site")
    return with_saved_site(request, site) if site else request
