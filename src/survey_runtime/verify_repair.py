"""Verify-and-repair loop with declarative rubric scoring, bounded repairs, and JSONL ledger."""

from __future__ import annotations

import copy
import json
import math
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_DEFAULT_RUBRIC_PATH = Path(__file__).resolve().parents[2] / "data" / "rubric.json"
_REQUIRED_KEYS = ("demographics", "respondent_count", "is_anonymized", "average_scores", "redaction_reason", "country")


@dataclass(frozen=True)
class VerifyReport:
    score: int
    passed: bool
    passed_checks: tuple[str, ...]
    mechanical_failures: tuple[str, ...]
    human_review_required: tuple[str, ...]


@dataclass(frozen=True)
class RepairLedgerEntry:
    round: int
    record_index: int
    score_before: int
    score_after: int
    repaired_fields: tuple[str, ...]
    human_review_required: tuple[str, ...]
    passed: bool


@dataclass(frozen=True)
class LoopResult:
    record: dict[str, Any]
    initial_score: int
    final_score: int
    passed: bool
    rounds_run: int
    human_review_required: tuple[str, ...]


@dataclass(frozen=True)
class BatchVerifyRepairSummary:
    rows_in: int
    rows_out: int
    rows_rejected: int
    baseline_passed: int
    repaired_passed: int
    human_escalated: int
    runtime_ms: float
    ledger_path: str


def load_rubric(rubric_path: Path | None = None) -> dict[str, Any]:
    """Loads and validates the 0-100 rubric data file."""
    path = Path(rubric_path) if rubric_path is not None else _DEFAULT_RUBRIC_PATH
    if not path.exists():
        raise FileNotFoundError(f"Rubric file not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Malformed rubric JSON in {path}: {exc}") from exc
    checks = data.get("checks")
    if not isinstance(checks, list) or not checks:
        raise ValueError("Rubric must define a non-empty checks list")
    total_weight = sum(int(c["weight"]) for c in checks)
    if total_weight != 100:
        raise ValueError(f"Rubric check weights must sum to 100, got {total_weight}")
    threshold = int(data.get("pass_threshold", 85))
    if not 0 < threshold <= 100:
        raise ValueError(f"pass_threshold must be in (0, 100], got {threshold}")
    return data


def _validate_scores(scores: Any) -> dict[str, float]:
    if scores is None:
        return {}
    if not isinstance(scores, dict):
        raise ValueError("average_scores must be a dict")
    cleaned: dict[str, float] = {}
    for k, v in scores.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            raise ValueError(f"Non-numeric or non-finite score for '{k}': {v!r}")
        cleaned[str(k)] = float(v)
    return cleaned


def verify_cohort_output(record: dict[str, Any], rubric: dict[str, Any] | None = None) -> VerifyReport:
    """Scores one cohort output from 0 to 100 against the declarative rubric."""
    if not isinstance(record, dict) or not record:
        raise ValueError("record must be a non-empty dict")
    rub = rubric if rubric is not None else load_rubric()
    smin, smax, k_min = float(rub.get("score_min", 1.0)), float(rub.get("score_max", 5.0)), int(rub.get("k_minimum", 5))
    scores = _validate_scores(record.get("average_scores", {}))
    cnt, demo, is_anon = record.get("respondent_count"), record.get("demographics"), record.get("is_anonymized")
    if cnt is None or isinstance(cnt, bool) or not isinstance(cnt, int):
        raise ValueError(f"respondent_count must be an integer, got {cnt!r}")
    if not isinstance(demo, dict) or not isinstance(is_anon, bool):
        raise ValueError("demographics must be dict and is_anonymized must be bool")
    country = record.get("country")
    outcomes = {
        "country_format": isinstance(country, str) and bool(country) and country == country.strip().lower(),
        "missing_fields": all(k in record and record[k] is not None for k in _REQUIRED_KEYS),
        "score_bounds_and_precision": all(smin <= v <= smax and round(v, 2) == v for v in scores.values()),
        "demographics_format": bool(demo) and all(
            isinstance(k, str) and isinstance(v, str) and k == k.strip() and v == v.strip() and k and v
            for k, v in demo.items()
        ),
        "k_anonymity_integrity": bool(demo) and cnt >= 0 and (cnt >= k_min or is_anon),
    }
    score, passed_checks, mech_fails, human_fails = 0, [], [], []
    for chk in rub["checks"]:
        cid = str(chk["id"])
        if outcomes[cid]:
            score += int(chk["weight"])
            passed_checks.append(cid)
        elif chk.get("mechanical", False):
            mech_fails.append(cid)
        else:
            human_fails.append(f"{cid}: {chk['description']} (count={cnt}, k={k_min}, anon={is_anon})")
    return VerifyReport(
        score, score >= int(rub["pass_threshold"]) and not human_fails,
        tuple(passed_checks), tuple(mech_fails), tuple(human_fails),
    )


def repair_cohort_output(record: dict[str, Any], rubric: dict[str, Any] | None = None) -> tuple[dict[str, Any], list[str]]:
    """Fixes only mechanical issues (format, missing defaults, score bounds); leaves privacy faults untouched."""
    rub = rubric if rubric is not None else load_rubric()
    smin, smax = float(rub.get("score_min", 1.0)), float(rub.get("score_max", 5.0))
    out, repaired = copy.deepcopy(record), []
    if out.get("redaction_reason") is None:
        out["redaction_reason"] = ""
        repaired.append("redaction_reason")
    if not isinstance(out.get("country"), str) or not out["country"].strip():
        out["country"] = "base"
        repaired.append("country")
    elif out["country"] != out["country"].strip().lower():
        out["country"] = out["country"].strip().lower()
        repaired.append("country")
    if out.get("average_scores") is None:
        out["average_scores"] = {}
        repaired.append("average_scores")
    scores = _validate_scores(out.get("average_scores", {}))
    fixed_scores = {k: round(min(smax, max(smin, v)), 2) for k, v in scores.items()}
    if fixed_scores != scores:
        out["average_scores"] = fixed_scores
        repaired.append("average_scores")
    demo = out.get("demographics", {})
    if isinstance(demo, dict):
        cleaned = {str(k).strip(): str(v).strip() for k, v in demo.items() if str(k).strip() and str(v).strip()}
        if cleaned != demo:
            out["demographics"] = cleaned
            repaired.append("demographics")
    return out, sorted(set(repaired))


def verify_and_repair_loop(
    record: dict[str, Any],
    ledger_path: Path,
    max_rounds: int = 3,
    rubric: dict[str, Any] | None = None,
    record_index: int = 0,
    repair_fn: Callable[[dict[str, Any], dict[str, Any] | None], tuple[dict[str, Any], list[str]]] = repair_cohort_output,
) -> LoopResult:
    """Runs verify -> mechanical repair -> verify (up to 3 rounds), appending each round to JSONL ledger."""
    if not 1 <= max_rounds <= 3:
        raise ValueError(f"max_rounds must be between 1 and 3, got {max_rounds}")
    rub, ledger = rubric if rubric is not None else load_rubric(), Path(ledger_path)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    current = copy.deepcopy(record)
    initial = verify_cohort_output(current, rub)
    if initial.passed:
        return LoopResult(current, initial.score, initial.score, True, 0, ())
    rounds_run, report = 0, initial
    with ledger.open("a", encoding="utf-8") as fp:
        for rnd in range(1, max_rounds + 1):
            before_score = report.score
            repaired_rec, changed = repair_fn(current, rub)
            after_report = verify_cohort_output(repaired_rec, rub)
            entry = RepairLedgerEntry(
                rnd, record_index, before_score, after_report.score,
                tuple(changed), after_report.human_review_required, after_report.passed,
            )
            fp.write(json.dumps(entry.__dict__) + "\n")
            rounds_run, current, report = rnd, repaired_rec, after_report
            if report.passed or not changed:
                break
    return LoopResult(current, initial.score, report.score, report.passed, rounds_run, report.human_review_required)


def verify_and_repair_batch(
    records: Sequence[dict[str, Any]],
    ledger_path: Path,
    max_rounds: int = 3,
    rubric: dict[str, Any] | None = None,
) -> BatchVerifyRepairSummary:
    """Processes a cohort batch under invariant rows_in == rows_out + rows_rejected with timing."""
    if not records:
        raise ValueError("records must not be empty")
    rub, t0 = rubric if rubric is not None else load_rubric(), time.perf_counter()
    baseline_passed = sum(1 for r in records if verify_cohort_output(r, rub).passed)
    results = [verify_and_repair_loop(r, ledger_path, max_rounds=max_rounds, rubric=rub, record_index=i) for i, r in enumerate(records)]
    rows_out = sum(1 for r in results if r.passed)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return BatchVerifyRepairSummary(
        len(records), rows_out, len(records) - rows_out, baseline_passed, rows_out,
        sum(1 for r in results if r.human_review_required), elapsed_ms, str(ledger_path),
    )


def run_verify_repair_benchmark() -> BatchVerifyRepairSummary:
    """Runs deterministic 10-cohort verify-and-repair benchmark (7 mechanical/valid + 3 human-only faults)."""
    sample = [
        {"demographics": {"dept": "Eng"}, "respondent_count": 7, "is_anonymized": False, "average_scores": {"engagement": 4.2}, "redaction_reason": "", "country": "gb"},
        {"demographics": {"dept": "Ops"}, "respondent_count": 3, "is_anonymized": True, "average_scores": {}, "redaction_reason": "below k=5", "country": "gb"},
        {"demographics": {" dept ": " Sales "}, "respondent_count": 8, "is_anonymized": False, "average_scores": {"engagement": 5.6}, "country": " GB "},
        {"demographics": {"dept": "Data"}, "respondent_count": 6, "is_anonymized": False, "average_scores": {"autonomy": 0.4}, "redaction_reason": None, "country": "US"},
        {"demographics": {"dept": "Product"}, "respondent_count": 9, "is_anonymized": False, "average_scores": {"engagement": 4.1234}, "country": " nl "},
        {"demographics": {"dept": "Finance"}, "respondent_count": 12, "is_anonymized": False, "average_scores": {"safety": 6.1}, "country": "  AU"},
        {"demographics": {" dept ": "Legal"}, "respondent_count": 6, "is_anonymized": False, "average_scores": {"engagement": 3.5}, "redaction_reason": "", "country": " IE "},
        {"demographics": {"dept": "HR"}, "respondent_count": 3, "is_anonymized": False, "average_scores": {"engagement": 4.0}, "redaction_reason": "", "country": "gb"},
        {"demographics": {}, "respondent_count": 6, "is_anonymized": False, "average_scores": {"engagement": 4.0}, "redaction_reason": "", "country": "gb"},
        {"demographics": {"dept": "Risk"}, "respondent_count": -2, "is_anonymized": False, "average_scores": {}, "redaction_reason": "", "country": "gb"},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        return verify_and_repair_batch(sample, Path(tmp) / "ledger.jsonl")
