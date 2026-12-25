# Partner simulations

Use the JSON directly or launch the two local FastAPI apps. All quote checks use a fixed clock of 7 March 2027 at 08:00 UTC. New holds persist until released. No external supplier or carrier is contacted.

From this folder, install the dependencies with Python 3.10 or newer, then start one command in each terminal.

```sh
python -m pip install -r requirements.txt
python -m uvicorn partners:supplier --host 127.0.0.1 --port 8001
python -m uvicorn partners:transport --host 127.0.0.1 --port 8002
```

Open [supplier docs](http://127.0.0.1:8001/docs) or [transport docs](http://127.0.0.1:8002/docs). Both services read the original files and the sibling request manifest.

## Quote requests

- [Supplier example](http://127.0.0.1:8001/get_supplier_availability?material_id=P01&quantity=10000&required_date=2027-03-10) returns full matches arriving on or before 10 March. SUP001 charges MAD 41,500 for 10,000 sheets including delivery. The quantity must meet the minimum and fit the remaining offer.
- [Transport example](http://127.0.0.1:8002/get_transport_quotes?origin=Casablanca&destination=Tangier&pallets=100&pickup_date=2027-03-13&delivery_before=2027-03-15&customer_id=C001) includes TR001 at MAD 12,000 for arrival on 14 March. The delivery_before date is exclusive. Add one day to an inclusive deadline. Optional customer_id filters for receiving hours, access, notice and maximum pallets.

A quote lookup never consumes capacity. An empty list means no full match. Read raw pools to explore partial loads. A carrier row reports the cost for its quoted_pallets. For a different load, use dispatch_cost + price_per_pallet × pallets. Availability false closes that departure even if a reference price is present.

## Shared holds

Every supplier and material pair has one pool. All routes from a carrier on one date share one carrier pool. Never add the capacity across routes. Each service supports the same two calls.

```sh
curl -X PUT http://127.0.0.1:8001/holds/example-1 -H "Content-Type: application/json" -d '{"order_id":"CMD001","quote_id":"SQ-SUP001-P01","units":10000}'
curl -X DELETE http://127.0.0.1:8001/holds/example-1
```

Use whole material units or pallets. A repeated identical PUT is idempotent. A conflicting hold or exhausted capacity returns HTTP 409. A hold checks the order ID, quote, quantity and shared capacity. The caller is responsible for matching the order to a suitable lane, product, date and approved split. Each hold is atomic within one pool. Global multi-resource allocation remains the optimizer’s responsibility.

Holds are saved in a local SQLite file, separate from the PostgreSQL input data. Set the same ORDERMIND_STATE environment variable in both services to select a fresh file for an independent run. The two apps are local simulations with no authentication. Keep them on loopback.

