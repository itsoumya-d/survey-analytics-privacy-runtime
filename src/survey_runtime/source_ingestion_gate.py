"""Multi-source clinical data lake ingestion gate with explicit unit, bounds, PII, and sink checks."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Mapping, Sequence

# Synthetic physiological metrics only (no real patient data). Units are explicit.
METRIC_SPECS: dict[str, tuple[str, float, float]] = {
    "hemoglobin": ("g/dL", 3.0, 25.0),
    "weight": ("kg", 0.5, 400.0),
    "systolic_bp": ("mmHg", 50.0, 300.0),
    "heart_rate": ("bpm", 20.0, 260.0),
    "age": ("years", 0.0, 120.0),
}

FORBIDDEN_PII_KEYS: frozenset[str] = frozenset(
    {"name", "email", "phone", "ssn", "nhs_number", "dob", "address", "mrn"}
)
_OPAQUE_REF_RE = re.compile(r"^(?:anon_[a-z0-9_-]{6,64}|[0-9a-f]{64})$", re.IGNORECASE)


class IngestionGateError(ValueError):
    """Raised on invalid batch containers or staging sink failures."""


@dataclass(frozen=True)
class IngestionReport:
    rows_in: int
    rows_accepted: int
    rows_rejected: int
    duplicates_dropped: int
    accepted_records: list[dict[str, Any]] = field(default_factory=list)
    rejection_reasons: dict[str, str] = field(default_factory=dict)
    manifest_sha256: str = ""
    sink_status: str = "skipped"


@dataclass(frozen=True)
class IngestionBenchmarkSummary:
    total_cases: int
    bad_cases: int
    baseline_refused: int
    gated_refused: int
    clean_accepted: int
    clean_total: int


def _parse_iso_utc(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.isoformat()


def _validate_record(row: Any, *, require_prefixed_id: bool) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(row, Mapping):
        return None, "MALFORMED_RECORD: expected mapping object"
    pii_hits = sorted(k for k in row.keys() if str(k).strip().lower() in FORBIDDEN_PII_KEYS)
    if pii_hits:
        return None, f"PII_FIELD_FORBIDDEN: remove {','.join(pii_hits)}"

    source_id = str(row.get("source_id") or "").strip()
    record_id = str(row.get("record_id") or "").strip()
    patient_ref = str(row.get("patient_ref") or "").strip()
    metric = str(row.get("metric") or "").strip().lower()
    unit = str(row.get("unit") or "").strip()
    value = row.get("value")
    observed_at = _parse_iso_utc(row.get("observed_at"))

    if not source_id or not record_id:
        return None, "MISSING_KEY: source_id and record_id are required"
    if not patient_ref or (require_prefixed_id and not _OPAQUE_REF_RE.match(patient_ref)):
        return None, "INVALID_PATIENT_REF: use opaque anon_<id> or 64-char sha256 hex"
    if metric not in METRIC_SPECS:
        return None, f"UNKNOWN_METRIC: '{metric}' not in {sorted(METRIC_SPECS)}"
    expected_unit, lo, hi = METRIC_SPECS[metric]
    if not unit:
        return None, f"MISSING_UNIT: metric '{metric}' requires explicit unit '{expected_unit}'"
    if unit != expected_unit:
        return None, f"UNIT_MISMATCH: metric '{metric}' expects '{expected_unit}', got '{unit}'"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None, "INVALID_VALUE: expected finite numeric value"
    fval = float(value)
    if math.isnan(fval) or math.isinf(fval):
        return None, "INVALID_VALUE: NaN/Inf not allowed"
    if fval < lo or fval > hi:
        return None, f"OUT_OF_RANGE: {metric}={fval} outside [{lo}, {hi}] {expected_unit}"
    if observed_at is None:
        return None, "INVALID_TIMESTAMP: observed_at must be timezone-aware ISO-8601"

    return {
        "source_id": source_id,
        "record_id": record_id,
        "patient_ref": patient_ref,
        "metric": metric,
        "value": fval,
        "unit": expected_unit,
        "observed_at": observed_at,
    }, None


def validate_and_stage_batch(
    records: Sequence[Any],
    *,
    sink: Callable[[list[dict[str, Any]], str], Any] | None = None,
    require_prefixed_id: bool = True,
) -> IngestionReport:
    """Validate, deduplicate, hash, and optionally stage a multi-source batch."""
    if isinstance(records, (str, bytes)) or not isinstance(records, Sequence):
        raise IngestionGateError("records must be a sequence of mapping objects")

    seen: set[tuple[str, str]] = set()
    accepted: list[dict[str, Any]] = []
    rejections: dict[str, str] = {}
    duplicates = 0

    for idx, row in enumerate(records):
        fallback_key = str(row.get("record_id") or f"row-{idx}") if isinstance(row, Mapping) else f"row-{idx}"
        clean, err = _validate_record(row, require_prefixed_id=require_prefixed_id)
        if err is not None:
            rejections[fallback_key] = err
            continue
        assert clean is not None
        dedup_key = (clean["source_id"], clean["record_id"])
        if dedup_key in seen:
            duplicates += 1
            continue
        seen.add(dedup_key)
        accepted.append(clean)

    digest = hashlib.sha256(
        json.dumps(accepted, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    sink_status = "skipped"
    if sink is not None and accepted:
        try:
            sink(accepted, digest)
        except Exception as exc:
            raise IngestionGateError(f"staging sink failed: {exc}") from exc
        sink_status = "staged"

    rows_in = len(records)
    if rows_in != len(accepted) + len(rejections) + duplicates:
        raise AssertionError("row conservation invariant violated")
    return IngestionReport(
        rows_in=rows_in,
        rows_accepted=len(accepted),
        rows_rejected=len(rejections),
        duplicates_dropped=duplicates,
        accepted_records=accepted,
        rejection_reasons=rejections,
        manifest_sha256=digest,
        sink_status=sink_status,
    )


def run_ingestion_eval_benchmark() -> IngestionBenchmarkSummary:
    """Measure wrong/unit-less values refused against a naive non-empty baseline."""
    cases: list[tuple[Any, bool]] = [
        ({"source_id": "ehr-a", "record_id": "r1", "patient_ref": "anon_a10001", "metric": "hemoglobin", "value": 13.4, "unit": "g/dL", "observed_at": "2026-12-01T10:00:00Z"}, True),
        ({"source_id": "ehr-b", "record_id": "r2", "patient_ref": "anon_b20002", "metric": "weight", "value": 72.5, "unit": "kg", "observed_at": "2026-12-01T11:00:00Z"}, True),
        ({"source_id": "lab-c", "record_id": "r3", "patient_ref": "anon_c30003", "metric": "systolic_bp", "value": 120, "unit": "mmHg", "observed_at": "2026-12-01T12:00:00+00:00"}, True),
        ({"source_id": "ehr-a", "record_id": "r4", "patient_ref": "a" * 64, "metric": "heart_rate", "value": 68, "unit": "bpm", "observed_at": "2026-12-01T13:00:00Z"}, True),
        ({"source_id": "ehr-a", "record_id": "b1", "patient_ref": "anon_a10001", "metric": "hemoglobin", "value": 13.4, "unit": "", "observed_at": "2026-12-01T10:00:00Z"}, False),
        ({"source_id": "ehr-a", "record_id": "b2", "patient_ref": "anon_a10001", "metric": "weight", "value": 160, "unit": "lb", "observed_at": "2026-12-01T10:00:00Z"}, False),
        ({"source_id": "ehr-a", "record_id": "b3", "patient_ref": "anon_a10001", "metric": "systolic_bp", "value": 999, "unit": "mmHg", "observed_at": "2026-12-01T10:00:00Z"}, False),
        ({"source_id": "ehr-a", "record_id": "b4", "patient_ref": "anon_a10001", "metric": "hemoglobin", "value": float("nan"), "unit": "g/dL", "observed_at": "2026-12-01T10:00:00Z"}, False),
        ({"source_id": "ehr-a", "record_id": "b5", "patient_ref": "12345", "metric": "heart_rate", "value": 70, "unit": "bpm", "observed_at": "2026-12-01T10:00:00Z"}, False),
        ({"source_id": "ehr-a", "record_id": "b6", "patient_ref": "anon_a10001", "metric": "age", "value": 45, "unit": "years", "observed_at": "2026-12-01"}, False),
        ({"source_id": "ehr-a", "record_id": "b7", "patient_ref": "anon_a10001", "metric": "age", "value": True, "unit": "years", "observed_at": "2026-12-01T10:00:00Z"}, False),
        ({"source_id": "ehr-a", "record_id": "b8", "patient_ref": "anon_a10001", "metric": "age", "value": 45, "unit": "years", "observed_at": "2026-12-01T10:00:00Z", "nhs_number": "0000000000"}, False),
    ]
    baseline_refused = sum(1 for row, ok in cases if not ok and not (isinstance(row, dict) and row.get("value") is not None))
    report = validate_and_stage_batch([r for r, _ in cases])
    return IngestionBenchmarkSummary(
        total_cases=len(cases),
        bad_cases=sum(1 for _, ok in cases if not ok),
        baseline_refused=baseline_refused,
        gated_refused=report.rows_rejected,
        clean_accepted=report.rows_accepted,
        clean_total=sum(1 for _, ok in cases if ok),
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="Run synthetic clinical source ingestion gate benchmark.")
    ap.parse_args()
    s = run_ingestion_eval_benchmark()
    print(
        f"source_ingestion_gate refused={s.baseline_refused}/{s.bad_cases} -> {s.gated_refused}/{s.bad_cases} "
        f"clean_accepted={s.clean_accepted}/{s.clean_total}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
