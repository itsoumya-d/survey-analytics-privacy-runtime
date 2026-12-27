"""Tests for multi-source clinical ingestion gate."""

import pytest

from src.survey_runtime.source_ingestion_gate import (
    IngestionGateError,
    run_ingestion_eval_benchmark,
    validate_and_stage_batch,
)


def _valid_record(**overrides):
    base = {
        "source_id": "ehr-alpha",
        "record_id": "rec-001",
        "patient_ref": "anon_pt0001",
        "metric": "hemoglobin",
        "value": 13.5,
        "unit": "g/dL",
        "observed_at": "2026-12-01T10:00:00Z",
    }
    base.update(overrides)
    return base


def test_normal_multi_source_batch_stages_and_emits_manifest():
    staged = []
    report = validate_and_stage_batch(
        [
            _valid_record(source_id="ehr-alpha", record_id="r1"),
            _valid_record(source_id="lab-beta", record_id="r2", metric="weight", value=70.0, unit="kg"),
        ],
        sink=lambda rows, digest: staged.append((len(rows), digest)),
    )
    assert report.rows_in == 2
    assert report.rows_accepted == 2
    assert report.rows_rejected == 0
    assert report.duplicates_dropped == 0
    assert report.sink_status == "staged"
    assert len(report.manifest_sha256) == 64
    assert staged == [(2, report.manifest_sha256)]


def test_empty_batch_returns_zero_counts():
    called = []
    report = validate_and_stage_batch([], sink=lambda rows, digest: called.append(rows))
    assert report.rows_in == 0
    assert report.rows_accepted == 0
    assert report.rows_rejected == 0
    assert report.duplicates_dropped == 0
    assert report.sink_status == "skipped"
    assert called == []


def test_malformed_and_unitless_records_are_refused():
    report = validate_and_stage_batch(
        [
            "not-a-mapping",
            _valid_record(record_id="no-unit", unit=""),
            _valid_record(record_id="wrong-unit", metric="weight", value=150, unit="lb"),
            _valid_record(record_id="nan-val", value=float("nan")),
            _valid_record(record_id="bool-val", value=True),
            _valid_record(record_id="naive-ts", observed_at="2026-12-01T10:00:00"),
            _valid_record(record_id="bad-metric", metric="unknown_lab"),
        ]
    )
    assert report.rows_accepted == 0
    assert report.rows_rejected == 7
    assert "MISSING_UNIT" in report.rejection_reasons["no-unit"]
    assert "UNIT_MISMATCH" in report.rejection_reasons["wrong-unit"]
    assert "INVALID_VALUE" in report.rejection_reasons["nan-val"]
    assert "INVALID_TIMESTAMP" in report.rejection_reasons["naive-ts"]


def test_boundary_physiological_bounds_exact_edges():
    report = validate_and_stage_batch(
        [
            _valid_record(record_id="lo-ok", metric="hemoglobin", value=3.0, unit="g/dL"),
            _valid_record(record_id="hi-ok", metric="hemoglobin", value=25.0, unit="g/dL"),
            _valid_record(record_id="lo-bad", metric="hemoglobin", value=2.99, unit="g/dL"),
            _valid_record(record_id="hi-bad", metric="hemoglobin", value=25.01, unit="g/dL"),
        ]
    )
    assert report.rows_accepted == 2
    assert report.rows_rejected == 2
    assert "OUT_OF_RANGE" in report.rejection_reasons["lo-bad"]
    assert "OUT_OF_RANGE" in report.rejection_reasons["hi-bad"]


def test_failing_sink_raises_ingestion_gate_error():
    def _boom(_rows, _digest):
        raise TimeoutError("warehouse timeout after 5s")

    with pytest.raises(IngestionGateError, match="staging sink failed: warehouse timeout"):
        validate_and_stage_batch([_valid_record()], sink=_boom)


def test_direct_pii_keys_and_unhashed_patient_refs_refused():
    report = validate_and_stage_batch(
        [
            _valid_record(record_id="with-nhs", nhs_number="0000000000"),
            _valid_record(record_id="with-email", email="synthetic@example.invalid"),
            _valid_record(record_id="raw-id", patient_ref="123456"),
        ]
    )
    assert report.rows_accepted == 0
    assert report.rows_rejected == 3
    assert "PII_FIELD_FORBIDDEN" in report.rejection_reasons["with-nhs"]
    assert "PII_FIELD_FORBIDDEN" in report.rejection_reasons["with-email"]
    assert "INVALID_PATIENT_REF" in report.rejection_reasons["raw-id"]


def test_idempotent_deduplication_across_sources():
    rec = _valid_record(source_id="ehr-alpha", record_id="dup-1")
    same_id_other_source = _valid_record(source_id="ehr-beta", record_id="dup-1")
    report = validate_and_stage_batch([rec, rec, same_id_other_source])
    assert report.rows_in == 3
    assert report.rows_accepted == 2
    assert report.duplicates_dropped == 1


def test_row_conservation_property_and_benchmark():
    summary = run_ingestion_eval_benchmark()
    assert summary.total_cases == 12
    assert summary.bad_cases == 8
    assert summary.baseline_refused == 0
    assert summary.gated_refused == 8
    assert summary.clean_accepted == summary.clean_total == 4
