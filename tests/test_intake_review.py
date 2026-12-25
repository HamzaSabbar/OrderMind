from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.schemas.intake_review import (
    Claim,
    Fact,
    LookupReference,
    LookupResult,
    ManagerCorrection,
    RunResult,
    Source,
    Span,
)
from app.services.intake_review import review


def message(text):
    return Source(source_id="m", text=text)


def cite(src, field, quote, value=None):
    start = src.text.index(quote)
    return Claim(
        field=field,
        value=value,
        evidence=Span(source_id=src.source_id, start=start, end=start + len(quote), quote=quote),
    )


def fields(run):
    return {c.field: c for c in run.candidates}


def pending(run):
    return {q.field: q for q in run.clarifications}


def test_french_year_is_never_inferred():
    src = message("📦 Livrez avant le 19 mars à Fès.")
    phrase = "avant le 19 mars"
    claims = (cite(src, "deadline", phrase, "2027-03-19"), cite(src, "deadline_type", phrase))
    result = review(src, claims)
    assert fields(result)["deadline_type"].value == "BEFORE"
    assert fields(result)["deadline_type"].evidence.quote == phrase
    assert "deadline" not in fields(result)
    assert pending(result)["deadline"].status == "AMBIGUOUS"
    assert pending(result)["deadline"].evidence[0].quote == phrase
    context = Source(source_id="year", kind="DATE_CONTEXT", text="2027")
    updated = review(src, claims, year_context=context)
    assert fields(updated)["deadline"].value == date(2027, 3, 19)
    assert fields(updated)["deadline"].context.quote == "2027"
    assert RunResult.model_validate_json(updated.model_dump_json()) == updated
    with pytest.raises(ValueError):
        review(src, claims, year_context=message("2027"))


@pytest.mark.parametrize("phrase", ["05/06/2027", "31 février 2027", "before 29 February 2027"])
def test_unsafe_dates(phrase):
    src = message(phrase)
    assert pending(review(src, (cite(src, "deadline", phrase),)))["deadline"].status == "AMBIGUOUS"


def test_inclusive_and_cropped_before():
    src = message("on or before 19 March 2027")
    result = review(src, tuple(cite(src, k, src.text) for k in ("deadline", "deadline_type")))
    assert fields(result)["deadline_type"].value == "BY"
    assert fields(result)["deadline"].value == date(2027, 3, 19)
    assert "deadline_type" not in fields(review(src, (cite(src, "deadline_type", "before"),)))


def test_previous_design_is_only_a_reference():
    src = message("Same as last time")
    result = review(
        src, (cite(src, "design_reference", src.text), cite(src, "product_id", src.text, "BOX001"))
    )
    assert fields(result)["design_reference"].value == "PREVIOUS_ORDER"
    assert "product_id" not in fields(result)
    assert pending(result)["product_id"].status == "UNSUPPORTED"
    assert "customer_id" in pending(result)
    assert pending(result)["shipping_included"].status == "MISSING"
    assert "currency" not in fields(result)
    assert result.requires_manager_review


def test_french_terms_and_money_roundtrip():
    src = message("12 500 cartons BOX004 à Fès. Maximum 9,50 MAD par carton HT, port en sus.")
    quotes = {
        "quantity": "12 500",
        "quantity_unit": "cartons",
        "product_id": "BOX004",
        "destination": "Fès",
        "max_unit_price": "9,50",
        "currency": "MAD",
        "price_basis": "par carton",
        "tax_basis": "HT",
        "shipping_included": "port en sus",
    }
    claims = tuple(cite(src, k, v) for k, v in quotes.items())
    result = review(src, claims + (cite(src, "proposed_unit_price", "9,50"),))
    assert {k: c.value for k, c in fields(result).items()} == {
        "quantity": 12500,
        "quantity_unit": "BOX",
        "product_id": "BOX004",
        "destination": "Fès",
        "max_unit_price": Decimal("9.50"),
        "currency": "MAD",
        "price_basis": "PER_BOX",
        "tax_basis": "EXCLUDED",
        "shipping_included": False,
    }
    assert "proposed_unit_price" in pending(result)
    assert RunResult.model_validate_json(result.model_dump_json()) == result


def test_non_unit_budget_no_conversion():
    src = message("20 pallets, 500 total")
    result = review(
        src,
        (
            cite(src, "quantity_unit", "pallets"),
            cite(src, "max_unit_price", "500"),
            cite(src, "price_basis", "total"),
        ),
    )
    assert fields(result)["quantity_unit"].value == "PALLET"
    assert fields(result)["budget_amount"].value == Decimal(500)
    assert "max_unit_price" not in fields(result)
    assert "currency" in pending(result)


def test_conflict_and_explicit_manager_action():
    src = message("Cap 9 or 12 per box")
    claims = (
        cite(src, "max_unit_price", "9"),
        cite(src, "max_unit_price", "12"),
        cite(src, "price_basis", "per box"),
    )
    result = review(src, claims)
    assert len(result.conflicts[0].alternatives) == 2
    assert "max_unit_price" not in fields(result)
    assert pending(result)["max_unit_price"].status == "CONFLICTING"
    edit = ManagerCorrection(field="max_unit_price", value=Decimal(10), action_id="edit1")
    updated = review(src, claims, corrections=(edit,))
    assert fields(updated)["max_unit_price"].evidence == edit
    assert fields(updated)["max_unit_price"].origin == "MANAGER_CORRECTED"
    assert not updated.conflicts and updated.requires_manager_review


def test_evidence_outside_message_or_false_normalization():
    src = message("125 boxes. Do not include delivery.")
    for claim in (
        cite(message("999"), "quantity", "999"),
        cite(src, "quantity", "125", 999),
        cite(src, "quantity", "25"),
        cite(src, "quantity", "125", True),
        cite(Source(source_id="other", text=src.text), "quantity", "125"),
    ):
        result = review(src, (claim,))
        assert "quantity" not in fields(result)
        assert pending(result)["quantity"].status == "UNSUPPORTED"
    assert "shipping_included" not in fields(
        review(src, (cite(src, "shipping_included", "include delivery"),))
    )


def test_record_call_value_and_buyer_must_all_match():
    src = message("C001 same as last time")
    ref = LookupReference(call_id="lookup1", record_id="H001")
    lookup = LookupResult(
        reference=ref, buyer_id="C001", facts=(Fact(field="product_id", value="BOX002"),)
    )
    claim = Claim(field="product_id", value="BOX002", evidence=ref)
    result = review(src, (claim,), lookups=(lookup,), buyer_id="C001")
    assert fields(result)["product_id"].origin == "LOOKUP"
    assert fields(result)["product_id"].evidence == ref
    for buyer, bad in (
        (None, claim),
        ("C002", claim),
        ("C001", Claim(field="product_id", value="BOX001", evidence=ref)),
        (
            "C001",
            Claim(field="product_id", evidence=LookupReference(call_id="other", record_id="H001")),
        ),
        (
            "C001",
            Claim(
                field="product_id", evidence=LookupReference(call_id="lookup1", record_id="H002")
            ),
        ),
    ):
        assert "product_id" not in fields(review(src, (bad,), lookups=(lookup,), buyer_id=buyer))
    edit = ManagerCorrection(field="customer_id", value="C002", action_id="change")
    assert "product_id" not in fields(
        review(src, (claim,), lookups=(lookup,), buyer_id="C001", corrections=(edit,))
    )


def test_untrusted_claims_cannot_confirm():
    src = message("C001")
    data = cite(src, "customer_id", "C001").model_dump()
    for extra in (
        {"confidence": 1},
        {"status": "CORRECTED"},
        {"evidence": {"action_id": "fake", "field": "customer_id", "value": "C001"}},
    ):
        with pytest.raises(ValidationError):
            Claim.model_validate(data | extra)
    with pytest.raises(ValidationError):
        Fact(field="shipping_included", value=0)
    with pytest.raises(ValidationError):
        Fact(field="quantity", value=True)
    assert Claim.model_json_schema()
