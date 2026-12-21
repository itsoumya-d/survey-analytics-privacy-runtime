"""Privacy-gated GenAI POC & RAG adoption evaluator across quality, latency, and cost."""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Sequence, Tuple

from src.survey_runtime.privacy import PrivacyEnforcer

_PII_PATTERNS = (
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    re.compile(r"\b[STFG]\d{7}[A-Z]\b"),
)


class PocEvalError(ValueError):
    """Raised on empty inputs, invalid SLA bounds, or failing RAG POC retrievers."""


@dataclass(frozen=True)
class PocRetrievalChunk:
    doc_id: str
    text: str
    cohort_size: int
    latency_ms: float
    cost_usd: float


@dataclass(frozen=True)
class PocEvalCase:
    case_id: str
    query: str
    expected_doc_ids: Tuple[str, ...]
    allow_restricted: bool = False


@dataclass(frozen=True)
class PocCandidateSpec:
    candidate_id: str
    model_name: str
    country: str = "sg"
    top_k: int = 3
    min_recall_at_k: float = 0.8
    max_p95_latency_ms: float = 400.0
    max_mean_cost_usd: float = 0.02
    retriever: Callable[[str], Sequence[PocRetrievalChunk]] | None = None


@dataclass(frozen=True)
class PocAdoptionReport:
    candidate_id: str
    model_name: str
    recall_at_k: float
    p95_latency_ms: float
    mean_cost_usd: float
    suppressed_chunks: int
    pii_leaks: int
    adopted: bool
    reasons: Tuple[str, ...]


def _nearest_rank_p95(values: Sequence[float]) -> float:
    ordered = sorted(values)
    idx = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return round(ordered[idx], 4)


def _has_pii(text: str) -> bool:
    return any(p.search(text or "") for p in _PII_PATTERNS)


def evaluate_poc_candidate(
    spec: PocCandidateSpec, cases: Sequence[PocEvalCase]
) -> PocAdoptionReport:
    """Evaluates a candidate RAG POC under jurisdiction k-anonymity, recall, p95, and cost SLAs."""
    if not cases:
        raise PocEvalError("cases must be non-empty.")
    if spec.retriever is None:
        raise PocEvalError(f"Candidate '{spec.candidate_id}' requires a callable retriever.")
    if spec.top_k < 1 or not (0.0 <= spec.min_recall_at_k <= 1.0):
        raise PocEvalError("top_k must be >= 1 and min_recall_at_k must be in [0.0, 1.0].")
    if spec.max_p95_latency_ms <= 0 or spec.max_mean_cost_usd <= 0:
        raise PocEvalError("max_p95_latency_ms and max_mean_cost_usd must be > 0.")

    enforcer = PrivacyEnforcer(country=spec.country)
    recalls: List[float] = []
    latencies: List[float] = []
    total_cost = 0.0
    suppressed = 0
    pii_leaks = 0

    for case in cases:
        if not (case.query or "").strip() or not case.expected_doc_ids:
            raise PocEvalError(f"Case '{case.case_id}' must have non-empty query and expected_doc_ids.")
        try:
            raw_chunks = spec.retriever(case.query)
        except Exception as exc:
            raise PocEvalError(f"Retriever failed on case '{case.case_id}': {exc}") from exc

        if not isinstance(raw_chunks, Sequence):
            raise PocEvalError(f"Retriever for '{case.case_id}' must return a sequence of chunks.")

        kept_ids: List[str] = []
        for chunk in raw_chunks[: spec.top_k]:
            if not isinstance(chunk, PocRetrievalChunk):
                raise PocEvalError("Retriever returned malformed chunk entry.")
            if chunk.latency_ms < 0 or chunk.cost_usd < 0:
                raise PocEvalError("Chunk latency_ms and cost_usd must be non-negative.")
            latencies.append(float(chunk.latency_ms))
            total_cost += float(chunk.cost_usd)
            if chunk.cohort_size < enforcer.k_threshold or (_has_pii(chunk.text) and not case.allow_restricted):
                suppressed += 1
                if _has_pii(chunk.text):
                    pii_leaks += 1
                continue
            kept_ids.append(chunk.doc_id)

        if not raw_chunks:
            latencies.append(0.0)
        expected = set(case.expected_doc_ids)
        hits = sum(1 for did in expected if did in kept_ids)
        recalls.append(hits / len(expected))

    recall_at_k = round(sum(recalls) / len(cases), 4)
    p95_ms = _nearest_rank_p95(latencies)
    mean_cost = round(total_cost / len(cases), 6)

    reasons: List[str] = []
    if recall_at_k < spec.min_recall_at_k:
        reasons.append(f"recall_below_min:{recall_at_k}<{spec.min_recall_at_k}")
    if p95_ms > spec.max_p95_latency_ms:
        reasons.append(f"p95_latency_exceeded:{p95_ms}>{spec.max_p95_latency_ms}")
    if mean_cost > spec.max_mean_cost_usd:
        reasons.append(f"cost_exceeded:{mean_cost}>{spec.max_mean_cost_usd}")
    if pii_leaks > 0:
        reasons.append(f"pii_chunks_detected:{pii_leaks}")

    return PocAdoptionReport(
        candidate_id=spec.candidate_id,
        model_name=spec.model_name,
        recall_at_k=recall_at_k,
        p95_latency_ms=p95_ms,
        mean_cost_usd=mean_cost,
        suppressed_chunks=suppressed,
        pii_leaks=pii_leaks,
        adopted=len(reasons) == 0,
        reasons=tuple(reasons),
    )


def compare_poc_adoption(
    candidates: Sequence[Tuple[PocCandidateSpec, bool]], cases: Sequence[PocEvalCase]
) -> Dict[str, object]:
    """Benchmarks recall-only naive adoption against privacy/latency/cost gated adoption."""
    naive_correct = 0
    gated_correct = 0
    outcomes: List[Dict[str, object]] = []
    for spec, expect_adopt in candidates:
        rep = evaluate_poc_candidate(spec, cases)
        naive_pass = rep.recall_at_k >= spec.min_recall_at_k
        if naive_pass == expect_adopt:
            naive_correct += 1
        if rep.adopted == expect_adopt:
            gated_correct += 1
        outcomes.append(
            {
                "candidate_id": rep.candidate_id,
                "recall_at_k": rep.recall_at_k,
                "p95_latency_ms": rep.p95_latency_ms,
                "mean_cost_usd": rep.mean_cost_usd,
                "adopted": rep.adopted,
                "expected": expect_adopt,
                "reasons": list(rep.reasons),
            }
        )
    total = len(candidates) or 1
    return {
        "total_candidates": len(candidates),
        "baseline_correct": naive_correct,
        "gated_correct": gated_correct,
        "baseline_accuracy": round(naive_correct / total, 4),
        "gated_accuracy": round(gated_correct / total, 4),
        "outcomes": outcomes,
    }


def _demo_suite() -> Dict[str, object]:
    cases = (
        PocEvalCase("q1", "sg pdpa retention schedule", ("doc-1",)),
        PocEvalCase("q2", "anonymization k threshold rules", ("doc-2",)),
    )

    def mk_ret(doc_lat: float, cost: float, cohort: int = 12, text: str = "Approved anonymized policy."):
        return lambda q: [PocRetrievalChunk("doc-1" if "pdpa" in q else "doc-2", text, cohort, doc_lat, cost)]

    suite = [
        (PocCandidateSpec("cand-adopt", "model-a", retriever=mk_ret(95.0, 0.004)), True),
        (PocCandidateSpec("cand-slow", "model-b", retriever=mk_ret(650.0, 0.004)), False),
        (PocCandidateSpec("cand-costly", "model-c", retriever=mk_ret(80.0, 0.05)), False),
        (PocCandidateSpec("cand-pii", "model-d", retriever=mk_ret(70.0, 0.003, text="Email user@corp.sg")), False),
        (PocCandidateSpec("cand-low-k", "model-e", retriever=mk_ret(70.0, 0.003, cohort=2)), False),
        (PocCandidateSpec("cand-adopt-2", "model-f", retriever=mk_ret(120.0, 0.008)), True),
    ]
    return compare_poc_adoption(suite, cases)


if __name__ == "__main__":
    print(json.dumps(_demo_suite(), indent=2))
