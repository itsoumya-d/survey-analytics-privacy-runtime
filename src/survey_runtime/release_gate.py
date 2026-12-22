"""Release gate for AI-assisted workflow and integration changes.

Evaluates 7 controls (correctness, unsafe code, secrets, privacy k-anonymity,
PII leaks, diff/dependency budget, docs/rollback readiness) with source clauses
and actionable next steps before allowing a change candidate to ship.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from src.survey_runtime.privacy import PrivacyEnforcer

_UNSAFE_CODE_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("eval()", re.compile(r"\beval\s*\(")),
    ("exec()", re.compile(r"\bexec\s*\(")),
    ("pickle.loads()", re.compile(r"\bpickle\.loads?\s*\(")),
    ("subprocess(shell=True)", re.compile(r"subprocess\.[A-Za-z_]+\([^)]*shell\s*=\s*True")),
    ("yaml.load() without SafeLoader", re.compile(r"\byaml\.load\s*\((?![^)]*SafeLoader)")),
)
_SECRET_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("Bearer token", re.compile(r"Bearer\s+[A-Za-z0-9._\-]{20,}")),
    ("Hardcoded password", re.compile(r"(?i)\bpassword\s*=\s*['\"][^'\"]{4,}['\"]")),
)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
_ID_RE = re.compile(r"\b(?:\d{3}-\d{2}-\d{4}|[STFG]\d{7}[A-Z])\b")
_ALLOWED_EMAIL_DOMAINS = frozenset({"example.com", "example.org", "example.net"})


class ReleaseGateError(ValueError):
    """Raised on malformed release inputs, invalid country packs, or failing test runners."""


@dataclass(frozen=True)
class ReleaseCheckResult:
    check_id: str
    passed: bool
    severity: str
    detail: str
    source_clause: str
    next_step: str


@dataclass(frozen=True)
class ReleaseCandidate:
    change_id: str
    summary: str
    country: str = "gb"
    cohort_count: int = 10
    diff_lines: int = 0
    added_dependencies: Tuple[str, ...] = ()
    changed_files: Tuple[str, ...] = ()
    patch_text: str = ""
    has_tests: bool = True
    has_docs: bool = True
    has_rollback_note: bool = True


@dataclass(frozen=True)
class ReleasePolicy:
    max_diff_lines: int = 400
    max_added_deps: int = 0
    min_cohort_k: Optional[int] = None
    require_tests: bool = True
    require_docs: bool = True
    require_rollback_note: bool = True


@dataclass(frozen=True)
class ReleaseVerdict:
    change_id: str
    country: str
    verdict: str
    passed_controls: int
    total_controls: int
    checks: Tuple[ReleaseCheckResult, ...]
    evidence_summary: str


def _validate_inputs(c: ReleaseCandidate, p: ReleasePolicy) -> None:
    if not isinstance(c, ReleaseCandidate) or not isinstance(p, ReleasePolicy):
        raise ReleaseGateError("Expected ReleaseCandidate and ReleasePolicy instances.")
    if not (c.change_id or "").strip() or not (c.summary or "").strip():
        raise ReleaseGateError("change_id and summary must be non-empty.")
    if c.diff_lines < 0 or c.cohort_count < 0:
        raise ReleaseGateError("diff_lines and cohort_count must be >= 0.")
    if p.max_diff_lines < 1 or p.max_added_deps < 0 or (p.min_cohort_k is not None and p.min_cohort_k < 1):
        raise ReleaseGateError("Invalid policy bounds: max_diff_lines >= 1, max_added_deps >= 0, min_cohort_k >= 1.")


def _find_pii_hits(text: str) -> List[str]:
    hits = {f"email@{m.group(1).lower()}" for m in _EMAIL_RE.finditer(text) if m.group(1).lower() not in _ALLOWED_EMAIL_DOMAINS}
    if _ID_RE.search(text):
        hits.add("national_id_pattern")
    return sorted(hits)


def _chk(check_id: str, passed: bool, severity: str, ok_msg: str, fail_msg: str, clause: str, step: str) -> ReleaseCheckResult:
    return ReleaseCheckResult(check_id, passed, severity, ok_msg if passed else fail_msg, clause, "" if passed else step)


def evaluate_release_candidate(
    candidate: ReleaseCandidate,
    policy: ReleasePolicy = ReleasePolicy(),
    test_runner: Optional[Callable[[ReleaseCandidate], bool]] = None,
) -> ReleaseVerdict:
    """Evaluate one AI-assisted workflow or integration change across 7 release controls."""
    _validate_inputs(candidate, policy)
    try:
        enforcer = PrivacyEnforcer(country=candidate.country)
    except Exception as exc:
        raise ReleaseGateError(f"Unknown or invalid country pack '{candidate.country}': {exc}") from exc

    runner_ok = True
    if test_runner is not None:
        try:
            runner_ok = bool(test_runner(candidate))
        except Exception as exc:
            raise ReleaseGateError(f"Test runner failed for '{candidate.change_id}': {exc}") from exc

    unsafe = [label for label, pat in _UNSAFE_CODE_PATTERNS if pat.search(candidate.patch_text)]
    secrets = [label for label, pat in _SECRET_PATTERNS if pat.search(candidate.patch_text)]
    pii = _find_pii_hits(candidate.patch_text)
    req_k = max(enforcer.k_threshold, policy.min_cohort_k or 0)
    cc = enforcer.country.upper()
    tests_ok = (not policy.require_tests or candidate.has_tests) and runner_ok
    maint_ok = candidate.diff_lines <= policy.max_diff_lines and len(candidate.added_dependencies) <= policy.max_added_deps
    docs_ok = (not policy.require_docs or candidate.has_docs) and (not policy.require_rollback_note or candidate.has_rollback_note)

    checks = (
        _chk("correctness_tests", tests_ok, "gate", "Tests present and passed", "Missing tests or runner returned False",
             "release-gate:correctness-tests", "Add named unit tests and confirm the test runner returns True."),
        _chk("security_unsafe_code", not unsafe, "blocker", "No unsafe execution patterns", f"Unsafe pattern(s): {', '.join(unsafe)}",
             "release-gate:owasp-injection-safety", "Replace dynamic execution or shell=True with safe typed helpers."),
        _chk("security_secret_leak", not secrets, "blocker", "No hardcoded credentials detected", f"Secret pattern(s): {', '.join(secrets)}",
             "release-gate:secret-hygiene", "Remove hardcoded credentials and read secrets from the environment."),
        _chk("privacy_k_anonymity", candidate.cohort_count >= req_k, "blocker",
             f"cohort_count={candidate.cohort_count} meets k={req_k} ({cc})",
             f"cohort_count={candidate.cohort_count} below k={req_k} ({cc})",
             f"packs/{enforcer.country}/rules.json:k_anonymity", f"Suppress or aggregate cohorts below k={req_k} before release."),
        _chk("privacy_pii_leak", not pii, "blocker", "No non-placeholder PII detected", f"PII hit(s): {', '.join(pii)}",
             "release-gate:pii-minimization", "Mask personal identifiers or replace fixtures with @example.com values."),
        _chk("maintainability_diff_budget", maint_ok, "gate",
             f"diff_lines={candidate.diff_lines}/{policy.max_diff_lines}, added_deps={len(candidate.added_dependencies)}/{policy.max_added_deps}",
             f"diff_lines={candidate.diff_lines}/{policy.max_diff_lines}, added_deps={len(candidate.added_dependencies)}/{policy.max_added_deps}",
             "release-gate:maintainability-budget", "Split oversized changes or justify/remove unapproved dependencies."),
        _chk("release_readiness_docs_rollback", docs_ok, "gate", "Docs and rollback note present", "Missing README/docs update or rollback note",
             "release-gate:operational-readiness", "Document behavior, limits, and rollback steps before release."),
    )
    verdict = "BLOCK" if any(not x.passed and x.severity == "blocker" for x in checks) else ("FIX_REQUIRED" if any(not x.passed for x in checks) else "RELEASE")
    passed = sum(1 for x in checks if x.passed)
    failed = [x.check_id for x in checks if not x.passed]
    summary = f"{verdict}: {passed}/{len(checks)} controls passed" + (f"; failed={','.join(failed)}" if failed else "")
    return ReleaseVerdict(candidate.change_id, enforcer.country, verdict, passed, len(checks), checks, summary)


def evaluate_release_batch(
    candidates: Sequence[ReleaseCandidate],
    policy: ReleasePolicy = ReleasePolicy(),
    report_path: Optional[Path] = None,
) -> Dict[str, object]:
    """Evaluate a batch of candidates and optionally write a human-readable JSON report."""
    if not candidates:
        raise ReleaseGateError("candidates must be non-empty.")
    verdicts = [evaluate_release_candidate(c, policy=policy) for c in candidates]
    counts = {"RELEASE": 0, "FIX_REQUIRED": 0, "BLOCK": 0}
    for v in verdicts:
        counts[v.verdict] += 1
    payload: Dict[str, object] = {"total": len(verdicts), "counts": counts, "verdicts": [asdict(v) for v in verdicts]}
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def run_release_gate_benchmark() -> Dict[str, object]:
    """Compare a naive tests-only approval baseline against the 7-control release gate."""
    suite: Tuple[Tuple[ReleaseCandidate, str], ...] = (
        (ReleaseCandidate("c01", "Clean retry helper", "gb", 10, 80), "RELEASE"),
        (ReleaseCandidate("c02", "Clean DE cohort summary", "de", 3, 120), "RELEASE"),
        (ReleaseCandidate("c03", "Clean NL batch export", "nl", 10, 210, patch_text='owner = "ops@example.org"'), "RELEASE"),
        (ReleaseCandidate("c04", "Missing unit tests", "gb", 8, 90, has_tests=False), "FIX_REQUIRED"),
        (ReleaseCandidate("c05", "Eval injection risk", "gb", 8, 60, patch_text="eval(raw_expr)"), "BLOCK"),
        (ReleaseCandidate("c06", "Leaked AWS key", "gb", 8, 45, patch_text='k = "AKIA1234567890ABCDEF"'), "BLOCK"),
        (ReleaseCandidate("c07", "Sub-k NL cohort leak", "nl", 4, 70), "BLOCK"),
        (ReleaseCandidate("c08", "Customer email in patch", "gb", 10, 40, patch_text='to = "user@client.co.uk"'), "BLOCK"),
        (ReleaseCandidate("c09", "Oversized diff + dep", "gb", 10, 520, added_dependencies=("extra-pkg",)), "FIX_REQUIRED"),
        (ReleaseCandidate("c10", "Missing rollback note", "gb", 10, 100, has_rollback_note=False), "FIX_REQUIRED"),
    )
    base_ok, gate_ok, rows = 0, 0, []
    for cand, expected in suite:
        verdict = evaluate_release_candidate(cand)
        naive = "RELEASE" if cand.has_tests else "FIX_REQUIRED"
        base_ok += int(naive == expected)
        gate_ok += int(verdict.verdict == expected)
        rows.append({"change_id": cand.change_id, "expected": expected, "naive": naive, "gated": verdict.verdict, "controls": f"{verdict.passed_controls}/{verdict.total_controls}"})
    n = len(suite)
    return {"total_cases": n, "baseline_correct": base_ok, "gated_correct": gate_ok, "baseline_accuracy": round(base_ok / n, 4), "gated_accuracy": round(gate_ok / n, 4), "cases": rows}


if __name__ == "__main__":
    print(json.dumps(run_release_gate_benchmark(), indent=2))
