"""Plan inventory draws without modifying stock or contacting partners."""

from collections.abc import Sequence
from datetime import date
from decimal import ROUND_CEILING, Decimal

from app.repositories import FactoryRepository
from app.schemas.commercial import CommercialResult
from app.schemas.evaluation import MaterialRequirement, Recommendation
from app.schemas.inventory import BinDraw, InventoryPlan, MaterialAvailability, ReceiptDraw
from app.schemas.records import Ingredient, InventoryBin, Receipt
from app.services.commercial import assess_order


class InventoryDataError(ValueError):
    """Inconsistent factory data requires review before scheduling."""


def calculate_finished_stock_usage(requested: int, available: int) -> int:
    if requested <= 0 or available < 0:
        raise InventoryDataError("INVALID_FINISHED_QUANTITY")
    return min(requested, available)


def calculate_manufacturing_quantity(requested: int, available: int) -> int:
    return requested - calculate_finished_stock_usage(requested, available)


def calculate_production_starts(shortfall: int, loss_rate: Decimal) -> int:
    if shortfall < 0 or not 0 <= loss_rate < 1:
        raise InventoryDataError("INVALID_YIELD_INPUT")
    return int((Decimal(shortfall) / (1 - loss_rate)).to_integral_value(rounding=ROUND_CEILING))


def calculate_material_requirements(
    starts: int, recipe: Sequence[Ingredient]
) -> tuple[MaterialRequirement, ...]:
    if starts < 0:
        raise InventoryDataError("INVALID_STARTS")
    if not starts:
        return ()
    if (
        not recipe
        or len({line.material_id for line in recipe}) != len(recipe)
        or any(line.quantity_per_unit <= 0 for line in recipe)
    ):
        raise InventoryDataError("INVALID_BILL_OF_MATERIALS")
    return tuple(
        MaterialRequirement(
            material_id=line.material_id, unit=line.unit, quantity=starts * line.quantity_per_unit
        )
        for line in recipe
    )


def _available(bins: Sequence[InventoryBin], item: str, kind: str, unit: str) -> Decimal:
    if (
        not bins
        or len({b.item_id for b in bins}) != len(bins)
        or any(
            b.item_code != item
            or b.unit != unit
            or b.item_type != kind
            or b.available_quantity < 0
            or b.unit_cost < 0
            for b in bins
        )
    ):
        raise InventoryDataError(f"INVALID_INVENTORY:{item}")
    return sum((b.available_quantity for b in bins), Decimal(0))


def _draw_bins(quantity: Decimal, bins: Sequence[InventoryBin]) -> tuple[BinDraw, ...]:
    draws = []
    for b in sorted(bins, key=lambda row: row.item_id):
        used = min(quantity, b.available_quantity)
        if used:
            draws.append(BinDraw(item_id=b.item_id, quantity=used, unit_cost=b.unit_cost))
            quantity -= used
        if not quantity:
            break
    return tuple(draws)


def evaluate_material_availability(
    requirement: MaterialRequirement,
    bins: Sequence[InventoryBin],
    receipts: Sequence[Receipt],
    snapshot_date: date,
) -> MaterialAvailability:
    item = requirement.material_id
    available = _available(bins, item, "raw", requirement.unit)
    if len({r.purchase_order_id for r in receipts}) != len(receipts) or any(
        r.material_id != item
        or r.unit != requirement.unit
        or r.unallocated < 0
        or r.unit_price < 0
        or r.expected_arrival_date < snapshot_date
        for r in receipts
    ):
        raise InventoryDataError(f"INVALID_RECEIPTS:{item}")
    remaining = max(Decimal(0), requirement.quantity - available)
    ready = snapshot_date if not remaining else None
    incoming = []
    for receipt in sorted(receipts, key=lambda r: (r.expected_arrival_date, r.purchase_order_id)):
        used = min(remaining, receipt.unallocated)
        incoming.append(ReceiptDraw(**receipt.model_dump(), quantity_used=used))
        remaining -= used
        if used and not remaining:
            ready = receipt.expected_arrival_date
    return MaterialAvailability(
        **requirement.model_dump(),
        available_stock=available,
        bins=_draw_bins(requirement.quantity, bins),
        receipts=tuple(incoming),
        ready_date=ready,
    )


def plan_inventory(factory: FactoryRepository, order: CommercialResult) -> InventoryPlan:
    """Use only net quantities. A proposal above budget may still need a costed alternative."""
    product = order.product_id
    if not product or order.recommendation:
        raise InventoryDataError("UNVALIDATED_REQUEST")
    return inventory_snapshot(factory, order.order_id, product, order.quantity)


def inventory_snapshot(
    factory: FactoryRepository, order_id: str, product: str, quantity: int
) -> InventoryPlan:
    """Read the opening inventory and recipe without contacting suppliers."""
    bins = factory.get_inventory_bins(product)
    available = _available(bins, product, "finished", "box")
    if any(b.available_quantity % 1 for b in bins):
        raise InventoryDataError("FRACTIONAL_BOX_COUNT")
    shortfall = calculate_manufacturing_quantity(quantity, int(available))
    used = quantity - shortfall
    starts = 0
    rate = None
    materials = ()
    day = factory.as_of.date()
    if shortfall:
        rule = next(
            (r for r in factory.get_business_rules() if r.rule_id == "production_loss_rate"), None
        )
        if rule is None or rule.unit != "ratio":
            raise InventoryDataError("INVALID_PRODUCTION_LOSS_RULE")
        rate = rule.value
        starts = calculate_production_starts(shortfall, rate)
        recipe = factory.get_bill_of_materials(product)
        # One board, adhesive, ink and strapping entry in each supplied recipe.
        if len(recipe) != 4 or any(line.product_id != product for line in recipe):
            raise InventoryDataError(f"INCOMPLETE_RECIPE:{product}")
        materials = tuple(
            evaluate_material_availability(
                req,
                factory.get_inventory_bins(req.material_id),
                factory.get_firm_receipts(req.material_id),
                day,
            )
            for req in calculate_material_requirements(starts, recipe)
        )
    return InventoryPlan(
        order_id=order_id,
        product_id=product,
        quantity=quantity,
        snapshot_date=day,
        available_finished_stock=int(available),
        finished_stock_used=used,
        finished_bins=_draw_bins(Decimal(used), bins),
        quantity_to_manufacture=shortfall,
        production_loss_rate=rate,
        production_starts=starts,
        materials=materials,
    )


def assess_inventory(
    factory: FactoryRepository, order_id: str
) -> InventoryPlan | CommercialResult | None:
    order = assess_order(factory, order_id)
    if order is None or order.recommendation:
        return order
    try:
        return plan_inventory(factory, order)
    except InventoryDataError as exc:
        return order.model_copy(
            update={
                "recommendation": Recommendation.REVIEW,
                "constraints": (*order.constraints, str(exc)),
            }
        )
