"""End-to-end ODS -> CDM -> regulatory mart data-quality, lineage, and compliance pipeline."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from src.survey_runtime.privacy import PrivacyEnforcer

ALLOWED_MARTS = ("TMS", "KYC", "CMS", "REG_REPORT")


class ComplianceLineageError(RuntimeError):
    """Raised when upstream extractor or downstream regulatory mart sink fails."""


@dataclass(frozen=True)
class OdsRecord:
    record_id: str
    account_id: str
    country: str
    amount_cents: int
    event_epoch_s: int
    mart_target: str


@dataclass(frozen=True)
class OdsIngestionBatch:
    batch_id: str
    country: str
    mart_target: str
    expected_rows: int
    prior_watermark_s: int
    batch_watermark_s: int
    records: Tuple[OdsRecord, ...]


@dataclass(frozen=True)
class MartLineageReceipt:
    batch_id: str
    country: str
    mart_target: str
    passed: bool
    verdict: str
    ods_rows: int
    cdm_rows: int
    mart_rows: int
    min_k_required: int
    ods_digest_sha256: str
    cdm_digest_sha256: str
    mart_digest_sha256: str
    dqc_failures: Tuple[str, ...]


@dataclass(frozen=True)
class LineageEvalSummary:
    total_cases: int
    baseline_passed: int
    guarded_passed: int
    baseline_accuracy: float
    guarded_accuracy: float


def _digest_records(rows: Iterable[Dict[str, Any]]) -> str:
    canonical = json.dumps(list(rows), sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def run_compliance_pipeline(
    batch: OdsIngestionBatch,
    mart_writer: Callable[[str, Tuple[Dict[str, Any], ...]], bool],
) -> MartLineageReceipt:
    """Validate ODS DQC, watermark monotonicity, and country pack rules through CDM to regulatory mart."""
    if not isinstance(batch, OdsIngestionBatch):
        raise TypeError("batch must be an OdsIngestionBatch")
    if not batch.batch_id.strip():
        raise ValueError("batch_id must be non-empty")
    if batch.mart_target not in ALLOWED_MARTS:
        raise ValueError(f"Unsupported mart_target {batch.mart_target!r} (expected one of {ALLOWED_MARTS})")
    if batch.expected_rows < 0 or batch.prior_watermark_s < 0 or batch.batch_watermark_s < 0:
        raise ValueError("expected_rows and watermarks must be >= 0")
    if not callable(mart_writer):
        raise TypeError("mart_writer must be callable")

    enforcer = PrivacyEnforcer(country=batch.country)
    min_k = int(enforcer.k_threshold)
    failures: List[str] = []

    if batch.batch_watermark_s < batch.prior_watermark_s:
        failures.append(f"WATERMARK_REGRESSION:{batch.batch_watermark_s}<{batch.prior_watermark_s}")
    if len(batch.records) != batch.expected_rows:
        failures.append(f"ROW_COUNT_MISMATCH:{len(batch.records)}!={batch.expected_rows}")
    if not batch.records:
        failures.append("EMPTY_ODS_BATCH")

    seen_ids = set()
    ods_dicts: List[Dict[str, Any]] = []
    cdm_dicts: List[Dict[str, Any]] = []

    for rec in batch.records:
        if not rec.record_id.strip() or not rec.account_id.strip():
            failures.append(f"MISSING_PRIMARY_KEY:{rec.record_id!r}")
            continue
        if rec.record_id in seen_ids:
            failures.append(f"DUPLICATE_RECORD_ID:{rec.record_id}")
            continue
        seen_ids.add(rec.record_id)
        if rec.amount_cents < 0:
            failures.append(f"NEGATIVE_AMOUNT:{rec.record_id}")
        if rec.country.lower() != batch.country.lower():
            failures.append(f"JURISDICTION_MISMATCH:{rec.record_id}:{rec.country}")
        if rec.mart_target != batch.mart_target:
            failures.append(f"MART_ROUTING_MISMATCH:{rec.record_id}:{rec.mart_target}")

        ods_row = {
            "record_id": rec.record_id,
            "account_id": rec.account_id,
            "country": rec.country.lower(),
            "amount_cents": rec.amount_cents,
            "event_epoch_s": rec.event_epoch_s,
        }
        ods_dicts.append(ods_row)
        cdm_dicts.append({
            "cdm_key": f"{rec.country.lower()}:{rec.record_id}",
            "entity_hash": hashlib.sha256(rec.account_id.encode("utf-8")).hexdigest()[:16],
            "amount_cents": rec.amount_cents,
            "mart_target": batch.mart_target,
        })

    if batch.records and len(seen_ids) < min_k and batch.mart_target == "REG_REPORT":
        failures.append(f"K_ANONYMITY_BREACH:{len(seen_ids)}<{min_k}")

    ods_digest = _digest_records(ods_dicts)
    cdm_digest = _digest_records(cdm_dicts)

    if failures:
        return MartLineageReceipt(
            batch_id=batch.batch_id,
            country=batch.country.lower(),
            mart_target=batch.mart_target,
            passed=False,
            verdict=failures[0],
            ods_rows=len(batch.records),
            cdm_rows=len(cdm_dicts),
            mart_rows=0,
            min_k_required=min_k,
            ods_digest_sha256=ods_digest,
            cdm_digest_sha256=cdm_digest,
            mart_digest_sha256="",
            dqc_failures=tuple(failures),
        )

    mart_payload = tuple(sorted(cdm_dicts, key=lambda r: r["cdm_key"]))
    mart_digest = _digest_records(mart_payload)
    try:
        ok = mart_writer(batch.mart_target, mart_payload)
    except Exception as exc:
        raise ComplianceLineageError(f"Mart sink failed for {batch.batch_id}: {exc}") from exc
    if ok is not True:
        raise ComplianceLineageError(f"Mart sink rejected commit for {batch.batch_id}")

    return MartLineageReceipt(
        batch_id=batch.batch_id,
        country=batch.country.lower(),
        mart_target=batch.mart_target,
        passed=True,
        verdict="COMMITTED_TO_MART",
        ods_rows=len(batch.records),
        cdm_rows=len(cdm_dicts),
        mart_rows=len(mart_payload),
        min_k_required=min_k,
        ods_digest_sha256=ods_digest,
        cdm_digest_sha256=cdm_digest,
        mart_digest_sha256=mart_digest,
        dqc_failures=(),
    )


def _rec(idx: int, country: str = "sg", amt: int = 1000, mart: str = "TMS") -> OdsRecord:
    return OdsRecord(f"r-{idx}", f"acct-{idx}", country, amt, 1700000000 + idx, mart)


def run_lineage_eval_benchmark() -> LineageEvalSummary:
    """Measure naive ODS pass-through vs guarded run_compliance_pipeline across 12 fixed cases."""
    cases: List[Tuple[OdsIngestionBatch, bool]] = [
        (OdsIngestionBatch("b1", "sg", "TMS", 2, 100, 120, (_rec(1), _rec(2))), True),
        (OdsIngestionBatch("b2", "sg", "REG_REPORT", 5, 100, 100, tuple(_rec(i, "sg", 500, "REG_REPORT") for i in range(5))), True),
        (OdsIngestionBatch("b3", "sg", "REG_REPORT", 4, 100, 120, tuple(_rec(i, "sg", 500, "REG_REPORT") for i in range(4))), False),
        (OdsIngestionBatch("b4", "sg", "TMS", 2, 200, 199, (_rec(1), _rec(2))), False),
        (OdsIngestionBatch("b5", "sg", "TMS", 3, 100, 120, (_rec(1), _rec(2))), False),
        (OdsIngestionBatch("b6", "sg", "TMS", 2, 100, 120, (_rec(1), _rec(1))), False),
        (OdsIngestionBatch("b7", "sg", "KYC", 1, 100, 120, (_rec(1, "sg", -1, "KYC"),)), False),
        (OdsIngestionBatch("b8", "sg", "KYC", 1, 100, 120, (_rec(1, "nl", 100, "KYC"),)), False),
        (OdsIngestionBatch("b9", "sg", "CMS", 1, 100, 120, (_rec(1, "sg", 100, "TMS"),)), False),
        (OdsIngestionBatch("b10", "us", "REG_REPORT", 5, 100, 150, tuple(_rec(i, "us", 250, "REG_REPORT") for i in range(5))), True),
        (OdsIngestionBatch("b11", "nl", "KYC", 2, 100, 150, (_rec(1, "nl", 0, "KYC"), _rec(2, "nl", 100, "KYC"))), True),
        (OdsIngestionBatch("b12", "de", "REG_REPORT", 2, 100, 150, (_rec(1, "de", 100, "REG_REPORT"), _rec(2, "de", 100, "REG_REPORT"))), False),
    ]
    baseline_ok = sum(1 for _b, exp in cases if exp is True)
    guarded_ok = sum(1 for b, exp in cases if run_compliance_pipeline(b, lambda _m, _rows: True).passed == exp)
    n = len(cases)
    return LineageEvalSummary(n, baseline_ok, guarded_ok, round(baseline_ok / n, 4), round(guarded_ok / n, 4))


if __name__ == "__main__":
    s = run_lineage_eval_benchmark()
    print(f"lineage_eval: baseline={s.baseline_passed}/{s.total_cases} ({s.baseline_accuracy}) -> guarded={s.guarded_passed}/{s.total_cases} ({s.guarded_accuracy})")
