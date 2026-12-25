"""Resolve exactly one destination without inheriting another site's conditions."""

from datetime import date, datetime, timedelta

from app.integrations.transport import VEHICLE_RULES
from app.schemas.records import ReceivingSite, Record, SuppliedSite
from app.schemas.request import DeliveryRequest, ReceivingConditions


class SiteResolution(Record):
    site: ReceivingSite | SuppliedSite | None = None
    evidence_id: str | None = None
    missing_fields: tuple[str, ...] = ()
    questions: tuple[str, ...] = ()
    constraints: tuple[str, ...] = ()


def _questions(site: ReceivingConditions) -> dict[str, str]:
    ask = {}
    if not (site.address or "").strip():
        ask["address"] = "What is the delivery street address?"
    if not site.receiving_days:
        ask["receiving_days"] = "Which weekdays can the site receive shipments?"
    if site.opens_at is None or site.opens_at.tzinfo is not None:
        ask["opens_at"] = "What time does receiving open on the factory clock?"
    if site.closes_at is None or site.closes_at.tzinfo is not None:
        ask["closes_at"] = "What time does receiving close on the factory clock?"
    if site.unloading_minutes is None or site.unloading_minutes >= 1440:
        ask["unloading_minutes"] = "How many minutes does unloading one truck take?"
    if not {"opens_at", "closes_at", "unloading_minutes"}.intersection(ask):
        start = datetime.combine(date.min, site.opens_at)
        end = datetime.combine(date.min, site.closes_at)
        if end <= start:
            ask["closes_at"] = "What closing time follows opening on the same day?"
        elif end - start < timedelta(minutes=site.unloading_minutes):
            ask["unloading_minutes"] = (
                "Can you confirm an unloading time that fits the receiving window?"
            )
    if site.max_pallets_per_drop is None:
        ask["max_pallets_per_drop"] = "How many pallets can the site receive per drop?"
    if site.appointment_required is None:
        ask["appointment_required"] = "Is a receiving appointment required?"
    elif site.appointment_required and site.notice_hours is None:
        ask["notice_hours"] = "How many hours of advance notice does an appointment require?"
    if site.vehicle_restrictions is None:
        ask["vehicle_restrictions"] = "Which vehicle or access restrictions apply, if any?"
    return ask


def resolve_site(
    delivery: DeliveryRequest, registered: ReceivingSite | None, *, site_key: str | None = None
) -> SiteResolution:
    city = " ".join(delivery.destination.split())
    if (
        delivery.receiving_site is None
        and registered
        and city.casefold() == registered.city.casefold()
    ):
        return SiteResolution(site=registered, evidence_id=registered.site_id)

    details = delivery.receiving_site or ReceivingConditions()
    # A blank city alone may refer to the registered site. Ask for the city first.
    ask = {} if not city and registered and delivery.receiving_site is None else _questions(details)
    key = site_key or ("REQUEST_SITE" if delivery.receiving_site is not None else None)
    restrictions = tuple(dict.fromkeys(details.vehicle_restrictions or ()))
    issues = []
    if not city or ask:
        issues.append("UNVERIFIED_RECEIVING_SITE")
    if any(rule not in VEHICLE_RULES for rule in restrictions):
        issues.append("UNSUPPORTED_VEHICLE_RESTRICTION")
    if issues:
        return SiteResolution(
            evidence_id=key,
            missing_fields=tuple(f"receiving_site.{field}" for field in ask),
            questions=tuple(ask.values()),
            constraints=tuple(issues),
        )

    # The simulator expects title-cased city names and exact vehicle conditions.
    site = SuppliedSite(
        site_id=key,
        city=city.title(),
        weekday_mask="".join(map(str, sorted(set(details.receiving_days)))),
        opens_at=details.opens_at,
        closes_at=details.closes_at,
        unloading_minutes=details.unloading_minutes,
        appointment_required=details.appointment_required,
        notice_hours=details.notice_hours or 0,
        max_pallets_per_drop=details.max_pallets_per_drop,
        restrictions=restrictions,
    )
    return SiteResolution(site=site, evidence_id=key)
