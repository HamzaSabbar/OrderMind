"""Run the complete fixed-snapshot acceptance audit and write reviewable results."""

import argparse
import csv
import json
from collections import Counter
from math import ceil
from statistics import mean, median

from app.config import SNAPSHOT
from app.database import read_snapshot
from app.repositories import FactoryRepository
from scripts.audit import Audit
from scripts.capture import CAPTURE, ROOT, capture, state
from scripts.compatibility import check_legacy_orders

REPORTS = ROOT / "reports"
EXPECTED = {"ACCEPT": 28, "RENEGOTIATE": 21, "REVIEW": 31, "REJECT": 6, "NEEDS_CLARIFICATION": 14}


def difference(plan):
    if plan and plan.cost_breakdown:
        return sum(plan.cost_breakdown.model_dump().values()) - plan.variable_cost_mad
    return None


def row(result, timings):
    offer = next(iter(result.alternatives), None)
    return {
        "order_id": result.order_id,
        "recommendation": result.recommendation,
        "quantity": result.quantity,
        "product_id": result.product_id,
        "constraints": " | ".join(result.constraints),
        "missing_fields": " | ".join(result.missing_fields),
        "approvals": " | ".join(result.required_approvals),
        "opening_price_mad": result.proposed_unit_price,
        "budget_mad": result.max_unit_price,
        "opening_deadline": result.last_delivery_date,
        "opening_arrival": result.expected_delivery,
        "opening_cost_mad": result.variable_cost_mad,
        "opening_margin_pct": result.margin_ratio,
        "opening_lines_minus_total_mad": difference(result),
        "changes": " | ".join(offer.changes) if offer else "",
        "revised_price_mad": offer.unit_price if offer else None,
        "revised_deadline": offer.last_delivery_date if offer else None,
        "revised_drops": len(offer.delivery.shipments) if offer else None,
        "revised_margin_pct": offer.margin_ratio if offer else None,
        "revised_lines_minus_total_mad": difference(offer),
        "pass_1_ms": round(timings[0], 2),
        "pass_2_ms": round(timings[1], 2),
        "justification": result.justification,
    }


def report(data, results, counts):
    rows = [row(r, data["times_ms"][r.order_id]) for r in results]
    REPORTS.mkdir(exist_ok=True)
    with (REPORTS / "orders.csv").open("w", newline="", encoding="utf8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    timings = sorted((t, k) for k, pair in data["times_ms"].items() for t in pair)
    values = [t for t, _ in timings]
    worst, key = timings[-1]
    summary = "\n".join(f"| {k} | {v} |" for k, v in EXPECTED.items())
    checks = "\n".join(f"| {k.capitalize()} | {n} |" for k, n in sorted(counts.items()))
    differences = [d for r in results for p in (r, *r.alternatives) if (d := difference(p))]
    unresolved = ", ".join(
        r.order_id for r in results if "INCONCLUSIVE_ALTERNATIVE_SEARCH" in r.constraints
    )
    content = f"""# OrderMind MVP 0.1 acceptance results

**Passed for the supplied opening state.** The factory clock was {SNAPSHOT.isoformat()}.
The live run started at {data["started"]} and ended at {data["finished"]}.
[Per-order results](orders.csv) list terms, constraints, approvals and both response times.

## Recommendations

| Outcome | Independent orders |
| --- | ---: |
{summary}

Each call starts from the same inventory and capacity. These counts cannot
be used to promise simultaneous fulfillment.

## Verified evidence

| Check | Count |
| --- | ---: |
{checks}

Plan counts include opening and revised scenarios. A shipment or machine
segment can appear in both. Checks compare retrieved schedules, bills of
materials, prices, delivery requirements, quotes and pool limits against
PostgreSQL records and the simulator catalogs. Each model must serialize back
to the full response. The audit calculates costs from quantities and rates.

In {len(differences)} plans the sum of displayed components differs from the
displayed total by at most {max(map(abs, differences), default=0):.2f} MAD.
The CSV shows the signed difference. Totals and margin checks use unrounded
amounts. Rounded cost lines are for presentation only.

The following scheduling searches remain inconclusive and require human
review. {unresolved}.

## Repeatability and state

All 200 local POST requests returned HTTP 200. All 100 parsed response pairs
matched when the order sequence was reversed. Sorted row fingerprints of
all 23 factory tables and the local hold-file state matched before and after
each pass. No partner hold files were present. These are boundary checks,
not a continuous trace of all activity.

## Response times

| Metric | Milliseconds |
| --- | ---: |
| Median | {median(values):.1f} |
| Mean | {mean(values):.1f} |
| 95th percentile | {values[ceil(0.95 * len(values)) - 1]:.1f} |
| Maximum ({key}) | {worst:.1f} |

The client sent one request at a time over a reused loopback connection,
timed through receipt of the response body. Percentiles use nearest rank.
These measurements describe the local run only. They do not establish a
concurrent throughput target or a production service guarantee.
"""
    (REPORTS / "validation.md").write_text(content, encoding="utf8")
    print(content)


def validate(data):
    if data["state"] != state() or data["state"]["holds"]:
        raise RuntimeError("The audit needs the same opening data and no simulator holds")
    check_legacy_orders(data["results"], data["state"])
    results = []
    with read_snapshot() as db:
        audit = Audit(FactoryRepository(db))
        ids = (
            db.exec_driver_sql("SELECT order_id FROM ordermind.pending_orders ORDER BY order_id")
            .scalars()
            .all()
        )
        assert len(ids) == 100 and set(ids) == set(data["results"]) == set(data["times_ms"])
        for key in ids:
            try:
                assert len(data["times_ms"][key]) == 2
                results.append(audit.check(key, data["results"][key]))
            except Exception as exc:
                raise RuntimeError(f"Evidence check failed for {key}") from exc
    assert sum(r.quantity for r in results) == 1608000
    assert Counter(r.recommendation for r in results) == EXPECTED
    report(data, results, audit.counts)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Use standard Python without -O so acceptance assertions run")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--replay",
        action="store_true",
        help="Check the last completed capture against the database without sending new POST requests",
    )
    args = parser.parse_args()
    validate(json.loads(CAPTURE.read_text(encoding="utf8")) if args.replay else capture())
