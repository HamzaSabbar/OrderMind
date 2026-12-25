"""Check structured requests before performing commercial or operational work."""

from collections.abc import Sequence
from datetime import UTC, date, timedelta

from app.config import LAST_TRANSPORT_DEPARTURE, SNAPSHOT
from app.schemas.commercial import ValidationResult
from app.schemas.evaluation import Recommendation
from app.schemas.records import History, Order
from app.schemas.request import ExistingCustomer, OrderRequest


def delivered_design(
    history: Sequence[History], customer_id: str, through: date, history_id: str | None = None
) -> History | None:
    """Use the same ownership, date cutoff and tie-break in intake and evaluation."""
    return max(
        (
            h
            for h in history
            if h.customer_id == customer_id
            and h.order_date <= through
            and (history_id is None or h.history_id == history_id)
        ),
        key=lambda h: (h.order_date, h.history_id),
        default=None,
    )


def resolve_product_reference(
    order: Order | OrderRequest, history: Sequence[History]
) -> tuple[str | None, str | None]:
    if isinstance(order, Order):
        order = OrderRequest.from_order(order)
    if order.product.resolution == "EXPLICIT":
        return order.product.product_id, None
    if order.product.resolution not in ("PREVIOUS_ORDER", "HISTORY") or not isinstance(
        order.customer, ExistingCustomer
    ):
        return None, None
    latest = delivered_design(
        history,
        order.customer.customer_id,
        order.received_at.astimezone(UTC).date(),
        order.product.history_id if order.product.resolution == "HISTORY" else None,
    )
    return (latest.product_id, latest.history_id) if latest else (None, None)


def validate_order(
    order: Order | OrderRequest, history: Sequence[History] = ()
) -> ValidationResult:
    if isinstance(order, Order):
        order = OrderRequest.from_order(order)
    terms = order.commercial
    delivery = order.delivery
    last_day = delivery.deadline - timedelta(days=int(delivery.deadline_type == "BEFORE"))
    customer_id = (
        order.customer.customer_id if isinstance(order.customer, ExistingCustomer) else None
    )
    product, history_id = resolve_product_reference(order, history)
    questions = {}
    issues = []
    if order.customer is None:
        questions["customer_id"] = "Which customer account should we use?"
    if order.product.resolution == "CUSTOM":
        issues.append("TECHNICAL_REVIEW_REQUIRED")
    elif not product and order.product.history_id:
        issues.append("HISTORY_REFERENCE_CONFLICT")
    elif not product:
        questions["product_id"] = "Could you confirm the product reference or SKU?"
    elif history_id and (
        (order.product.product_id and order.product.product_id != product)
        or (order.product.history_id and order.product.history_id != history_id)
    ):
        issues.append("HISTORY_REFERENCE_CONFLICT")
    if order.quantity <= 0:
        questions["quantity"] = "How many boxes do you need?"
    if not delivery.destination.strip():
        questions["destination"] = "Where should we deliver the order?"
    if terms.max_unit_price is None:
        questions["max_unit_price"] = "What is your maximum price per box, excluding tax?"
    if terms.shipping_included is None:
        questions["shipping_included"] = (
            "Should the unit price include delivery or should we bill freight separately?"
        )
    if terms.currency != "MAD":
        issues.append("UNSUPPORTED_CURRENCY")
    if (
        last_day > LAST_TRANSPORT_DEPARTURE
        or last_day < SNAPSHOT.date()
        or order.received_at > SNAPSHOT
    ):
        issues.append("OUTSIDE_PLANNING_WINDOW")
    # A factory proposal often depends on the missing design or freight terms.
    if (
        terms.pricing_mode == "MANUAL"
        and terms.proposed_unit_price is None
        and not questions
        and "TECHNICAL_REVIEW_REQUIRED" not in issues
    ):
        issues.append("INVALID_FACTORY_PROPOSAL")
    recommendation = None
    if questions:
        recommendation = Recommendation.NEEDS_CLARIFICATION
    elif issues:
        recommendation = Recommendation.REVIEW
    return ValidationResult(
        order_id=order.order_id,
        customer_id=customer_id,
        product_id=product,
        history_id=history_id,
        quantity=order.quantity,
        destination=delivery.destination.strip(),
        last_delivery_date=last_day,
        proposed_unit_price=terms.proposed_unit_price,
        max_unit_price=terms.max_unit_price,
        currency=terms.currency,
        shipping_included=terms.shipping_included,
        missing_fields=tuple(questions),
        questions=tuple(questions.values()),
        constraints=tuple(issues),
        recommendation=recommendation,
    )
