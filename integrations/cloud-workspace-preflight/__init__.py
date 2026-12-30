"""Adapter combining survey-analytics-privacy-runtime with cloud-workspace-preflight CLI."""

from .adapter import (
    CloudPreflightBridgeError,
    PreflightGateReport,
    gate_survey_workloads,
    load_workload_fixture,
    run_preflight_audit_cli,
)

__all__ = [
    "CloudPreflightBridgeError",
    "PreflightGateReport",
    "gate_survey_workloads",
    "load_workload_fixture",
    "run_preflight_audit_cli",
]
