"""Two local FastAPI simulations. All dates refer to the fixed planning snapshot."""
from datetime import date, datetime, timedelta
from pathlib import Path
from decimal import Decimal
from contextlib import closing
import csv
import json
import os
import sqlite3
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

BASE = Path(__file__).resolve().parent
STATE = Path(os.environ.get("ORDERMIND_STATE", BASE / "holds.sqlite3"))
AS_OF = datetime.fromisoformat("2027-03-07T08:00:00+00:00")
supplier = FastAPI(title="OrderMind | Supplier availability", version="1.0")
transport = FastAPI(title="OrderMind | Transport quotes", version="1.0")


def read(path):
    return json.loads((BASE / path).read_text(encoding="utf8"))


OFFERS = read("supplier/offers.json")
LANES = read("transport/quotes.json")
SITES = {s["customer_id"]: s for s in read("transport/receiving_sites.json")}
with (BASE.parent / "03_requests/manifest.csv").open(encoding="utf8") as f:
    ORDERS = {row["order_id"] for row in csv.DictReader(f)}


def connect():
    db = sqlite3.connect(STATE, timeout=15, isolation_level=None)
    db.execute("""CREATE TABLE IF NOT EXISTS holds (
        service TEXT, hold_id TEXT, order_id TEXT, capacity_id TEXT, quote_id TEXT, units INTEGER,
        PRIMARY KEY(service,hold_id), CHECK(units > 0))""")
    return db


def totals(service):
    if not STATE.exists():
        return {}
    with closing(connect()) as db:
        return dict(db.execute("SELECT capacity_id, SUM(units) FROM holds WHERE service=? GROUP BY capacity_id", (service,)))


def valid(row):
    return datetime.fromisoformat(row["issued_at"]) <= AS_OF < datetime.fromisoformat(row["valid_until"])


def charge(rate, count, fixed):
    return float((Decimal(str(rate)) * count + Decimal(str(fixed))).quantize(Decimal(".01")))


@supplier.get("/get_supplier_availability")
def get_supplier_availability(material_id: str, quantity: int = Query(gt=0), required_date: date = Query()):
    """Return full matches. Order quantities in the material's whole inventory unit."""
    used = totals("supplier")
    result = []
    for a in OFFERS:
        free = a["available_quantity"] - used.get(a["capacity_id"], 0)
        if a["material_id"] != material_id or not valid(a):
            continue
        if date.fromisoformat(a["expected_arrival_date"]) > required_date:
            continue
        if a["minimum_order_quantity"] <= quantity <= free:
            result.append(dict(a, available_quantity=free, requested_quantity=quantity,
                               total_cost=charge(a["unit_price"], quantity, a["delivery_cost"])))
    return sorted(result, key=lambda r: (r["total_cost"], r["expected_arrival_date"]))


def site_allows(site, lane, pallets):
    eta = datetime.fromisoformat(lane["expected_arrival"] + "T" + lane["arrival_time"] + "+00:00")
    end = eta + timedelta(minutes=site["unloading_minutes"])
    if site["city"] != lane["destination"] or pallets > site["max_pallets_per_drop"]:
        return False
    if str(eta.isoweekday()) not in site["weekday_mask"]:
        return False
    if eta.strftime("%H:%M") < site["opens_at"] or end.strftime("%H:%M") > site["closes_at"]:
        return False
    if site["appointment_required"] and eta - AS_OF < timedelta(hours=site["notice_hours"]):
        return False
    return {"Tail lift required": lane["tail_lift"], "Covered vehicles only": lane["covered_vehicle"],
            "Rear unloading only": lane["rear_unloading"], "No articulated trucks": not lane["articulated"],
            "Pallet label required": True}[site["delivery_restrictions"]]


@transport.get("/get_transport_quotes")
def get_transport_quotes(origin: str, destination: str, pallets: int = Query(gt=0),
                         pickup_date: date = Query(), delivery_before: date = Query(),
                         customer_id: str | None = None):
    """Strict upper date bound. For an inclusive deadline pass the following day."""
    used = totals("transport")
    if customer_id is not None and customer_id not in SITES:
        raise HTTPException(404, "Unknown customer")
    result = []
    for a in LANES:
        if (a["origin"], a["destination"], a["pickup_date"]) != (origin, destination, pickup_date.isoformat()):
            continue
        free = a["available_capacity"] - used.get(a["capacity_id"], 0)
        if not a["availability"] or not valid(a) or free < pallets:
            continue
        if date.fromisoformat(a["expected_arrival"]) >= delivery_before:
            continue
        if customer_id and not site_allows(SITES[customer_id], a, pallets):
            continue
        result.append(dict(a, quoted_pallets=pallets, available_capacity=free,
                           transportation_cost=charge(a["price_per_pallet"], pallets, a["dispatch_cost"])))
    return sorted(result, key=lambda r: (r["transportation_cost"], r["expected_arrival"]))


class Hold(BaseModel):
    order_id: str
    quote_id: str
    units: int = Field(gt=0, strict=True)


def add_holds(app, service, records, capacity_field):
    by_id = {r["quote_id"]: r for r in records}

    @app.put("/holds/{hold_id}")
    def hold(hold_id: str, body: Hold):
        """Atomically hold a whole quantity against a pool. Repeating an identical request is safe."""
        a = by_id.get(body.quote_id)
        if not a or body.order_id not in ORDERS:
            raise HTTPException(404, "Unknown quote or request")
        if not valid(a) or not a.get("availability", True) or body.units < a.get("minimum_order_quantity", 1):
            raise HTTPException(422, "Unavailable or below minimum")
        key = a["capacity_id"]
        record = (body.order_id, key, body.quote_id, body.units)
        with closing(connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT order_id,capacity_id,quote_id,units FROM holds WHERE service=? AND hold_id=?",
                                  (service, hold_id)).fetchone()
            if existing and record != existing:
                raise HTTPException(409, "Hold ID already used with different terms")
            if not existing:
                occupied = db.execute("SELECT COALESCE(SUM(units),0) FROM holds WHERE service=? AND capacity_id=?",
                                      (service, key)).fetchone()[0]
                if occupied + body.units > a[capacity_field]:
                    raise HTTPException(409, "Insufficient shared capacity")
                db.execute("INSERT INTO holds VALUES (?,?,?,?,?,?)", (service, hold_id, *record))
            db.commit()
        return dict(hold_id=hold_id, capacity_id=key, **body.model_dump())

    @app.delete("/holds/{hold_id}")
    def release(hold_id: str):
        with closing(connect()) as db:
            cur = db.execute("DELETE FROM holds WHERE service=? AND hold_id=?", (service, hold_id))
            return {"released": cur.rowcount == 1}


add_holds(supplier, "supplier", OFFERS, "available_quantity")
add_holds(transport, "transport", LANES, "available_capacity")

