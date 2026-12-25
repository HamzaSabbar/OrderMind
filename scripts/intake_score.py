"""Scoring only. Never import from the extraction runner."""

import json
from collections import Counter, defaultdict

from scripts.intake_benchmark import (
    CRITICAL,
    DATA,
    FIELDS,
    VERSION,
    digest,
    inventory,
    lines,
    read_rows,
)


def references():
    rows = read_rows(DATA / "00_checks/expected_extractions.jsonl")
    gold = {r["extraction"]["order_id"]: r for r in rows}
    if len(rows) != 100 or len(gold) != 100:
        raise ValueError("Invalid supplied answer set")
    # These emails contain neither a ceiling nor an explicit currency.
    for key in ("CMD021", "CMD064"):
        gold[key]["extraction"]["currency"] = None
    for row in read_rows(VERSION / "labels/expected.jsonl"):
        if row["case_id"] in gold:
            raise ValueError("Duplicate label")
        gold[row["case_id"]] = row
    return gold


def equal(a, b):
    if type(a) in (int, float) and type(b) in (int, float):
        return a == b
    return type(a) is type(b) and a == b


def measure(actual, expected):
    counts = Counter(cases=1)
    errors = []
    for field in FIELDS:
        a, b = actual["extraction"][field], expected["extraction"][field]
        correct = equal(a, b)
        if field in CRITICAL and b is not None:
            counts["explicit"] += 1
            counts["correct"] += correct
            counts[field] += 1
            counts[field + "_correct"] += correct
        if not correct:
            errors.append(field)
            if field in CRITICAL:
                counts["unsupported"] += b is None
                counts["wrong_customer"] += field == "customer_id" and a is not None
    ask, needed = set(actual["clarify"]), set(expected["clarify"])
    counts["missed"] = len(needed - ask)
    counts["extra"] = len(ask - needed)
    if ask != needed:
        errors.append("clarify")
    counts["exact"] = not errors
    repeat = expected.get("history_id") is not None
    counts["repeat"] = repeat
    if any(actual.get(k) is not None for k in ("history_id", "resolved_product_id")):
        if repeat:
            counts["attempt"] = 1
            counts["resolved"] = all(
                actual.get(k) == expected[k] for k in ("history_id", "resolved_product_id")
            )
            if not counts["resolved"]:
                errors.append("history")
        elif (
            actual.get("history_id") is not None
            or actual.get("resolved_product_id") != expected["extraction"]["product_id"]
        ):
            counts["invalid_resolution"] = 1
            errors.append("unsupported resolution")
    return counts, errors


def score(path, sha256, inputs):
    raw = path.read_bytes()
    if digest(raw) != sha256:
        raise ValueError("Supply the original frozen SHA256 with --sha256")
    header, *rows = map(json.loads, raw.splitlines())
    if header != {"benchmark": "intake-v1", "inputs_sha256": digest(lines(inputs))}:
        raise ValueError("Wrong benchmark or inputs")
    ids = {item["case_id"] for item in inputs}
    if len(rows) != len(ids) or {r["case_id"] for r in rows} != ids:
        raise ValueError("Missing, extra or duplicate predictions")
    for row in rows:
        asks = row["clarify"]
        if (
            set(row["extraction"]) != set(FIELDS)
            or not isinstance(asks, list)
            or len(set(asks)) != len(asks)
            or not set(asks) <= set(FIELDS)
        ):
            raise ValueError(f"Malformed prediction {row['case_id']}")
    gold = references()
    groups = {
        key: lang + "-challenge" if split == "challenge" else split
        for key, _, split, lang, *_ in inventory()[0]
    }
    totals = defaultdict(Counter)
    diagnostics = []
    for row in rows:
        key = row["case_id"]
        counts, errors = measure(row, gold[key])
        totals[groups[key]].update(counts)
        if errors:
            diagnostics.append(f"{key} {', '.join(errors)}")
    report = [
        "Group | Explicit | Exact | Unsupported | Wrong customer | Missed | Extra | History correct/attempts/eligible | Invalid resolutions",
        "---|---|---|---|---|---|---|---|---",
    ]
    for group, c in sorted(totals.items()):
        report.append(
            f"{group} | {c['correct']}/{c['explicit']} | {c['exact']}/{c['cases']} | {c['unsupported']} | {c['wrong_customer']} | {c['missed']} | {c['extra']} | {c['resolved']}/{c['attempt']}/{c['repeat']} | {c['invalid_resolution']}"
        )
    report.extend(
        ["", "Field | " + " | ".join(sorted(totals)), "---|" + "|".join("---" for _ in totals)]
    )
    for field in CRITICAL:
        report.append(
            field
            + " | "
            + " | ".join(f"{c[field + '_correct']}/{c[field]}" for _, c in sorted(totals.items()))
        )
    return "\n".join(report + ["", *diagnostics])
