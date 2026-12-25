"""Read-only carrier quotes, scoped to one receiving site and evaluation."""

from datetime import UTC, date, datetime, timedelta

import httpx
from pydantic import TypeAdapter

from app.config import SNAPSHOT
from app.schemas.evaluation import TransportQuote
from app.schemas.records import ReceivingSite, SuppliedSite

QUOTES = TypeAdapter(list[TransportQuote])
DAY = timedelta(days=1)
VEHICLE_RULES = {
    "Tail lift required": lambda quote: quote.tail_lift,
    "Covered vehicles only": lambda quote: quote.covered_vehicle,
    "Rear unloading only": lambda quote: quote.rear_unloading,
    "No articulated trucks": lambda quote: not quote.articulated,
    "Pallet label required": lambda quote: True,
}


class TransportError(Exception):
    """The available evidence cannot establish a reliable delivery plan."""


def validate_receiving_conditions(
    site: ReceivingSite | SuppliedSite, quote: TransportQuote, as_of: datetime = SNAPSHOT
) -> datetime:
    """Return the end of unloading in the plant's fixed UTC clock."""
    arrival = datetime.combine(quote.expected_arrival, quote.arrival_time, UTC)
    finish = arrival + timedelta(minutes=site.unloading_minutes)
    if not (
        quote.destination == site.city
        and 0 < quote.quoted_pallets <= site.max_pallets_per_drop
        and str(arrival.isoweekday()) in site.weekday_mask
        and arrival.time() >= site.opens_at
        and site.unloading_minutes > 0
        and finish <= datetime.combine(arrival.date(), site.closes_at, UTC)
        and (
            not site.appointment_required
            or (arrival - as_of).total_seconds() >= site.notice_hours * 3600
        )
        and all(rule in VEHICLE_RULES and VEHICLE_RULES[rule](quote) for rule in site.restrictions)
    ):
        raise TransportError("RECEIVING_CONDITIONS_MISMATCH")
    return finish


class TransportClient:
    def __init__(
        self, http: httpx.Client, site: ReceivingSite | SuppliedSite, as_of: datetime = SNAPSHOT
    ):
        self.http = http
        self.site = site
        self.as_of = as_of
        self.cache = {}

    def get_transport_quotes(
        self, pickup: date, last_arrival: date, pallets: int
    ) -> tuple[TransportQuote, ...]:
        key = (pickup, last_arrival, pallets)
        if key in self.cache:
            return self.cache[key]
        if pickup > last_arrival or pallets > self.site.max_pallets_per_drop:
            return ()
        try:
            response = self.http.get(
                "/get_transport_quotes",
                params={
                    "origin": "Casablanca",
                    "destination": self.site.city,
                    **(
                        {"customer_id": self.site.customer_id}
                        if isinstance(self.site, ReceivingSite)
                        else {}
                    ),
                    "pickup_date": pickup.isoformat(),
                    "delivery_before": (last_arrival + DAY).isoformat(),
                    "pallets": pallets,
                },
            )
            response.raise_for_status()
            quotes = QUOTES.validate_json(response.content, strict=True)
        except httpx.HTTPError as exc:
            raise TransportError("TRANSPORT_SERVICE_UNAVAILABLE") from exc
        except ValueError as exc:
            raise TransportError("INVALID_TRANSPORT_RESPONSE") from exc
        seen = set()
        eligible = []
        for q in quotes:
            departure = datetime.combine(q.pickup_date, q.pickup_time, UTC)
            arrival = datetime.combine(q.expected_arrival, q.arrival_time, UTC)
            if not (
                q.quote_id
                and q.quote_id not in seen
                and q.capacity_id
                and q.carrier_id
                and q.origin == "Casablanca"
                and q.pickup_date == pickup
                and self.as_of <= departure < arrival
                and arrival.date() <= last_arrival
                and q.issued_at <= self.as_of < q.valid_until
                and q.availability
                and q.quoted_pallets == pallets
                and q.available_capacity >= pallets
                and q.currency == "MAD"
                and min(q.dispatch_cost, q.price_per_pallet) >= 0
                and q.transportation_cost == q.dispatch_cost + q.price_per_pallet * pallets
            ):
                raise TransportError("INVALID_TRANSPORT_QUOTE")
            seen.add(q.quote_id)
            try:
                validate_receiving_conditions(self.site, q, self.as_of)
            except TransportError:
                # City quotes are unfiltered. A registered quote is already site-specific.
                if isinstance(self.site, ReceivingSite) or q.destination != self.site.city:
                    raise
                continue
            eligible.append(q)
        self.cache[key] = tuple(eligible)
        return self.cache[key]

    def verify_load(self, lane: TransportQuote, pallets: int, last_arrival: date) -> TransportQuote:
        expected = lane.model_copy(
            update={
                "quoted_pallets": pallets,
                "transportation_cost": lane.dispatch_cost + lane.price_per_pallet * pallets,
            }
        )
        for quote in self.get_transport_quotes(lane.pickup_date, last_arrival, pallets):
            if quote == expected:
                return quote
        raise TransportError("TRANSPORT_QUOTE_CHANGED")
