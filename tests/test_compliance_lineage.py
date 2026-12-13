"""Tests for ODS -> CDM -> regulatory mart DQC, lineage, and compliance checks."""
from __future__ import annotations

import pytest

from src.survey_runtime.compliance_lineage import (
    ComplianceLineageError,
    OdsIngestionBatch,
    OdsRecord,
    run_compliance_pipeline,
    run_lineage_eval_benchmark,
)


def test_commits_valid_ods_to_cdm_and_tms_mart_with_lineage_digests() -> None:
    written: list[tuple[str, tuple[dict, ...]]] = []
    batch = OdsIngestionBatch(
        "batch-tms-1",
        "sg",
        "TMS",
        expected_rows=2,
        prior_watermark_s=100,
        batch_watermark_s=120,
        records=(
            OdsRecord("tx-2", "acct-2", "sg", 5000, 110, "TMS"),
            OdsRecord("tx-1", "acct-1", "sg", 2500, 105, "TMS"),
        ),
    )
    receipt = run_compliance_pipeline(batch, lambda m, rows: (written.append((m, rows)) or True))
    assert receipt.passed is True
    assert receipt.verdict == "COMMITTED_TO_MART"
    assert receipt.ods_rows == 2
    assert receipt.cdm_rows == 2
    assert receipt.mart_rows == 2
    assert len(receipt.ods_digest_sha256) == 64
    assert len(receipt.mart_digest_sha256) == 64
    assert [r["cdm_key"] for r in written[0][1]] == ["sg:tx-1", "sg:tx-2"]


def test_rejects_empty_and_malformed_pipeline_batches() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        run_compliance_pipeline(
            OdsIngestionBatch(" ", "sg", "TMS", 0, 0, 0, ()),
            lambda _m, _r: True,
        )
    with pytest.raises(ValueError, match="Unsupported mart_target"):
        run_compliance_pipeline(
            OdsIngestionBatch("b1", "sg", "UNKNOWN_MART", 1, 0, 1, (OdsRecord("r1", "a1", "sg", 10, 1, "TMS"),)),
            lambda _m, _r: True,
        )
    with pytest.raises(ValueError, match="Unknown country pack"):
        run_compliance_pipeline(
            OdsIngestionBatch("b2", "zz", "TMS", 1, 0, 1, (OdsRecord("r1", "a1", "zz", 10, 1, "TMS"),)),
            lambda _m, _r: True,
        )


def test_enforces_exact_singapore_k_anonymity_and_watermark_boundaries() -> None:
    recs_5 = tuple(OdsRecord(f"r-{i}", f"a-{i}", "sg", 100, 100 + i, "REG_REPORT") for i in range(5))
    exact_ok = run_compliance_pipeline(
        OdsIngestionBatch("b-sg-5", "sg", "REG_REPORT", 5, 100, 100, recs_5),
        lambda _m, _r: True,
    )
    assert exact_ok.passed is True
    assert exact_ok.min_k_required == 5

    recs_4 = recs_5[:4]
    under_k = run_compliance_pipeline(
        OdsIngestionBatch("b-sg-4", "sg", "REG_REPORT", 4, 100, 99, recs_4),
        lambda _m, _r: True,
    )
    assert under_k.passed is False
    assert under_k.mart_rows == 0
    assert "K_ANONYMITY_BREACH:4<5" in under_k.dqc_failures
    assert "WATERMARK_REGRESSION:99<100" in under_k.dqc_failures


def test_blocks_duplicate_ids_negative_amounts_and_jurisdiction_drift_before_mart_write() -> None:
    sink_called = []
    batch = OdsIngestionBatch(
        "b-dqc",
        "sg",
        "KYC",
        expected_rows=3,
        prior_watermark_s=10,
        batch_watermark_s=20,
        records=(
            OdsRecord("r-1", "a-1", "sg", -50, 15, "KYC"),
            OdsRecord("r-1", "a-1", "sg", 100, 16, "KYC"),
            OdsRecord("r-2", "a-2", "us", 100, 17, "TMS"),
        ),
    )
    receipt = run_compliance_pipeline(batch, lambda m, r: (sink_called.append((m, r)) or True))
    assert receipt.passed is False
    assert sink_called == []
    assert "NEGATIVE_AMOUNT:r-1" in receipt.dqc_failures
    assert "DUPLICATE_RECORD_ID:r-1" in receipt.dqc_failures
    assert "JURISDICTION_MISMATCH:r-2:us" in receipt.dqc_failures
    assert "MART_ROUTING_MISMATCH:r-2:TMS" in receipt.dqc_failures


def test_fails_loudly_when_downstream_mart_sink_throws_or_rejects() -> None:
    batch = OdsIngestionBatch("b-fail", "sg", "CMS", 1, 0, 10, (OdsRecord("r1", "a1", "sg", 10, 5, "CMS"),))

    def broken_sink(_mart: str, _rows: tuple[dict, ...]) -> bool:
        raise TimeoutError("warehouse connection reset")

    with pytest.raises(ComplianceLineageError, match="warehouse connection reset"):
        run_compliance_pipeline(batch, broken_sink)

    with pytest.raises(ComplianceLineageError, match="rejected commit"):
        run_compliance_pipeline(batch, lambda _m, _r: False)


def test_invariant_committed_mart_rows_match_unique_ods_keys_deterministically() -> None:
    recs = (OdsRecord("k-b", "a2", "nl", 200, 2, "KYC"), OdsRecord("k-a", "a1", "nl", 100, 1, "KYC"))
    b = OdsIngestionBatch("b-inv", "nl", "KYC", 2, 0, 10, recs)
    r1 = run_compliance_pipeline(b, lambda _m, _r: True)
    r2 = run_compliance_pipeline(b, lambda _m, _r: True)
    assert r1.mart_rows == len(recs)
    assert r1.mart_digest_sha256 == r2.mart_digest_sha256


def test_lineage_eval_benchmark_lifts_baseline_to_full_pass() -> None:
    summary = run_lineage_eval_benchmark()
    assert summary.total_cases == 12
    assert summary.baseline_passed == 4
    assert summary.guarded_passed == 12
    assert summary.guarded_accuracy == 1.0
