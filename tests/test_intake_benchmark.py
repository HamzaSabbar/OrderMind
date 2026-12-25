import re
from collections import Counter

import pytest

from scripts import intake_benchmark as bench
from scripts import intake_score as scoring


def test_inventory_and_separation():
    rows, payloads = bench.inventory()
    assert Counter(r[1] for r in rows) == {"email": 40, "json": 30, "pdf": 30, "text": 8}
    assert Counter(r[2] for r in rows) == {
        "dev": 32,
        "held": 7,
        "excluded": 1,
        "control": 30,
        "deferred": 30,
        "challenge": 8,
    }
    for column in (lambda row: row[4], lambda row: re.search(r"\bC\d{3}\b", payloads[row[0]])[0]):
        dev = {column(row) for row in rows if row[2] == "dev"}
        assert dev.isdisjoint(column(row) for row in rows if row[2] == "held")
    inputs = bench.prepare()
    assert len(inputs) == 77
    assert set(bench.EXERCISE) <= {r[0] for r in rows if r[2] in ("dev", "challenge")}
    for item in inputs:
        assert set(item) == {"case_id", "input"}
        value = item["input"]
        if isinstance(value, dict):
            assert set(value) == set(bench.FIELDS)
        else:
            assert "Subject:" not in value and "history_id" not in value


def test_frozen_run(tmp_path):
    inputs = bench.prepare()
    file = tmp_path / "run"
    bench.freeze(file, inputs, map(bench.predict, inputs))
    checksum = bench.digest(file.read_bytes())
    report = scoring.score(file, checksum, inputs)
    assert "control | 259/259 | 30/30" in report
    assert "held | 60/60 | 3/7" in report
    assert "fr-challenge | 14/33" in report
    with pytest.raises(FileExistsError):
        bench.freeze(file, inputs, [])
    file.write_bytes(file.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="SHA256"):
        scoring.score(file, checksum, inputs)


@pytest.mark.parametrize("change", ["duplicate", "missing", "extra", "different_inputs"])
def test_fail_before_labels(tmp_path, monkeypatch, change):
    inputs = bench.prepare()
    file = tmp_path / "run"
    rows = list(map(bench.predict, inputs))
    if change == "duplicate":
        rows[-1] = rows[0]
    elif change == "missing":
        rows.pop()
    elif change == "extra":
        rows.append(rows[0])
    bench.freeze(file, inputs, rows)
    if change == "different_inputs":
        inputs.reverse()
    monkeypatch.setattr(scoring, "references", lambda: pytest.fail("premature answer access"))
    with pytest.raises(ValueError):
        scoring.score(file, bench.digest(file.read_bytes()), inputs)


def test_abstention_and_resolution():
    gold = scoring.references()
    assert not scoring.equal(False, 0)
    assert gold["CMD021"]["extraction"]["currency"] is None
    ref = gold["CMD001"]
    candidate = {"extraction": dict(ref["extraction"]), "clarify": []}
    counts, _ = scoring.measure(candidate, ref)
    assert counts["repeat"] == 1 and not counts["attempt"]
    candidate.update(history_id=ref["history_id"], resolved_product_id=ref["resolved_product_id"])
    counts, _ = scoring.measure(candidate, ref)
    assert counts["resolved"] == 1
    candidate["extraction"].update(product_id="BOX001", quantity=None)
    counts, _ = scoring.measure(candidate, ref)
    assert counts["unsupported"] == 1 and counts["correct"] == counts["explicit"] - 1


def test_prepare_preserves_timings(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "LOCAL", tmp_path)
    monkeypatch.setattr("sys.argv", ["benchmark", "prepare"])
    bench.main()
    sheet = tmp_path / "timings.csv"
    assert len(sheet.read_text().splitlines()) == 15
    sheet.write_text("measured")
    bench.main()
    assert sheet.read_text() == "measured"
