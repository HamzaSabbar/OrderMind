"""Offline intake benchmark. No application, database or model dependencies."""

import argparse
import csv
import hashlib
import json
import re
from email import policy
from email.parser import BytesParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/OrderMind_MVP"
VERSION = ROOT / "benchmarks/intake/v1"
LOCAL = ROOT / ".local/intake-v1"
EXERCISE = [
    "CMD004",
    "FR1",
    "CMD018",
    "EN2",
    "CMD044",
    "FR3",
    "CMD021",
    "EN4",
    "CMD015",
    "FR2",
    "CMD008",
    "EN3",
    "FR4",
    "EN1",
]
ROUTES = {"email": "emails/{}.eml", "pdf": "purchase_orders/{}.pdf", "json": "json/{}.json"}
FIELDS = [
    "order_id",
    "customer_id",
    "product_id",
    "product_description",
    "quantity",
    "delivery_city",
    "delivery_deadline",
    "deadline_inclusive",
    "max_unit_price",
    "currency",
    "transport_included",
]
CRITICAL = [f for f in FIELDS if f not in ("order_id", "product_description")]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def lines(rows):
    return "".join(
        json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows
    ).encode()


def read_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def match(pattern, body):
    found = re.search(pattern, body)
    return found.group(1) if found else None


def inventory():
    rows = []
    payloads = {}
    buyers = {}
    with (DATA / "03_requests/manifest.csv").open(encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            key, kind = row["order_id"], row["format"]
            route = "03_requests/" + ROUTES[kind].format(key)
            path = DATA / route
            if (
                not re.fullmatch(r"CMD\d{3}", key)
                or key in payloads
                or row["path"] != route
                or path.resolve() != path.absolute()
            ):
                raise ValueError(f"Unsafe or duplicate route {key}")
            raw = path.read_bytes()
            family, language, split, flags = "", "", "deferred", []
            payloads[key] = None
            if kind == "email":
                body = (
                    BytesParser(policy=policy.default)
                    .parsebytes(raw)
                    .get_body(("plain",))
                    .get_content()
                    .replace("\r\n", "\n")
                )
                payloads[key] = body
                buyers[key] = match(r"\b(C\d{3})\b", body)
                family = next(
                    name
                    for name, start in {
                        "reserve": "Please reserve",
                        "site": "Our ",
                        "order": "We would like",
                        "team": "Can your team",
                    }.items()
                    if body.splitlines()[2].startswith(start)
                )
                split = "held" if family == "team" else "dev"
                language = "en"
                for marker, label in [
                    ("previous order", "repeat"),
                    ("usual export", "unclear-design"),
                    ("under review", "no-budget"),
                    ("confirm the freight", "unclear-freight"),
                ]:
                    if marker in body:
                        flags.append(label)
            if kind == "json":
                split = "control"
                payloads[key] = json.loads(raw)
            rows.append([key, kind, split, language, family, "+".join(flags), digest(raw)])
    held = {buyers[r[0]] for r in rows if r[2] == "held"}
    for row in rows:
        if row[2] == "dev" and buyers[row[0]] in held:
            row[2] = "excluded"
    for item in read_rows(VERSION / "cases.jsonl"):
        key, body = item["case_id"], item["body"]
        if key in payloads or not re.fullmatch("(EN|FR)[1-4]", key):
            raise ValueError(key)
        payloads[key] = body
        rows.append(
            [
                key,
                "text",
                "challenge",
                key[:2].lower(),
                "",
                ["prospect", "conflict", "reply", "date"][int(key[-1]) - 1],
                digest(body.encode()),
            ]
        )
    return sorted(rows), payloads


def prepare():
    rows, payloads = inventory()
    with (VERSION / "inventory.csv").open(encoding="utf8", newline="") as file:
        if list(csv.reader(file))[1:] != rows:
            raise ValueError("Source or split changed. Review inventory before continuing.")
    return [
        {"case_id": key, "input": payloads[key]}
        for key, _, split, *_ in rows
        if split not in ("excluded", "deferred")
    ]


def parse(body):
    """English pattern comparator. Abstain on unrecognised constructions."""
    text = body.split("\n>")[0]
    quantity = match(r"\b([\d,]+) boxes", text)
    price = match(r"(?:up to|capped at|at or below|at most|Limit) MAD (\d+\.\d{2})\b", text)
    date = re.search(r"\b(\d{1,2}) ([A-Za-z]+) (\d{4})\b", text)
    months = [
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ]
    deadline = None
    if date and date[2] in months:
        from datetime import date as calendar_date

        try:
            deadline = calendar_date(
                int(date[3]), months.index(date[2]) + 1, int(date[1])
            ).isoformat()
        except ValueError:
            pass
    inclusive = match(r"\b(no later than|on or before|by|before|avant)\b", text)
    city = match(
        r"\b(?:in|to|Our) ([A-Z][a-z]+(?: [A-Z][a-z]+)?) (?=needs|site|before|by|on|no later)", text
    )
    freight = (
        True
        if "include delivery" in text or "including delivery" in text
        else False
        if "Invoice transport separately" in text
        else None
    )
    repeat = "same design as our previous order" in text
    description = (
        "Same as previous order"
        if repeat
        else "Our usual export packaging"
        if "usual export packaging" in text
        else match(r"BOX\d{3} / (.+?)(?: for us|\.|\?)", text)
    )
    fields = {
        "order_id": match(r"\b(CMD\d{3})\b", text),
        "customer_id": match(r"\b(C\d{3})\b", text),
        "product_id": match(r"\b(BOX\d{3})\b", text),
        "product_description": description,
        "quantity": int(quantity.replace(",", "")) if quantity else None,
        "delivery_city": city,
        "delivery_deadline": deadline,
        "deadline_inclusive": inclusive not in ("before", "avant") if inclusive else None,
        "max_unit_price": float(price) if price else None,
        "currency": "MAD" if "MAD" in text else None,
        "transport_included": freight,
    }
    return {
        "extraction": fields,
        "clarify": [
            f
            for f in CRITICAL
            if fields[f] is None and not (repeat and f == "product_id") and f != "currency"
        ],
    }


def predict(item):
    value = item["input"]
    if isinstance(value, dict):
        result = {
            "extraction": value,
            "clarify": [
                f
                for f in ("product_id", "max_unit_price", "transport_included")
                if value[f] is None
                and not (
                    f == "product_id" and value["product_description"] == "Same as previous order"
                )
            ],
        }
    else:
        result = parse(value)
    return {"case_id": item["case_id"], **result}


def freeze(path, inputs, predictions):
    content = lines(
        [{"benchmark": "intake-v1", "inputs_sha256": digest(lines(inputs))}, *predictions]
    )
    with path.open("xb") as file:
        file.write(content)
    print("Frozen SHA256", digest(content))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["prepare", "baseline", "score"])
    cli.add_argument("--run", type=Path, default=LOCAL / "baseline.jsonl")
    cli.add_argument("--sha256")
    args = cli.parse_args()
    inputs = prepare()
    LOCAL.mkdir(parents=True, exist_ok=True)
    if args.action == "prepare":
        (LOCAL / "inputs.jsonl").write_bytes(lines(inputs))
        prompts = {item["case_id"]: item["input"] for item in inputs}
        folder = LOCAL / "exercise"
        folder.mkdir(exist_ok=True)
        for key in EXERCISE:
            (folder / f"{key}.txt").write_text(prompts[key], encoding="utf-8")
        worksheet = LOCAL / "timings.csv"
        if not worksheet.exists():
            with worksheet.open("x", encoding="utf-8", newline="") as file:
                writer = csv.writer(file)
                writer.writerow(
                    [
                        "case_id",
                        "operator",
                        "method",
                        "seconds",
                        "corrections",
                        "missed_fields",
                        "clarification_needed",
                        "outcome",
                        "reviewer",
                        "notes",
                    ]
                )
                writer.writerows([[key, "", "manual", *([""] * 7)] for key in EXERCISE])
        print(len(inputs), "cases ready in", LOCAL)
    elif args.action == "baseline":
        freeze(args.run, inputs, map(predict, inputs))
    else:
        from scripts.intake_score import score

        print(score(args.run, args.sha256, inputs))


if __name__ == "__main__":
    main()
