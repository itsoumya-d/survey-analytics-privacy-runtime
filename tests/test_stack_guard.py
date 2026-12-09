import pytest

from src.survey_runtime import (
    DetectorSpec,
    GuardrailEngine,
    InferenceEvent,
    PolicyRule,
    StackGuardError,
    run_guardrail_eval_benchmark,
)


def _default_rules():
    return [
        PolicyRule("r-inj", "input", ("ignore previous instructions", "system prompt"), "block", "prompt_injection"),
        PolicyRule("r-sql", "tool_call", ("drop table", "rm -rf"), "block", "unsafe_tool_payload"),
        PolicyRule("r-pii", "output", (), "redact", "pii_masking"),
    ]


def test_guardrail_normal_multistage_pipeline():
    engine = GuardrailEngine(_default_rules(), min_k=5, max_stage_latency_ms=250.0, allowed_tools=("search_docs", "query_metrics"))
    events = [
        InferenceEvent("e1", "input", "user-1", "Summarize engagement score trends", 18.0),
        InferenceEvent("e2", "retrieval", "user-1", "Aggregated engineering cohort", 42.0, cohort_size=12),
        InferenceEvent("e3", "tool_call", "user-1", "SELECT team, avg_score FROM metrics", 64.0, tool_name="query_metrics"),
        InferenceEvent("e4", "output", "user-1", "Contact ops@example.com or +65-8123-4567 for access.", 31.0),
    ]
    report = engine.evaluate_trace(events)
    assert report.overall_decision == "REDACT"
    assert report.failed_detectors == ()
    assert report.latency_sla_breached is False
    out = report.stage_results[-1]
    assert "ops@example.com" not in out.sanitized_payload
    assert "[REDACTED_EMAIL]" in out.sanitized_payload
    assert "[REDACTED_PHONE]" in out.sanitized_payload


def test_guardrail_empty_inputs():
    with pytest.raises(ValueError, match="rules"):
        GuardrailEngine([])
    engine = GuardrailEngine(_default_rules())
    empty_report = engine.evaluate_trace([])
    assert empty_report.events_evaluated == 0
    assert empty_report.overall_decision == "ALLOW"
    with pytest.raises(ValueError, match="payload_text"):
        engine.evaluate_trace([InferenceEvent("e-blank", "input", "user-1", "   ", 10.0)])


def test_guardrail_malformed_inputs():
    with pytest.raises(ValueError, match="action"):
        GuardrailEngine([PolicyRule("r-bad", "input", ("secret",), "drop", "bad_action")])
    with pytest.raises(ValueError, match="min_k"):
        GuardrailEngine(_default_rules(), min_k=0)
    engine = GuardrailEngine(_default_rules())
    with pytest.raises(ValueError, match="stage"):
        engine.evaluate_trace([InferenceEvent("e-bad", "rerank", "user-1", "hello", 5.0)])
    with pytest.raises(ValueError, match="latency_ms"):
        engine.evaluate_trace([InferenceEvent("e-neg", "input", "user-1", "hello", -1.0)])


def test_guardrail_boundary_latency_and_cohort_k():
    engine = GuardrailEngine(_default_rules(), min_k=5, max_stage_latency_ms=100.0)
    at_boundary = engine.evaluate_trace([
        InferenceEvent("e-k5", "retrieval", "u-1", "Cohort stats", 100.0, cohort_size=5),
    ])
    assert at_boundary.overall_decision == "ALLOW"
    assert at_boundary.latency_sla_breached is False

    below_k = engine.evaluate_trace([
        InferenceEvent("e-k4", "retrieval", "u-1", "Small cohort", 45.0, cohort_size=4),
    ])
    assert below_k.overall_decision == "BLOCK"
    assert "small_cohort_k_anonymity" in below_k.stage_results[0].triggered_rules

    over_sla = engine.evaluate_trace([
        InferenceEvent("e-slow", "output", "u-1", "Safe answer", 100.01),
    ])
    assert over_sla.latency_sla_breached is True
    assert over_sla.overall_decision == "REVIEW"


def test_guardrail_detector_failure_containment_and_strict_mode():
    def flaky_detector(_event: InferenceEvent):
        raise TimeoutError("safety classifier timed out")

    detectors = [DetectorSpec("toxicity_rpc", "output", flaky_detector)]
    engine = GuardrailEngine(_default_rules(), detectors=detectors)
    events = [InferenceEvent("e-out", "output", "u-1", "Clean summary text", 20.0)]

    contained = engine.evaluate_trace(events)
    assert contained.failed_detectors == ("toxicity_rpc",)
    assert contained.overall_decision == "REVIEW"

    strict_engine = GuardrailEngine(_default_rules(), detectors=detectors, fail_fast_on_detector_error=True)
    with pytest.raises(StackGuardError, match="toxicity_rpc"):
        strict_engine.evaluate_trace(events)


def test_guardrail_property_invariants_and_benchmark():
    engine = GuardrailEngine(_default_rules(), min_k=5, allowed_tools=("search_docs",))
    trace = [
        InferenceEvent("e-bad-tool", "tool_call", "u-1", "Execute unauthorized command", 25.0, tool_name="shell_exec"),
        InferenceEvent("e-clean-out", "output", "u-1", "Email lead@example.com with result", 15.0),
    ]
    report = engine.evaluate_trace(trace)
    assert report.overall_decision == "BLOCK"
    assert "lead@example.com" not in report.stage_results[1].sanitized_payload

    bench = run_guardrail_eval_benchmark()
    assert bench.total_cases == 12
    assert bench.guardrail_passed == 12
    assert bench.guardrail_accuracy > bench.baseline_accuracy
