from pathlib import Path
import pytest

from src.survey_runtime import (
    WorkflowAuditError,
    WorkflowBaseline,
    WorkflowExecutionRecord,
    WorkflowOutcomeAuditor,
    load_workflow_baseline,
)


def _baseline(**overrides):
    cfg = dict(
        workflow_id="ops-invoice-triage",
        manual_minutes_per_run=15.0,
        min_accuracy_rate=0.90,
        max_uncontained_failure_rate=0.05,
        hourly_cost_usd=60.0,
    )
    cfg.update(overrides)
    return WorkflowBaseline(**cfg)


def test_workflow_audit_normal_roi_and_promote():
    emitted = []
    auditor = WorkflowOutcomeAuditor(_baseline(), audit_sink=emitted.append)
    records = [
        WorkflowExecutionRecord(f"r-{i}", agent_minutes=1.5, accurate=True, failed=False, contained=True, run_cost_usd=0.25)
        for i in range(10)
    ]
    report = auditor.evaluate(records)
    assert report.verdict == "PROMOTE"
    assert report.accuracy_rate == 1.0
    assert report.hours_saved == 2.25
    assert report.net_savings_usd == 147.5
    assert len(emitted) == 1


def test_workflow_audit_empty_input():
    with pytest.raises(ValueError):
        WorkflowOutcomeAuditor(_baseline(workflow_id=" "))
    auditor = WorkflowOutcomeAuditor(_baseline())
    with pytest.raises(ValueError, match="non-empty list"):
        auditor.evaluate([])


def test_workflow_audit_malformed_input():
    with pytest.raises(ValueError):
        WorkflowOutcomeAuditor(_baseline(min_accuracy_rate=1.2))
    auditor = WorkflowOutcomeAuditor(_baseline())
    with pytest.raises(ValueError, match="cannot be negative"):
        auditor.evaluate([
            WorkflowExecutionRecord("r-bad", agent_minutes=-1.0, accurate=True, failed=False, contained=True, run_cost_usd=0.1)
        ])
    with pytest.raises(ValueError, match="cannot be marked accurate"):
        auditor.evaluate([
            WorkflowExecutionRecord("r-contradict", agent_minutes=1.0, accurate=True, failed=True, contained=True, run_cost_usd=0.1)
        ])


def test_workflow_audit_boundary_accuracy_and_containment():
    auditor = WorkflowOutcomeAuditor(_baseline(min_accuracy_rate=0.80, max_uncontained_failure_rate=0.10))
    # Exactly 8/10 accurate (0.80) and 1/10 uncontained (0.10) -> should PROMOTE at exact bounds
    pass_records = [
        WorkflowExecutionRecord(f"ok-{i}", 1.0, True, False, True, 0.1) for i in range(8)
    ] + [
        WorkflowExecutionRecord("err-contained", 1.0, False, True, True, 0.1),
        WorkflowExecutionRecord("err-uncontained", 1.0, False, True, False, 0.1),
    ]
    assert auditor.evaluate(pass_records).verdict == "PROMOTE"

    # Cross uncontained failure ceiling (2/10 = 0.20 > 0.10) -> ROLLBACK
    fail_records = pass_records[:-1] + [
        WorkflowExecutionRecord("err-uncontained-2", 1.0, False, True, False, 0.1)
    ]
    fail_records[0] = WorkflowExecutionRecord("ok-changed", 1.0, False, True, False, 0.1)
    assert auditor.evaluate(fail_records).verdict == "ROLLBACK"


def test_workflow_audit_dependency_failure_raises_clear_error(tmp_path):
    broken_json = tmp_path / "baseline.json"
    broken_json.write_text("{bad-json", encoding="utf-8")
    with pytest.raises(WorkflowAuditError, match="Failed to load workflow baseline"):
        load_workflow_baseline(broken_json)

    def failing_sink(_report):
        raise OSError("ledger disk full")

    auditor = WorkflowOutcomeAuditor(_baseline(), audit_sink=failing_sink)
    rec = [WorkflowExecutionRecord("r-1", 1.0, True, False, True, 0.1)]
    with pytest.raises(WorkflowAuditError, match="Audit sink failed"):
        auditor.evaluate(rec)


def test_workflow_audit_property_containment_and_rate_invariant():
    auditor = WorkflowOutcomeAuditor(_baseline(min_accuracy_rate=0.5, max_uncontained_failure_rate=0.0))
    scenarios = [
        [WorkflowExecutionRecord("a", 2.0, True, False, True, 0.2)],
        [WorkflowExecutionRecord("b", 2.0, False, True, False, 0.2)],
    ]
    for recs in scenarios:
        rep = auditor.evaluate(recs)
        assert abs((rep.accuracy_rate + rep.error_rate) - 1.0) < 1e-6
        if rep.uncontained_failure_rate > 0.0:
            assert rep.verdict == "ROLLBACK"
