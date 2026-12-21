import json
import subprocess
import sys
from pathlib import Path

import pytest

from src.survey_runtime.poc_rag_gate import (
    PocCandidateSpec,
    PocEvalCase,
    PocEvalError,
    PocRetrievalChunk,
    compare_poc_adoption,
    evaluate_poc_candidate,
)

CASES = (
    PocEvalCase("c1", "sg pdpa breach timeline", ("doc-a",)),
    PocEvalCase("c2", "cohort suppression threshold", ("doc-b",)),
)


def _ok_retriever(q: str):
    did = "doc-a" if "pdpa" in q else "doc-b"
    return [PocRetrievalChunk(did, "Clean compliance clause.", cohort_size=12, latency_ms=110.0, cost_usd=0.005)]


def test_normal_poc_candidate_adopted():
    spec = PocCandidateSpec("poc-pass", "compact-v1", country="sg", retriever=_ok_retriever)
    rep = evaluate_poc_candidate(spec, CASES)
    assert rep.adopted is True
    assert rep.recall_at_k == 1.0
    assert rep.pii_leaks == 0
    assert rep.suppressed_chunks == 0


def test_empty_input_rejected():
    spec = PocCandidateSpec("poc-empty", "compact-v1", retriever=_ok_retriever)
    with pytest.raises(PocEvalError, match="non-empty"):
        evaluate_poc_candidate(spec, ())


def test_malformed_input_and_negative_bounds_rejected():
    bad_spec = PocCandidateSpec("poc-bad", "compact-v1", max_p95_latency_ms=-10.0, retriever=_ok_retriever)
    with pytest.raises(PocEvalError, match="must be > 0"):
        evaluate_poc_candidate(bad_spec, CASES)

    malformed_ret = PocCandidateSpec("poc-mal", "compact-v1", retriever=lambda _: [{"bad": 1}])  # type: ignore[list-item]
    with pytest.raises(PocEvalError, match="malformed chunk"):
        evaluate_poc_candidate(malformed_ret, CASES)


def test_boundary_p95_latency_and_small_cohort_rejection():
    slow = PocCandidateSpec(
        "poc-slow",
        "slow-v1",
        max_p95_latency_ms=200.0,
        retriever=lambda q: [PocRetrievalChunk("doc-a" if "pdpa" in q else "doc-b", "ok", 10, 200.1, 0.004)],
    )
    rep = evaluate_poc_candidate(slow, CASES)
    assert rep.adopted is False
    assert any(r.startswith("p95_latency_exceeded:") for r in rep.reasons)

    small_cohort = PocCandidateSpec(
        "poc-k",
        "small-k",
        country="sg",
        retriever=lambda q: [PocRetrievalChunk("doc-a" if "pdpa" in q else "doc-b", "ok", 2, 50.0, 0.002)],
    )
    rep_k = evaluate_poc_candidate(small_cohort, CASES)
    assert rep_k.adopted is False
    assert rep_k.suppressed_chunks == 2
    assert rep_k.recall_at_k == 0.0


def test_retriever_dependency_failure_raises_clear_error():
    def broken(_: str):
        raise TimeoutError("upstream vector store timed out")

    spec = PocCandidateSpec("poc-fail", "broken", retriever=broken)
    with pytest.raises(PocEvalError, match="upstream vector store timed out"):
        evaluate_poc_candidate(spec, CASES)


def test_privacy_invariant_and_baseline_comparison():
    pii_spec = PocCandidateSpec(
        "poc-pii",
        "leaky",
        retriever=lambda q: [PocRetrievalChunk("doc-a", "Contact owner@example.com for key", 20, 40.0, 0.001)],
    )
    rep = evaluate_poc_candidate(pii_spec, CASES)
    assert rep.adopted is False
    assert rep.pii_leaks == 2
    assert rep.recall_at_k == 0.0

    suite = [
        (PocCandidateSpec("c1", "m1", retriever=_ok_retriever), True),
        (pii_spec, False),
        (
            PocCandidateSpec(
                "c3",
                "m3",
                retriever=lambda q: [PocRetrievalChunk("doc-a" if "pdpa" in q else "doc-b", "ok", 12, 500.0, 0.004)],
            ),
            False,
        ),
    ]
    cmp_res = compare_poc_adoption(suite, CASES)
    assert cmp_res["gated_accuracy"] == 1.0
    assert cmp_res["gated_correct"] > cmp_res["baseline_correct"]

    proc = subprocess.run(
        [sys.executable, "-m", "src.survey_runtime.poc_rag_gate"],
        cwd=str(Path(__file__).resolve().parents[1]),
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["gated_accuracy"] == 1.0
