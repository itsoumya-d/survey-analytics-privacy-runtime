"""Production workflow outcome, failure containment, and ROI evaluator."""
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Callable, List, Optional


class WorkflowAuditError(RuntimeError):
    """Raised when workflow baseline loading or audit ledger export fails."""


@dataclass(frozen=True)
class WorkflowBaseline:
    workflow_id: str
    manual_minutes_per_run: float
    min_accuracy_rate: float
    max_uncontained_failure_rate: float
    hourly_cost_usd: float


@dataclass(frozen=True)
class WorkflowExecutionRecord:
    run_id: str
    agent_minutes: float
    accurate: bool
    failed: bool
    contained: bool
    run_cost_usd: float


@dataclass(frozen=True)
class WorkflowOutcomeReport:
    workflow_id: str
    total_runs: int
    accuracy_rate: float
    error_rate: float
    uncontained_failure_rate: float
    hours_saved: float
    net_savings_usd: float
    verdict: str
    escalation_reason: str


def load_workflow_baseline(path: Path) -> WorkflowBaseline:
    """Loads baseline parameters from a JSON file with strict validation."""
    if not isinstance(path, Path):
        raise TypeError("path must be a pathlib.Path")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return WorkflowBaseline(
            workflow_id=str(raw["workflow_id"]),
            manual_minutes_per_run=float(raw["manual_minutes_per_run"]),
            min_accuracy_rate=float(raw["min_accuracy_rate"]),
            max_uncontained_failure_rate=float(raw["max_uncontained_failure_rate"]),
            hourly_cost_usd=float(raw["hourly_cost_usd"]),
        )
    except Exception as exc:
        raise WorkflowAuditError(f"Failed to load workflow baseline: {exc}") from exc


class WorkflowOutcomeAuditor:
    """Measures internal workflow accuracy, containment, and production ROI."""

    def __init__(
        self,
        baseline: WorkflowBaseline,
        audit_sink: Optional[Callable[[WorkflowOutcomeReport], None]] = None,
    ) -> None:
        if not isinstance(baseline, WorkflowBaseline):
            raise TypeError("baseline must be a WorkflowBaseline")
        if not baseline.workflow_id.strip():
            raise ValueError("workflow_id must be non-empty")
        if baseline.manual_minutes_per_run <= 0 or baseline.hourly_cost_usd <= 0:
            raise ValueError("manual_minutes_per_run and hourly_cost_usd must be positive")
        if not (0.0 <= baseline.min_accuracy_rate <= 1.0) or not (
            0.0 <= baseline.max_uncontained_failure_rate <= 1.0
        ):
            raise ValueError("Rate thresholds must lie within [0.0, 1.0]")
        self.baseline = baseline
        self._audit_sink = audit_sink

    def evaluate(self, records: List[WorkflowExecutionRecord]) -> WorkflowOutcomeReport:
        if not isinstance(records, list) or len(records) == 0:
            raise ValueError("records must be a non-empty list of WorkflowExecutionRecord")

        total = len(records)
        accurate_count = 0
        uncontained_failures = 0
        total_agent_minutes = 0.0
        total_run_cost = 0.0

        for rec in records:
            if not isinstance(rec, WorkflowExecutionRecord):
                raise TypeError("Every record must be a WorkflowExecutionRecord")
            if not rec.run_id.strip():
                raise ValueError("Each record must have a non-empty run_id")
            if rec.agent_minutes < 0 or rec.run_cost_usd < 0:
                raise ValueError("agent_minutes and run_cost_usd cannot be negative")
            if rec.accurate and rec.failed:
                raise ValueError("A failed execution cannot be marked accurate")

            if rec.accurate:
                accurate_count += 1
            if rec.failed and not rec.contained:
                uncontained_failures += 1
            total_agent_minutes += rec.agent_minutes
            total_run_cost += rec.run_cost_usd

        accuracy_rate = round(accurate_count / total, 4)
        error_rate = round(1.0 - accuracy_rate, 4)
        uncontained_rate = round(uncontained_failures / total, 4)

        manual_hours = (self.baseline.manual_minutes_per_run * total) / 60.0
        agent_hours = total_agent_minutes / 60.0
        hours_saved = round(manual_hours - agent_hours, 2)
        manual_cost = manual_hours * self.baseline.hourly_cost_usd
        net_savings = round(manual_cost - total_run_cost, 2)

        if uncontained_rate > self.baseline.max_uncontained_failure_rate:
            verdict = "ROLLBACK"
            reason = f"Uncontained failure rate {uncontained_rate} exceeds ceiling {self.baseline.max_uncontained_failure_rate}"
        elif accuracy_rate < self.baseline.min_accuracy_rate or net_savings <= 0.0:
            verdict = "TUNE"
            reason = f"Accuracy {accuracy_rate} or net savings ${net_savings} below promotion threshold"
        else:
            verdict = "PROMOTE"
            reason = "Accuracy, containment, and net ROI meet production thresholds"

        report = WorkflowOutcomeReport(
            workflow_id=self.baseline.workflow_id,
            total_runs=total,
            accuracy_rate=accuracy_rate,
            error_rate=error_rate,
            uncontained_failure_rate=uncontained_rate,
            hours_saved=hours_saved,
            net_savings_usd=net_savings,
            verdict=verdict,
            escalation_reason=reason,
        )
        if self._audit_sink is not None:
            try:
                self._audit_sink(report)
            except Exception as exc:
                raise WorkflowAuditError(f"Audit sink failed: {exc}") from exc
        return report
