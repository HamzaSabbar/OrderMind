"""Supplier quote lookups. Scope each client to a single evaluation."""

import json
from datetime import date, datetime
from pathlib import Path

import httpx
from pydantic import TypeAdapter

from app.config import SNAPSHOT
from app.schemas.evaluation import SupplierQuote

CATALOG = (
    Path(__file__).resolve().parents[2] / "data/OrderMind_MVP/04_external/supplier/offers.json"
)
QUOTES = TypeAdapter(list[SupplierQuote])


class QuoteError(Exception):
    """Insufficient reliable evidence for a procurement decision."""


def evaluate_supplier_offer(
    q: SupplierQuote,
    material_id: str,
    unit: str,
    quantity: int,
    required_date: date,
    as_of: datetime,
) -> None:
    if not (
        q.quote_id
        and q.supplier_id
        and q.capacity_id
        and q.material_id == material_id
        and q.unit == unit
        and q.currency == "MAD"
        and q.issued_at <= as_of < q.valid_until
        and as_of.date() <= q.expected_arrival_date <= required_date
        and q.requested_quantity == quantity
        and 0 < q.minimum_order_quantity <= quantity <= q.available_quantity
        and q.unit_price >= 0
        and q.delivery_cost >= 0
        and q.total_cost == q.unit_price * quantity + q.delivery_cost
    ):
        raise QuoteError("INVALID_SUPPLIER_QUOTE")


class SupplierClient:
    def __init__(self, http: httpx.Client, as_of: datetime = SNAPSHOT):
        self.http = http
        self.as_of = as_of
        self.cache = {}

    def get_supplier_availability(
        self, material_id: str, unit: str, quantity: int, required_date: date
    ) -> tuple[SupplierQuote, ...]:
        key = (material_id, unit, quantity, required_date)
        if key not in self.cache:
            try:
                response = self.http.get(
                    "/get_supplier_availability",
                    params={
                        "material_id": material_id,
                        "quantity": quantity,
                        "required_date": required_date.isoformat(),
                    },
                )
                response.raise_for_status()
                quotes = QUOTES.validate_json(response.content, strict=True)
            except httpx.HTTPError as exc:
                raise QuoteError("SUPPLIER_SERVICE_UNAVAILABLE") from exc
            except ValueError as exc:
                raise QuoteError("INVALID_SUPPLIER_RESPONSE") from exc
            for q in quotes:
                evaluate_supplier_offer(q, material_id, unit, quantity, required_date, self.as_of)
            self.cache[key] = tuple(quotes)
        return self.cache[key]

    def discover(self, material_id: str, unit: str, by: date) -> list[SupplierQuote]:
        # The endpoint only returns full matches. Probe each distinct catalog minimum
        # to discover current capacity, including partial suppliers and existing holds.
        try:
            rows = json.loads(CATALOG.read_text(encoding="utf8"))
            minima = {r["minimum_order_quantity"] for r in rows if r["material_id"] == material_id}
            if not minima or any(type(n) is not int or n <= 0 for n in minima):
                raise QuoteError("UNKNOWN_SUPPLIER_MINIMUM")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise QuoteError("INVALID_SUPPLIER_CATALOG") from exc
        pools = {}
        for minimum in sorted(minima):
            for q in self.get_supplier_availability(material_id, unit, minimum, by):
                if q.minimum_order_quantity != minimum:
                    continue
                if q.capacity_id in pools and pools[q.capacity_id] != q:
                    raise QuoteError("AMBIGUOUS_SUPPLIER_POOL")
                pools[q.capacity_id] = q
        return list(pools.values())

    def verify(self, offer: SupplierQuote, quantity: int, by: date) -> SupplierQuote:
        quotes = self.get_supplier_availability(offer.material_id, offer.unit, quantity, by)
        expected = offer.model_copy(
            update={
                "requested_quantity": quantity,
                "total_cost": offer.unit_price * quantity + offer.delivery_cost,
            }
        )
        if expected not in quotes:
            raise QuoteError("SUPPLIER_QUOTE_CHANGED")
        return expected
