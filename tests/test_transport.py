from datetime import UTC, date, datetime, time

import httpx
import pytest

from app.integrations.transport import (
    TransportClient,
    TransportError,
    validate_receiving_conditions,
)
from app.schemas.evaluation import TransportQuote
from app.schemas.records import ReceivingSite, SuppliedSite
from app.services.logistics import (
    calculate_pallet_requirements,
    determine_earliest_pickup,
    evaluate_split_shipments,
)

SITE = ReceivingSite(
    site_id="S",
    customer_id="C",
    city="Fez",
    weekday_mask="123456",
    opens_at=time(9),
    closes_at=time(16),
    unloading_minutes=90,
    appointment_required=True,
    notice_hours=24,
    max_pallets_per_drop=3,
    delivery_restrictions="Tail lift required",
)


def lane(**updates):
    row = {
        "quote_id": "Q",
        "capacity_id": "pool",
        "carrier_id": "TR1",
        "carrier_name": "Carrier",
        "origin": "Casablanca",
        "destination": "Fez",
        "pickup_date": "2027-03-08",
        "pickup_time": "09:00",
        "expected_arrival": "2027-03-09",
        "arrival_time": "14:30",
        "available_capacity": 3,
        "availability": True,
        "tail_lift": True,
        "covered_vehicle": False,
        "rear_unloading": True,
        "articulated": True,
        "dispatch_cost": 100,
        "price_per_pallet": 10,
        "quoted_pallets": 1,
        "transportation_cost": 110,
        "quote_validity_hours": 12,
        "issued_at": "2027-03-07T08:00:00Z",
        "valid_until": "2027-03-07T20:00:00Z",
        "currency": "MAD",
    }
    return {**row, **updates}


def test_rounding_and_pickup():
    assert calculate_pallet_requirements(3000, 1100) == 3
    assert calculate_pallet_requirements(2200, 1100) == 2
    assert calculate_pallet_requirements(2201, 1100) == 3
    assert determine_earliest_pickup(
        date(2027, 3, 7), datetime(2027, 3, 14, 8, tzinfo=UTC)
    ) == date(2027, 3, 15)
    with pytest.raises(TransportError):
        calculate_pallet_requirements(1, 0)


def test_unloading_exactly_at_close():
    q = TransportQuote.model_validate(lane())
    assert validate_receiving_conditions(SITE, q).time() == time(16)


def test_supplied_site_filters_unscoped_city_quotes_locally():
    site = SuppliedSite(
        **SITE.model_dump(exclude={"customer_id", "delivery_restrictions"}),
        restrictions=("Tail lift required", "Rear unloading only"),
    )

    def handler(request):
        assert "customer_id" not in request.url.params
        assert request.url.params["destination"] == "Fez"
        return httpx.Response(
            200,
            json=[
                lane(quote_id="Wrong vehicle", rear_unloading=False),
                lane(quote_id="Too late", arrival_time="14:31"),
                lane(quote_id="No lift", tail_lift=False),
                lane(),
            ],
        )

    with httpx.Client(
        base_url="http://transport.test", transport=httpx.MockTransport(handler)
    ) as http:
        (quote,) = TransportClient(http, site).get_transport_quotes(
            date(2027, 3, 8), date(2027, 3, 9), 1
        )
        assert quote.quote_id == "Q"


@pytest.mark.parametrize(
    "change",
    [
        {"arrival_time": "14:31"},
        {"arrival_time": "08:59"},
        {"expected_arrival": "2027-03-14"},
        {"tail_lift": False},
        {"quoted_pallets": 4},
        {"destination": "Rabat"},
        {"expected_arrival": "2027-03-07"},
    ],
)
def test_receiving_rules(change):
    with pytest.raises(TransportError):
        validate_receiving_conditions(SITE, TransportQuote.model_validate(lane(**change)))


@pytest.mark.parametrize(
    "change",
    [
        {"availability": False},
        {"valid_until": "2027-03-07T08:00:00Z"},
        {"available_capacity": 0},
        {"transportation_cost": 111},
        {"expected_arrival": "2027-03-10"},
        {"pickup_date": "2027-03-07"},
        {"currency": "EUR"},
        {"pickup_time": "invalid"},
    ],
)
def test_invalid_quote_rejected(change):
    def handler(request):
        assert request.method == "GET" and request.url.path == "/get_transport_quotes"
        assert request.url.params["delivery_before"] == "2027-03-10"
        assert request.url.params["customer_id"] == "C"
        return httpx.Response(200, json=[lane(**change)])

    with (
        httpx.Client(
            base_url="http://transport.test", transport=httpx.MockTransport(handler)
        ) as http,
        pytest.raises(TransportError),
    ):
        TransportClient(http, SITE).get_transport_quotes(date(2027, 3, 8), date(2027, 3, 9), 1)


@pytest.mark.parametrize(("shared", "expected"), [(True, []), (False, [300, 100])])
def test_pool_is_not_counted_twice(shared, expected):
    def handler(request):
        if request.url.params["pickup_date"] != "2027-03-08":
            return httpx.Response(200, json=[])
        n = int(request.url.params["pallets"])
        fields = {"quoted_pallets": n, "transportation_cost": 100 + 10 * n}
        return httpx.Response(
            200,
            json=[
                lane(**fields),
                lane(
                    **fields,
                    quote_id="Q2",
                    capacity_id="pool" if shared else "second",
                    arrival_time="10:00",
                ),
            ],
        )

    with httpx.Client(
        base_url="http://transport.test", transport=httpx.MockTransport(handler)
    ) as http:
        loads = evaluate_split_shipments(
            TransportClient(http, SITE), 400, 400, date(2027, 3, 8), 100, date(2027, 3, 9)
        )
    assert [boxes for _, boxes in loads] == expected


def test_early_load_and_independent_pallet_rounding():
    def handler(request):
        n = int(request.url.params["pallets"])
        day = request.url.params["pickup_date"]
        return httpx.Response(
            200,
            json=[
                lane(
                    quote_id=day,
                    capacity_id=day,
                    quoted_pallets=n,
                    transportation_cost=100 + 10 * n,
                    pickup_date=day,
                    arrival_time="10:00" if day.endswith("08") else "14:30",
                )
            ],
        )

    with httpx.Client(
        base_url="http://transport.test", transport=httpx.MockTransport(handler)
    ) as http:
        loads = evaluate_split_shipments(
            TransportClient(http, SITE), 390, 105, date(2027, 3, 9), 100, date(2027, 3, 9)
        )
    assert [(n, q.quoted_pallets) for q, n in loads] == [(105, 2), (285, 3)]
