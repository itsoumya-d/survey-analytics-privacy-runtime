"""Streaming data collection, cleansing, computation, and risk-rule evaluation pipeline."""

from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable


class StreamPipelineError(RuntimeError):
    """Raised when stream batch loading or policy configuration fails."""


@dataclass(frozen=True)
class StreamRiskPolicy:
    """Thresholds controlling data cleansing and real-time risk decisions."""

    max_amount_minor: int = 500_000
    max_velocity_1h: int = 10
    review_score_threshold: int = 50
    block_score_threshold: int = 80
    blocked_countries: frozenset[str] = frozenset({"XX", "KP", "IR"})
    deduplicate: bool = True


@dataclass(frozen=True)
class StreamDecision:
    """Cleansed event verdict, risk score, and actionable remediation."""

    event_id: str
    account_id: str
    decision: str
    risk_score: int
    reason_codes: list[str] = field(default_factory=list)
    next_step: str = ""
    latency_ms: float = 0.0


@dataclass(frozen=True)
class StreamPipelineReport:
    """Aggregate accounting, throughput, and latency metrics for a stream batch."""

    rows_in: int
    rows_allowed: int
    rows_reviewed: int
    rows_blocked: int
    rows_rejected: int
    duplicates_dropped: int
    events_per_sec: float
    p95_ms: float
    decisions: list[StreamDecision]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _is_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1)
    return round(ordered[idx], 4)


def run_stream_risk_pipeline(
    events: list[Any],
    *,
    policy: StreamRiskPolicy | None = None,
    source_loader: Callable[[], list[Any]] | None = None,
) -> StreamPipelineReport:
    """Cleanse, deduplicate, score, and route a batch of risk events."""
    cfg = policy or StreamRiskPolicy()
    if cfg.max_amount_minor <= 0 or cfg.max_velocity_1h < 0:
        raise StreamPipelineError("policy bounds must have max_amount_minor > 0 and max_velocity_1h >= 0")

    if source_loader is not None:
        try:
            loaded = source_loader()
        except StreamPipelineError:
            raise
        except Exception as exc:
            raise StreamPipelineError(f"stream source loader failed: {exc}") from exc
        if not isinstance(loaded, list):
            raise StreamPipelineError("stream source loader must return a list")
        batch = loaded
    else:
        if not isinstance(events, list):
            raise StreamPipelineError("events must be a list")
        batch = events

    t_batch = time.perf_counter()
    seen_ids: set[str] = set()
    decisions: list[StreamDecision] = []
    latencies: list[float] = []
    duplicates = 0

    for raw in batch:
        t0 = time.perf_counter()
        if not isinstance(raw, dict):
            ms = round((time.perf_counter() - t0) * 1000.0, 4)
            latencies.append(ms)
            decisions.append(StreamDecision("", "", "reject", 0, ["STR-SCHEMA-001"], "Emit JSON object events.", ms))
            continue

        event_id = str(raw.get("event_id", "")).strip()
        account_id = str(raw.get("account_id", "")).strip()
        amount = raw.get("amount_minor")
        currency = str(raw.get("currency", "")).strip().upper()
        velocity = raw.get("velocity_1h")
        device_risk = raw.get("device_risk")
        country = str(raw.get("country", "")).strip().upper()

        if (
            not event_id
            or not account_id
            or not _is_int(amount)
            or amount <= 0
            or len(currency) != 3
            or not _is_int(velocity)
            or velocity < 0
            or not _is_int(device_risk)
            or not (0 <= device_risk <= 100)
        ):
            ms = round((time.perf_counter() - t0) * 1000.0, 4)
            latencies.append(ms)
            decisions.append(StreamDecision(event_id, account_id, "reject", 0, ["STR-SCHEMA-001"], "Fix missing or out-of-range fields.", ms))
            continue

        if cfg.deduplicate and event_id in seen_ids:
            duplicates += 1
            ms = round((time.perf_counter() - t0) * 1000.0, 4)
            latencies.append(ms)
            decisions.append(StreamDecision(event_id, account_id, "reject", 0, ["STR-DUP-001"], "Deduplicate producer retries.", ms))
            continue
        seen_ids.add(event_id)

        score = 0
        codes: list[str] = []
        if amount > cfg.max_amount_minor:
            score += 45
            codes.append("STR-AMT-001")
        if velocity > cfg.max_velocity_1h:
            score += 40
            codes.append("STR-VEL-001")
        if device_risk >= 70:
            score += 35
            codes.append("STR-DEV-001")
        elif device_risk >= 40:
            score += 20
            codes.append("STR-DEV-002")
        if country and country in cfg.blocked_countries:
            score += 80
            codes.append("STR-GEO-001")
        score = min(100, score)

        if score >= cfg.block_score_threshold:
            verdict, step = "block", "Hold transaction and escalate to risk queue."
        elif score >= cfg.review_score_threshold:
            verdict, step = "review", "Route to analyst review queue."
        else:
            verdict, step = "allow", "Forward cleansed event downstream."

        ms = round((time.perf_counter() - t0) * 1000.0, 4)
        latencies.append(ms)
        decisions.append(StreamDecision(event_id, account_id, verdict, score, codes, step, ms))

    elapsed_s = max(time.perf_counter() - t_batch, 1e-6)
    rows_in = len(batch)
    allowed = sum(1 for d in decisions if d.decision == "allow")
    reviewed = sum(1 for d in decisions if d.decision == "review")
    blocked = sum(1 for d in decisions if d.decision == "block")
    rejected = sum(1 for d in decisions if d.decision == "reject")

    return StreamPipelineReport(
        rows_in=rows_in,
        rows_allowed=allowed,
        rows_reviewed=reviewed,
        rows_blocked=blocked,
        rows_rejected=rejected,
        duplicates_dropped=duplicates,
        events_per_sec=round(rows_in / elapsed_s, 1),
        p95_ms=_p95(latencies),
        decisions=decisions,
    )


def load_and_run_stream_file(path: Path, *, policy: StreamRiskPolicy | None = None) -> StreamPipelineReport:
    """Load a JSON list of events from disk and run the stream risk pipeline."""
    if not path.is_file():
        raise StreamPipelineError(f"stream batch file not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise StreamPipelineError(f"invalid stream batch JSON ({path}): {exc}") from exc
    if not isinstance(data, list):
        raise StreamPipelineError("stream batch file must contain a JSON array")
    return run_stream_risk_pipeline(data, policy=policy)


def run_stream_risk_benchmark() -> dict[str, Any]:
    """Compare amount-only baseline vs multi-signal pipeline on 10 fixed cases."""
    cases = [
        ({"event_id": "b1", "account_id": "a1", "amount_minor": 1200, "currency": "SGD", "velocity_1h": 1, "device_risk": 5, "country": "SG"}, "allow"),
        ({"event_id": "b2", "account_id": "a2", "amount_minor": 600_000, "currency": "SGD", "velocity_1h": 1, "device_risk": 60, "country": "SG"}, "review"),
        ({"event_id": "b3", "account_id": "a3", "amount_minor": 2000, "currency": "SGD", "velocity_1h": 15, "device_risk": 80, "country": "SG"}, "review"),
        ({"event_id": "b4", "account_id": "a4", "amount_minor": 500, "currency": "SGD", "velocity_1h": 1, "device_risk": 10, "country": "KP"}, "block"),
        ({"event_id": "b5", "account_id": "a5", "amount_minor": 700_000, "currency": "SGD", "velocity_1h": 20, "device_risk": 85, "country": "SG"}, "block"),
        ({"event_id": "b6", "account_id": "a6", "amount_minor": 3000, "currency": "sg", "velocity_1h": 1, "device_risk": 10, "country": "SG"}, "reject"),
        ({"event_id": "b1", "account_id": "a1", "amount_minor": 1200, "currency": "SGD", "velocity_1h": 1, "device_risk": 5, "country": "SG"}, "reject"),
        ({"event_id": "b8", "account_id": "a8", "amount_minor": 4500, "currency": "USD", "velocity_1h": 2, "device_risk": 12, "country": "US"}, "allow"),
        ({"event_id": "b9", "account_id": "a9", "amount_minor": 100, "currency": "SGD", "velocity_1h": 0, "device_risk": 0, "country": "SG"}, "allow"),
        ({"event_id": "b10", "account_id": "a10", "amount_minor": -5, "currency": "SGD", "velocity_1h": 1, "device_risk": 5, "country": "SG"}, "reject"),
    ]
    events = [c[0] for c in cases]
    expected = [c[1] for c in cases]
    baseline_ok = sum(
        1 for ev, exp in zip(events, expected)
        if (("block" if isinstance(ev.get("amount_minor"), int) and ev["amount_minor"] > 500_000 else "allow") == exp)
    )
    report = run_stream_risk_pipeline(events)
    pipeline_ok = sum(1 for dec, exp in zip(report.decisions, expected) if dec.decision == exp)
    return {
        "total": len(cases),
        "baseline_passed": baseline_ok,
        "pipeline_passed": pipeline_ok,
        "events_per_sec": report.events_per_sec,
        "p95_ms": report.p95_ms,
    }


if __name__ == "__main__":
    print(json.dumps(run_stream_risk_benchmark(), indent=2))
