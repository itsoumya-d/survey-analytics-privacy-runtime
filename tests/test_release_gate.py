"""Tests for AI-assisted workflow & integration release gate."""
from pathlib import Path
import json
import pytest

from src.survey_runtime.release_gate import (
    ReleaseCandidate,
    ReleaseGateError,
    ReleasePolicy,
    evaluate_release_batch,
    evaluate_release_candidate,
    run_release_gate_benchmark,
)


def _clean_candidate(**overrides) -> ReleaseCandidate:
    base = dict(
        change_id="chg-001",
        summary="Add structured retry handler for cohort export",
        country="gb",
        cohort_count=12,
        diff_lines=140,
        added_dependencies=(),
        changed_files=("src/survey_runtime/export.py", "tests/test_export.py"),
        patch_text="def export(rows):\n    return len(rows)\n",
        has_tests=True,
        has_docs=True,
        has_rollback_note=True,
    )
    base.update(overrides)
    return ReleaseCandidate(**base)


def test_normal_clean_candidate_releases():
    verdict = evaluate_release_candidate(_clean_candidate(), test_runner=lambda _: True)
    assert verdict.verdict == "RELEASE"
    assert verdict.passed_controls == verdict.total_controls == 7
    assert all(c.passed and c.source_clause for c in verdict.checks)


def test_empty_input_batch_and_blank_fields_rejected():
    with pytest.raises(ReleaseGateError, match="change_id"):
        evaluate_release_candidate(_clean_candidate(change_id="   "))
    with pytest.raises(ReleaseGateError, match="non-empty"):
        evaluate_release_batch([])


def test_malformed_inputs_and_negative_bounds_rejected():
    with pytest.raises(ReleaseGateError, match="diff_lines"):
        evaluate_release_candidate(_clean_candidate(diff_lines=-5))
    with pytest.raises(ReleaseGateError, match="cohort_count"):
        evaluate_release_candidate(_clean_candidate(cohort_count=-1))
    with pytest.raises(ReleaseGateError, match="max_diff_lines"):
        evaluate_release_candidate(_clean_candidate(), policy=ReleasePolicy(max_diff_lines=0))


def test_boundary_exact_k_and_exact_diff_budget():
    # gb pack k_threshold is 5; exactly 5 and exactly max_diff_lines=400 must pass.
    at_bound = _clean_candidate(cohort_count=5, diff_lines=400)
    assert evaluate_release_candidate(at_bound).verdict == "RELEASE"

    below_k = _clean_candidate(cohort_count=4, diff_lines=400)
    res_k = evaluate_release_candidate(below_k)
    assert res_k.verdict == "BLOCK"
    k_check = next(c for c in res_k.checks if c.check_id == "privacy_k_anonymity")
    assert not k_check.passed and "k=5" in k_check.detail and k_check.next_step

    over_diff = _clean_candidate(cohort_count=5, diff_lines=401)
    res_diff = evaluate_release_candidate(over_diff)
    assert res_diff.verdict == "FIX_REQUIRED"


def test_dependency_failure_test_runner_and_bad_country():
    def failing_runner(_candidate: ReleaseCandidate) -> bool:
        raise TimeoutError("pytest subprocess timed out after 30s")

    with pytest.raises(ReleaseGateError, match="Test runner failed.*timed out"):
        evaluate_release_candidate(_clean_candidate(), test_runner=failing_runner)

    with pytest.raises(ReleaseGateError, match="Unknown or invalid country pack"):
        evaluate_release_candidate(_clean_candidate(country="zz"))


def test_security_and_pii_blockers_with_actionable_reasons():
    unsafe = _clean_candidate(patch_text="result = eval(user_expr)\n")
    v_unsafe = evaluate_release_candidate(unsafe)
    assert v_unsafe.verdict == "BLOCK"
    sec = next(c for c in v_unsafe.checks if c.check_id == "security_unsafe_code")
    assert not sec.passed and sec.next_step

    secret = _clean_candidate(patch_text='AWS_KEY = "AKIA1234567890ABCDEF"\n')
    assert evaluate_release_candidate(secret).verdict == "BLOCK"

    pii = _clean_candidate(patch_text='sender = "alice@realcorp.co.uk"\n')
    assert evaluate_release_candidate(pii).verdict == "BLOCK"

    example_mail = _clean_candidate(patch_text='sender = "alice@example.com"\n')
    assert evaluate_release_candidate(example_mail).verdict == "RELEASE"


def test_property_blocker_dominates_and_evidence_file_written(tmp_path: Path):
    # Adding a missing docs/rollback failure must never downgrade BLOCK to FIX_REQUIRED.
    both_bad = _clean_candidate(
        cohort_count=2,
        patch_text="exec(payload)\n",
        has_docs=False,
        has_rollback_note=False,
    )
    verdict = evaluate_release_candidate(both_bad)
    assert verdict.verdict == "BLOCK"
    assert verdict.passed_controls < verdict.total_controls

    out = tmp_path / "release_evidence.json"
    summary = evaluate_release_batch([_clean_candidate(), both_bad], report_path=out)
    assert out.exists()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert summary["total"] == 2
    assert data["counts"] == {"RELEASE": 1, "FIX_REQUIRED": 0, "BLOCK": 1}


def test_benchmark_beats_tests_only_baseline():
    bench = run_release_gate_benchmark()
    assert bench["total_cases"] == 10
    assert bench["gated_correct"] == 10
    assert bench["baseline_correct"] < bench["gated_correct"]
