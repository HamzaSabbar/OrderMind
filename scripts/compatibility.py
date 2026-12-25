"""Protect the stored-order contract independently of the latest audit capture."""

import json
from pathlib import Path

from app.config import SNAPSHOT

BASELINE = Path(__file__).resolve().parents[1] / "tests/fixtures/mvp_0_1.json"


def check_legacy_orders(results, factory_state):
    reference = json.loads(BASELINE.read_text(encoding="utf8"))
    if reference["snapshot"] != SNAPSHOT.isoformat() or reference["state"] != factory_state:
        raise ValueError("Factory snapshot, table contents or partner holds differ from MVP 0.1")
    expected = reference["results"]
    if len(expected) != 100 or results.keys() != expected.keys():
        raise ValueError("Pending order IDs differ from MVP 0.1")
    for key, original in expected.items():
        current = results[key]
        # Ignore JSON key order, but preserve types, decimal strings and array order.
        if json.dumps(original, sort_keys=True) != json.dumps(current, sort_keys=True):
            fields = sorted(
                name
                for name in original.keys() | current.keys()
                if name not in original
                or name not in current
                or json.dumps(original[name], sort_keys=True)
                != json.dumps(current[name], sort_keys=True)
            )
            raise ValueError(f"{key} differs from MVP 0.1 in {', '.join(fields)}")
