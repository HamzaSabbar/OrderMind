"""Capture two independent API passes for the opening-state acceptance audit."""

import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from time import perf_counter

import httpx
from sqlalchemy import inspect

from app.config import SNAPSHOT
from app.database import read_snapshot

ROOT = Path(__file__).resolve().parents[1]
CAPTURE = ROOT / ".local/phase11.json"


def state():
    with read_snapshot() as db:
        tables = {}
        for table in sorted(inspect(db).get_table_names(schema="ordermind")):
            name = db.dialect.identifier_preparer.quote(table)
            rows = db.exec_driver_sql(
                f"SELECT row_to_json(t)::text FROM ordermind.{name} t ORDER BY 1"
            ).scalars()
            tables[table] = sha256("\n".join(rows).encode()).hexdigest()
    holds = {
        p.name: sha256(p.read_bytes()).hexdigest() for p in CAPTURE.parent.glob("holds.sqlite3*")
    }
    return {"tables": tables, "holds": holds}


def capture():
    before = state()
    with read_snapshot() as db:
        keys = (
            db.exec_driver_sql("SELECT order_id FROM ordermind.pending_orders ORDER BY order_id")
            .scalars()
            .all()
        )
    if len(keys) != 100 or len(set(keys)) != 100 or len(before["tables"]) != 23:
        raise RuntimeError("Expected 100 distinct pending orders and 23 factory tables")
    data = {
        "started": datetime.now(UTC).isoformat(),
        "state": before,
        "results": {},
        "times_ms": {},
    }
    with httpx.Client(base_url="http://127.0.0.1:8000", trust_env=False, timeout=60) as api:
        health = api.get("/health").raise_for_status().json()
        if datetime.fromisoformat(health["snapshot"]) != SNAPSHOT or health["status"] != "ok":
            raise RuntimeError("Unexpected snapshot or degraded services")
        for number, ids in enumerate((keys, keys[::-1]), 1):
            for i, key in enumerate(ids, 1):
                start = perf_counter()
                response = api.post(f"/orders/{key}/evaluate")
                elapsed = (perf_counter() - start) * 1000
                if response.status_code != 200:
                    raise RuntimeError(f"{key} returned HTTP {response.status_code}")
                result = response.json()
                if result["order_id"] != key or result != data["results"].setdefault(key, result):
                    raise RuntimeError(f"{key} response changed between passes or has wrong ID")
                data["times_ms"].setdefault(key, []).append(elapsed)
                if i % 25 == 0:
                    print(f"Pass {number} completed {i} orders", flush=True)
            if state() != before:
                raise RuntimeError(f"Factory rows or partner holds changed during pass {number}")
    data["finished"] = datetime.now(UTC).isoformat()
    CAPTURE.write_text(json.dumps(data), encoding="utf8")
    return data


if __name__ == "__main__":
    capture()
