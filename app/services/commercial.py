"""Assess the requested terms only. Operational feasibility and margin come later."""

from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal

from app.repositories import FactoryRepository
from app.schemas.commercial import CommercialResult, DeliveryTerms, ValidationResult
from app.schemas.evaluation import Recommendation
from app.schemas.records import (
    BusinessRule,
    Contract,
    Customer,
    Pricing,
    Product,
    ReceivingSite,
    Record,
    SuppliedSite,
)
from app.schemas.request import OrderRequest, ProspectReference
from app.services.buyers import (
    FIRST_ORDER_APPROVAL,
    FactoryPrice,
    resolve_buyer,
    resolve_factory_price,
)
from app.services.sites import SiteResolution, resolve_site
from app.services.validation import validate_order


def delivery_terms(
    request: ValidationResult, contract: Contract | None, max_delay: int
) -> DeliveryTerms:
    if contract:
        max_delay = min(max_delay, contract.max_delay_days)
        threshold = contract.split_above_units
        split = (
            contract.split_delivery_allowed
            and threshold is not None
            and request.quantity > threshold
        )
        approval = contract.approval_requirements
    else:
        threshold, split = 0, True
        approval = "Written buyer consent"
    return DeliveryTerms(
        split_permitted=split,
        split_above_units=threshold,
        max_delay_days=max_delay,
        latest_revised_date=request.last_delivery_date + timedelta(days=max_delay),
        daily_penalty_mad=contract.daily_penalty if contract else Decimal(0),
        change_approval=approval if split or max_delay else None,
        source_document=contract.source_document if contract else "POL-COM",
        source_clause=contract.source_clause if contract else "4.0",
    )


def discount_floor(standard_price: Decimal, discount_rule: BusinessRule) -> Decimal:
    return (standard_price * (1 - discount_rule.value)).quantize(
        Decimal("0.01"), rounding=ROUND_CEILING
    )


def evaluate_commercial_feasibility(
    request: ValidationResult,
    customer: Customer | ProspectReference,
    pricing: Pricing | FactoryPrice,
    contract: Contract | None,
    discount_rule: BusinessRule,
    delay_rule: BusinessRule,
    *,
    freight_allowance: Decimal,
) -> CommercialResult:
    """Compare like-for-like prices. Keep the original allowance for revised offers."""
    proposed, ceiling = request.proposed_unit_price, request.max_unit_price
    if request.recommendation or proposed is None or ceiling is None:
        raise ValueError("Commercial checks require a validated request")
    if freight_allowance < 0 or (not request.shipping_included and freight_allowance):
        raise ValueError("Invalid freight allowance for the requested pricing basis")
    factory_price = proposed - freight_allowance
    floor = discount_floor(pricing.standard_price, discount_rule)
    terms = delivery_terms(request, contract, int(delay_rule.value))
    constraints = []
    approvals = []
    if proposed > ceiling:
        constraints.append("PROPOSED_PRICE_EXCEEDS_BUDGET")
    if factory_price < floor:
        constraints.append("DISCOUNT_EXCEEDS_AUTHORITY")
        approvals.append("Commercial director approval")
    prospect = isinstance(customer, ProspectReference)
    if prospect:
        approvals.append(FIRST_ORDER_APPROVAL)
        buyer_id = f"PROSPECT:{customer.prospect_id}" if customer.prospect_id else "PROSPECT"
        priority = None
    else:
        buyer_id = customer.customer_id
        priority = contract.contractual_priority if contract else customer.priority_level
    evidence = [
        request.order_id,
        buyer_id,
        pricing.product_id,
        "POL-COM:2.0",
        f"{terms.source_document}:{terms.source_clause}",
        discount_rule.rule_id,
        delay_rule.rule_id,
    ]
    if request.history_id:
        evidence.append(request.history_id)
    if pricing.negotiated_price is None:
        evidence.append(f"SKU_STANDARD:{pricing.product_id}")
    feasible = not constraints
    if prospect:
        constraints.append("PROSPECT_REVIEW_REQUIRED")
    return CommercialResult(
        **request.model_dump(exclude={"constraints", "recommendation", "is_complete"}),
        commercial_feasibility=feasible,
        within_budget=proposed <= ceiling,
        effective_priority=priority,
        negotiated_price=pricing.negotiated_price,
        standard_price=pricing.standard_price,
        factory_unit_price=factory_price,
        freight_allowance_per_unit=freight_allowance,
        minimum_authorized_factory_price=floor,
        delivery_terms=terms,
        constraints=tuple(constraints),
        required_approvals=tuple(approvals),
        recommendation=Recommendation.REVIEW if approvals else None,
        evidence_ids=tuple(evidence),
    )


class EvaluationContext(Record):
    """Original, resolved facts for all offers in a single read-only snapshot."""

    source: OrderRequest
    request: ValidationResult
    customer: Customer | ProspectReference
    product: Product
    pricing: FactoryPrice
    contract: Contract | None
    receiving: SiteResolution
    discount: BusinessRule
    delay: BusinessRule
    # None defers an inclusive sale until a particular delivery has been verified.
    freight_allowance: Decimal | None

    @property
    def site(self) -> ReceivingSite | SuppliedSite | None:
        return self.receiving.site


def assess_order(
    factory: FactoryRepository,
    order_id: str,
    *,
    revised_price: Decimal | None = None,
    revised_deadline: date | None = None,
) -> CommercialResult | None:
    order = factory.get_order(order_id)
    if order is None:
        return None
    context = resolve_context(factory, OrderRequest.from_order(order), stored=True)
    if isinstance(context, CommercialResult):
        return context
    return assess_context(context, revised_price=revised_price, revised_deadline=revised_deadline)


def resolve_context(
    factory: FactoryRepository,
    order: OrderRequest,
    *,
    stored: bool = False,
    site_key: str | None = None,
) -> EvaluationContext | CommercialResult:
    """Resolve history, policies and receiving data once, before any alternatives."""
    profile = (
        resolve_buyer(
            factory,
            order.customer,
            include_history=order.product.resolution in ("PREVIOUS_ORDER", "HISTORY"),
        )
        if order.customer
        else None
    )
    request = validate_order(order, profile.history if profile else ())
    fields = request.model_dump(exclude={"is_complete"})
    if isinstance(order.customer, ProspectReference):
        fields["required_approvals"] = (FIRST_ORDER_APPROVAL,)
    if order.customer and profile is None:
        return CommercialResult(
            **{
                **fields,
                "recommendation": Recommendation.REVIEW,
                "constraints": ("UNKNOWN_CUSTOMER",),
            }
        )
    product = factory.get_product(request.product_id) if request.product_id else None
    if request.product_id and product is None:
        return CommercialResult(
            **{
                **fields,
                "recommendation": Recommendation.REVIEW,
                "constraints": ("UNKNOWN_PRODUCT", "TECHNICAL_REVIEW_REQUIRED"),
            }
        )
    if not profile or not product:
        return CommercialResult(**fields)
    receiving = resolve_site(order.delivery, profile.registered_site, site_key=site_key)
    # A new location can be checked for manufacturing without a final selling price.
    # Never bypass invalid quantities, history conflicts or the factory calendar.
    partial = (
        not stored
        and not isinstance(receiving.site, ReceivingSite)
        and set(request.missing_fields) <= {"destination", "max_unit_price", "shipping_included"}
        and set(request.constraints) <= {"INVALID_FACTORY_PROPOSAL"}
    )
    if request.recommendation and not partial:
        return CommercialResult(**fields)

    pricing = resolve_factory_price(factory, profile, product, stored=stored)
    contract = profile.contract
    rules = {r.rule_id: r for r in factory.get_business_rules()}
    discount = rules.get("maximum_discount")
    delay = rules.get("maximum_postponement")
    issues = []
    if pricing is None:
        issues.append("MISSING_OR_INVALID_PRICING")
    elif pricing.currency != request.currency:
        issues.append("PRICING_CURRENCY_MISMATCH")
    if contract and contract.currency != request.currency:
        issues.append("CONTRACT_CURRENCY_MISMATCH")
    if stored and not isinstance(receiving.site, ReceivingSite):
        issues.append("RECEIVING_SITE_MISMATCH")
    if not discount or discount.unit != "ratio" or not 0 <= discount.value <= 1:
        issues.append("INVALID_DISCOUNT_RULE")
    if not delay or delay.unit != "calendar_days" or delay.value < 0 or delay.value % 1:
        issues.append("INVALID_POSTPONEMENT_RULE")
    if issues:
        return CommercialResult(
            **{**fields, "recommendation": Recommendation.REVIEW, "constraints": tuple(issues)}
        )

    # Separately billed freight does not affect the factory sale.
    if order.commercial.pricing_mode == "AUTOMATIC" and request.shipping_included is False:
        request = request.model_copy(update={"proposed_unit_price": pricing.starting_price})
    # Preserve the recorded allowance only for historical pending orders.
    allowance = None if request.shipping_included else Decimal(0)
    if stored and request.shipping_included and request.proposed_unit_price is not None:
        allowance = max(Decimal(0), request.proposed_unit_price - pricing.starting_price)
    return EvaluationContext(
        source=order,
        request=request,
        customer=profile.buyer,
        product=product,
        pricing=pricing,
        contract=contract,
        receiving=receiving,
        discount=discount,
        delay=delay,
        freight_allowance=allowance,
    )


def assess_context(
    context: EvaluationContext,
    *,
    revised_price: Decimal | None = None,
    revised_deadline: date | None = None,
) -> CommercialResult:
    request = context.request
    delay = context.delay
    if request.recommendation and (revised_price is not None or revised_deadline is not None):
        raise ValueError("Complete the request before proposing revised terms")
    if revised_deadline is not None:
        terms = delivery_terms(request, context.contract, int(delay.value))
        if not request.last_delivery_date <= revised_deadline <= terms.latest_revised_date:
            raise ValueError("Proposed date is outside the original delivery window")
        request = request.model_copy(update={"last_delivery_date": revised_deadline})
        # A recheck must finish within this proposal, with no second extension.
        delay = delay.model_copy(update={"value": Decimal(0)})
    if request.recommendation or context.freight_allowance is None:
        if revised_price is not None:
            raise ValueError("Verify delivery before repricing a freight-inclusive sale")
        prospect = isinstance(context.customer, ProspectReference)
        buyer = context.customer
        if prospect:
            buyer_id = f"PROSPECT:{buyer.prospect_id}" if buyer.prospect_id else "PROSPECT"
        else:
            buyer_id = buyer.customer_id
        return CommercialResult(
            **request.model_dump(exclude={"is_complete"}),
            delivery_terms=delivery_terms(request, context.contract, int(delay.value)),
            required_approvals=(FIRST_ORDER_APPROVAL,) if prospect else (),
            evidence_ids=tuple(
                filter(None, (request.order_id, buyer_id, request.product_id, request.history_id))
            ),
        )
    if revised_price is not None:
        if not 0 < revised_price <= request.max_unit_price:
            raise ValueError("Proposed price is outside the customer's budget")
        request = request.model_copy(update={"proposed_unit_price": revised_price})
    return evaluate_commercial_feasibility(
        request,
        context.customer,
        context.pricing,
        context.contract,
        context.discount,
        delay,
        freight_allowance=context.freight_allowance,
    )
