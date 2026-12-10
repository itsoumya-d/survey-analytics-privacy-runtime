"""Tests for verify-and-repair loop, rubric scoring, JSONL ledger, and human escalation."""

import json
import pytest

from src.survey_runtime import (
    load_rubric,
    run_verify_repair_benchmark,
    verify_and_repair_batch,
    verify_and_repair_loop,
    verify_cohort_output,
)


def test_mechanical_broken_fixture_repairs_and_passes(tmp_path):
    """Broken format/missing-field/out-of-range fixture scores <85, repairs in round 1, passes."""
    broken = {"demographics": {" dept ": " Eng "}, "respondent_count": 7, "is_anonymized": False, "average_scores": {"engagement": 5.75, "autonomy": 4.1234}, "country": " GB "}
    ledger = tmp_path / "ledger.jsonl"
    res = verify_and_repair_loop(broken, ledger)
    assert res.initial_score < 85 and res.final_score == 100 and res.passed is True and res.rounds_run == 1
    assert res.record["country"] == "gb" and res.record["average_scores"] == {"engagement": 5.0, "autonomy": 4.12}
    lines = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 1 and lines[0]["score_before"] == res.initial_score and lines[0]["passed"] is True


def test_non_mechanical_fault_reported_for_human_and_not_guessed(tmp_path):
    """Sub-k non-anonymized cohort (count=3 < UK/US k=5) is escalated for human review untouched."""
    sub_k = {"demographics": {"dept": "Risk"}, "respondent_count": 3, "is_anonymized": False, "average_scores": {"engagement": 4.0}, "redaction_reason": "", "country": "gb"}
    res = verify_and_repair_loop(sub_k, tmp_path / "ledger.jsonl")
    assert res.passed is False and res.final_score == 75 and len(res.human_review_required) == 1
    assert "k_anonymity_integrity" in res.human_review_required[0] and res.record["respondent_count"] == 3


def test_empty_batch_and_blank_record_rejected(tmp_path):
    """Empty batch or empty record raises ValueError explicitly."""
    with pytest.raises(ValueError, match="records"):
        verify_and_repair_batch([], tmp_path / "ledger.jsonl")
    with pytest.raises(ValueError, match="non-empty dict"):
        verify_cohort_output({})


def test_malformed_rubric_weights_and_non_numeric_scores_fail_loudly(tmp_path):
    """Invalid rubric weight sums or non-finite average_scores raise ValueError."""
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"pass_threshold": 85, "checks": [{"id": "a", "weight": 50}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="sum to 100"):
        load_rubric(bad)
    with pytest.raises(ValueError, match="Non-numeric or non-finite"):
        verify_cohort_output({"demographics": {"d": "x"}, "respondent_count": 6, "is_anonymized": False, "average_scores": {"e": float("nan")}, "redaction_reason": "", "country": "gb"})


def test_max_rounds_boundary_never_exceeds_three_and_ledger_lines_match(tmp_path):
    """Boundary: max_rounds allowed only in 1..3; stepped 3-round repair writes 3 JSONL lines."""
    with pytest.raises(ValueError, match="between 1 and 3"):
        verify_and_repair_loop({"demographics": {"d": "x"}, "respondent_count": 6, "is_anonymized": False, "country": "gb"}, tmp_path / "x.jsonl", max_rounds=4)
    broken = {"demographics": {" d ": " x "}, "respondent_count": 6, "is_anonymized": False, "average_scores": {"e": 6.0}, "country": " GB "}
    step = {"n": 0}

    def stepped_repair(rec, _rub):
        step["n"] += 1
        out = dict(rec)
        if step["n"] == 1:
            return {**out, "country": "gb"}, ["country"]
        if step["n"] == 2:
            return {**out, "redaction_reason": "", "demographics": {"d": "x"}}, ["redaction_reason", "demographics"]
        return {**out, "average_scores": {"e": 5.0}}, ["average_scores"]

    ledger = tmp_path / "stepped.jsonl"
    res = verify_and_repair_loop(broken, ledger, max_rounds=3, repair_fn=stepped_repair)
    assert res.rounds_run == 3 and res.passed is True and len(ledger.read_text(encoding="utf-8").splitlines()) == 3


def test_missing_rubric_file_raises_clear_error(tmp_path):
    """Missing rubric file fails cleanly with FileNotFoundError."""
    with pytest.raises(FileNotFoundError, match="Rubric file not found"):
        load_rubric(tmp_path / "missing.json")


def test_invariant_row_conservation_and_idempotent_rerun(tmp_path):
    """Invariant: rows_in == rows_out + rows_rejected across repeated runs and benchmark."""
    records = [
        {"demographics": {"dept": "Eng"}, "respondent_count": 6, "is_anonymized": False, "average_scores": {"e": 5.5}, "country": " GB "},
        {"demographics": {"dept": "HR"}, "respondent_count": 2, "is_anonymized": False, "average_scores": {"e": 4.0}, "redaction_reason": "", "country": "gb"},
    ]
    s1 = verify_and_repair_batch(records, tmp_path / "l1.jsonl")
    s2 = verify_and_repair_batch(records, tmp_path / "l2.jsonl")
    bench = run_verify_repair_benchmark()
    assert s1.rows_in == s1.rows_out + s1.rows_rejected == 2 and (s2.rows_out, s2.rows_rejected) == (s1.rows_out, s1.rows_rejected)
    assert bench.rows_in == 10 and bench.rows_out == 7 and bench.rows_rejected == 3 and bench.baseline_passed == 2
