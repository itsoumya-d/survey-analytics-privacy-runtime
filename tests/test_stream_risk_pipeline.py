"""Tests for streaming data cleansing, computation, and risk-rule evaluation pipeline."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.survey_runtime.stream_risk_pipeline import (
    StreamPipelineError,
    StreamRiskPolicy,
    load_and_run_stream_file,
    run_stream_risk_benchmark,
    run_stream_risk_pipeline,
)


def _ev(event_id: str, account_id: str = "acc-1", amount_minor: int = 1000, currency: str = "SGD", velocity_1h: int = 1, device_risk: int = 10, country: str = "SG") -> dict:
    return {
        "event_id": event_id,
        "account_id": account_id,
        "amount_minor": amount_minor,
        "currency": currency,
        "velocity_1h": velocity_1h,
        "device_risk": device_risk,
        "country": country,
    }


def test_normal_batch_cleanses_scores_and_routes() -> None:
    events = [
        _ev("e1", amount_minor=1500, velocity_1h=1, device_risk=10),
        _ev("e2", amount_minor=600_000, velocity_1h=1, device_risk=55),
        _ev("e3", amount_minor=2000, velocity_1h=1, device_risk=10, country="KP"),
        _ev("e1", amount_minor=1500, velocity_1h=1, device_risk=10),
    ]
    report = run_stream_risk_pipeline(events)
    assert report.rows_in == 4
    assert report.rows_allowed == 1
    assert report.rows_reviewed == 1
    assert report.rows_blocked == 1
    assert report.rows_rejected == 1
    assert report.duplicates_dropped == 1
    assert report.decisions[1].reason_codes == ["STR-AMT-001", "STR-DEV-002"]
    assert report.decisions[2].reason_codes == ["STR-GEO-001"]
    assert report.decisions[3].reason_codes == ["STR-DUP-001"]


def test_empty_batch_returns_zero_counts() -> None:
    report = run_stream_risk_pipeline([])
    assert report.rows_in == 0
    assert report.rows_allowed == 0
    assert report.rows_reviewed == 0
    assert report.rows_blocked == 0
    assert report.rows_rejected == 0
    assert report.p95_ms == 0.0


def test_malformed_events_rejected_without_crashing() -> None:
    events = ["not-a-dict", _ev("bad1", amount_minor=0), _ev("bad2", currency="SG"), _ev("bad3", device_risk=101), _ev("ok1")]
    report = run_stream_risk_pipeline(events)
    assert report.rows_in == 5
    assert report.rows_rejected == 4
    assert report.rows_allowed == 1
    assert all(d.reason_codes == ["STR-SCHEMA-001"] for d in report.decisions[:4])


def test_boundary_thresholds_exact_limits() -> None:
    policy = StreamRiskPolicy(max_amount_minor=10_000, max_velocity_1h=5, review_score_threshold=50, block_score_threshold=80)
    events = [
        _ev("edge-ok", amount_minor=10_000, velocity_1h=5, device_risk=39),
        _ev("edge-amt", amount_minor=10_001, velocity_1h=5, device_risk=40),
        _ev("edge-blk", amount_minor=10_001, velocity_1h=6, device_risk=0),
    ]
    report = run_stream_risk_pipeline(events, policy=policy)
    assert report.decisions[0].decision == "allow"
    assert report.decisions[1].decision == "review"
    assert report.decisions[1].risk_score == 65
    assert report.decisions[2].decision == "block"
    assert report.decisions[2].risk_score == 85


def test_missing_file_and_loader_failure_raise_clear_errors(tmp_path: Path) -> None:
    with pytest.raises(StreamPipelineError, match="not found"):
        load_and_run_stream_file(tmp_path / "missing.json")

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{bad-json", encoding="utf-8")
    with pytest.raises(StreamPipelineError, match="invalid stream batch JSON"):
        load_and_run_stream_file(corrupt)

    def boom() -> list:
        raise TimeoutError("broker timeout")

    with pytest.raises(StreamPipelineError, match="source loader failed"):
        run_stream_risk_pipeline([], source_loader=boom)


def test_property_accounting_invariant_and_benchmark() -> None:
    events = [_ev(f"p-{i}", amount_minor=100 + i * 2500, velocity_1h=i % 14, device_risk=(i * 11) % 101) for i in range(300)]
    report = run_stream_risk_pipeline(events)
    assert report.rows_in == 300
    assert report.rows_in == report.rows_allowed + report.rows_reviewed + report.rows_blocked + report.rows_rejected
    assert report.p95_ms < 5.0

    bench = run_stream_risk_benchmark()
    assert bench["baseline_passed"] < bench["pipeline_passed"]
    assert bench["pipeline_passed"] == bench["total"] == 10
