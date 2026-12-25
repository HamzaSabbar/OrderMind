"""Transform untrusted references into review-only candidates using local evidence."""

import re
from collections import defaultdict
from datetime import date
from decimal import Decimal
from uuid import uuid4

from pydantic import ValidationError

from app.schemas.intake_review import (
    CandidateField,
    Claim,
    Clarification,
    Conflict,
    LookupReference,
    LookupResult,
    ManagerCorrection,
    Name,
    RunResult,
    Source,
    Span,
    Value,
)

MONTHS = {
    word: n
    for n, pair in enumerate(
        zip(
            [
                "january",
                "february",
                "march",
                "april",
                "may",
                "june",
                "july",
                "august",
                "september",
                "october",
                "november",
                "december",
            ],
            [
                "janvier",
                "février",
                "mars",
                "avril",
                "mai",
                "juin",
                "juillet",
                "août",
                "septembre",
                "octobre",
                "novembre",
                "décembre",
            ],
            strict=True,
        ),
        1,
    )
    for word in pair
}
TERMS = {
    "quantity_unit": {
        "BOX": ("box", "boxes", "carton", "cartons", "boîte", "boîtes"),
        "PALLET": ("pallet", "pallets", "palette", "palettes"),
        "PIECE": ("piece", "pieces", "pièce", "pièces"),
    },
    "design_reference": {
        "PREVIOUS_ORDER": (
            "same as last time",
            "same as previous order",
            "same design as our previous order",
            "comme la dernière fois",
            "comme la dernière commande",
        )
    },
    "shipping_included": {
        True: (
            "including delivery",
            "delivery included",
            "include delivery",
            "livraison comprise",
            "port compris",
            "transport inclus",
        ),
        False: (
            "invoice transport separately",
            "transport separately",
            "port en sus",
            "transport à part",
            "hors livraison",
        ),
    },
    "tax_basis": {
        "INCLUDED": ("ttc", "tax included", "including vat"),
        "EXCLUDED": ("ht", "excluding vat", "hors taxes"),
    },
    "price_basis": {
        "PER_BOX": ("per box", "par carton", "par boîte"),
        "TOTAL": ("total", "in total", "au total"),
        "PER_PALLET": ("per pallet", "par palette"),
    },
}
QUESTIONS = {
    "customer_id": "Which account or new prospect is this for?",
    "product_id": "Which SKU or design should we use?",
    "quantity": "How many units are requested?",
    "quantity_unit": "What unit is the quantity in?",
    "destination": "Where should we deliver?",
    "deadline": "What is the delivery date, including the year?",
    "deadline_type": "Is delivery allowed on that date or strictly before it?",
    "shipping_included": "Should the price include delivery?",
    "max_unit_price": "What is the buyer's maximum price per box?",
    "proposed_unit_price": "What selling price per box do you propose?",
    "currency": "Which currency applies?",
    "price_basis": "Is the price per box or on another basis?",
    "tax_basis": "Does the price include tax?",
}
REQUIRED = (
    "customer_id",
    "quantity",
    "quantity_unit",
    "destination",
    "deadline",
    "deadline_type",
    "shipping_included",
)
DATE_PREFIX = r"(?:(on or before|no later than|by(?: the end of)?|au plus tard le|strictly before|before|avant le)\b\s*)?"
UNSUPPORTED = "The supplied evidence does not support this value."


def checked(span: Span, sources: dict[str, Source], kind="MESSAGE") -> bool:
    source = sources.get(span.source_id)
    if not source or source.kind != kind or span.end > len(source.text):
        return False
    text = source.text
    if text[span.start : span.end] != span.quote:
        return False
    # Do not turn a substring of an identifier, date or amount into a new fact.
    left, right = text[: span.start], text[span.end :]
    if (left and left[-1].isalnum() and span.quote[0].isalnum()) or (
        right and right[0].isalnum() and span.quote[-1].isalnum()
    ):
        return False
    if span.quote[0].isdigit() and re.search(r"\d[.,/]", left):
        return False
    return not (span.quote[-1].isdigit() and re.match(r"[.,/]\d", right))


def literal(field: Name, text: str, year: int | None) -> Value | None:
    raw = text.strip()
    s = " ".join(raw.casefold().split())
    if field in TERMS:
        return next((key for key, phrases in TERMS[field].items() if s in phrases), None)
    if field in ("deadline", "deadline_type"):
        prefix = re.match(DATE_PREFIX, s)
        if field == "deadline_type":
            if prefix[1]:
                return "BEFORE" if prefix[1] in ("before", "strictly before", "avant le") else "BY"
            return None
        rest = s[prefix.end() :]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", rest):
            return date.fromisoformat(rest)
        parts = re.fullmatch(r"(\d{1,2}) ([a-zéû]+)(?: (\d{4}))?", rest)
        if parts and parts[2] in MONTHS and (parts[3] or year):
            return date(int(parts[3] or year), MONTHS[parts[2]], int(parts[1]))
        return None
    if field == "quantity":
        if re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:[ ,][0-9]{3})+", s):
            return int(s.replace(",", "").replace(" ", ""))
    elif field in ("max_unit_price", "budget_amount"):
        if re.fullmatch(r"[0-9]{1,12}(?:[.,][0-9]{1,2})?", s):
            return Decimal(s.replace(",", "."))
    elif field == "currency":
        if re.fullmatch("[A-Z]{3}", raw):
            return raw
    elif field in ("customer_id", "product_id", "order_id"):
        prefix = {"customer_id": "C", "product_id": "BOX", "order_id": "CMD"}[field]
        if re.fullmatch(prefix + r"[0-9]{3}", raw.upper()):
            return raw.upper()
    elif field in ("company_name", "destination", "product_description"):
        return raw
    # A buyer message cannot supply our proposed selling price.
    return None


def agrees(claim: Claim, value: Value) -> bool:
    if claim.value is None:
        return True
    if isinstance(value, date):
        return claim.value == value.isoformat()
    if isinstance(value, Decimal):
        return (
            isinstance(claim.value, str)
            and re.fullmatch(r"\d+(?:\.\d{1,2})?", claim.value) is not None
            and Decimal(claim.value) == value
        )
    return type(value) is type(claim.value) and claim.value == value


def review(
    source: Source,
    claims: tuple[Claim, ...],
    *,
    lookups: tuple[LookupResult, ...] = (),
    buyer_id: str | None = None,
    corrections: tuple[ManagerCorrection, ...] = (),
    year_context: Source | None = None,
) -> RunResult:
    """Only claims come from the extractor. All keyword inputs belong to the application."""
    if source.kind != "MESSAGE":
        raise ValueError("Expected original message")
    year = None
    context = None
    if year_context:
        if (
            year_context.kind != "DATE_CONTEXT"
            or year_context.source_id == source.source_id
            or not re.fullmatch(r"[1-9]\d{3}", year_context.text)
        ):
            raise ValueError("Provide only an explicit delivery year as context")
        year = int(year_context.text)
        context = Span(source_id=year_context.source_id, start=0, end=4, quote=year_context.text)
    records = {item.reference: item for item in lookups}
    edits = {edit.field: edit for edit in corrections}
    if len(records) != len(lookups) or len(edits) != len(corrections):
        raise ValueError("Duplicate lookup or manager correction")
    if "customer_id" in edits and edits["customer_id"].value != buyer_id:
        buyer_id = None
    options = defaultdict(list)
    questions = {}
    conflicts = []
    candidates = []

    def ask(field, status, reason, spans=()):
        questions[field] = Clarification(
            field=field,
            status=status,
            reason=reason,
            evidence=spans,
            question=QUESTIONS.get(field, f"Please confirm the {field.replace('_', ' ')}."),
        )

    for claim in claims:
        field, ref = claim.field, claim.evidence
        if field in edits:
            continue
        span = ()
        basis = None
        value = None
        if isinstance(ref, LookupReference):
            record = records.get(ref)
            if record and (record.buyer_id is None or record.buyer_id == buyer_id):
                matches = [fact.value for fact in record.facts if fact.field == field]
                if len(matches) == 1:
                    value = matches[0]
            origin = "LOOKUP"
        else:
            origin = "EXPLICIT"
            if checked(ref, {source.source_id: source}):
                span = (ref,)
                left = source.text[: ref.start].casefold()
                if (
                    field == "deadline_type"
                    and ref.quote.casefold().startswith("before")
                    and re.search(r"on or\s+$", left)
                ) or (
                    field == "shipping_included"
                    and re.search(r"\b(?:not|never|don't|pas|sans)\s+$", left)
                ):
                    ask(
                        field, "AMBIGUOUS", "The surrounding words change the quoted meaning.", span
                    )
                    continue
                try:
                    value = literal(field, ref.quote, None)
                    if field == "deadline" and value is None and year:
                        value = literal(field, ref.quote, year)
                        basis = context
                except ValueError:
                    value = None
                if field == "deadline" and value is None:
                    ask(field, "AMBIGUOUS", "The date is incomplete, invalid or ambiguous.", span)
                    continue
        if value is None or not agrees(claim, value):
            ask(field, "UNSUPPORTED", UNSUPPORTED, span)
            continue
        try:
            item = CandidateField(
                field=field,
                value=value,
                origin=origin,
                evidence=ref,
                context=basis,
                status="SUPPORTED",
            )
        except ValidationError:
            ask(field, "UNSUPPORTED", UNSUPPORTED, span)
            continue
        options[field].append(item)

    for field, items in options.items():
        if len({item.value for item in items}) > 1:
            conflicts.append(Conflict(field=field, alternatives=tuple(items)))
            ask(field, "CONFLICTING", "Multiple supported values disagree.")
        elif field not in questions:
            candidates.append(next((v for v in items if v.origin == "EXPLICIT"), items[0]))
    for edit in edits.values():
        candidates.append(
            CandidateField(
                field=edit.field,
                value=edit.value,
                origin="MANAGER_CORRECTED",
                status="CORRECTED",
                evidence=edit,
            )
        )
    # Preserve the amount without converting a total or an unknown basis to a unit ceiling.
    if not any(c.field == "price_basis" and c.value == "PER_BOX" for c in candidates):
        for item in tuple(candidates):
            if item.field == "max_unit_price" and item.origin == "EXPLICIT":
                candidates.remove(item)
                if (
                    "budget_amount" not in options
                    and "budget_amount" not in edits
                    and "budget_amount" not in questions
                ):
                    candidates.append(
                        CandidateField(
                            field="budget_amount",
                            value=item.value,
                            evidence=item.evidence,
                            origin="EXPLICIT",
                            status="SUPPORTED",
                        )
                    )
                ask(
                    "max_unit_price",
                    "AMBIGUOUS",
                    "A ceiling per box needs a verified price basis.",
                    (item.evidence,),
                )
    present = {c.field for c in candidates}
    required = list(REQUIRED)
    if not present.intersection(("design_reference", "product_description")):
        required.append("product_id")
    if present.intersection(("max_unit_price", "budget_amount")):
        required.extend(("currency", "price_basis", "tax_basis"))
    for field in required:
        if field not in present and field not in questions:
            ask(field, "MISSING", "No supported value was provided.")
    return RunResult(
        run_id=uuid4(),
        candidates=tuple(candidates),
        conflicts=tuple(conflicts),
        clarifications=tuple(questions.values()),
    )
