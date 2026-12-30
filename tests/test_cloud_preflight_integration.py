"""Integration tests for survey-analytics-privacy-runtime + cloud-workspace-preflight CLI adapter."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from typing import List

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_ADAPTER_PATH = _ROOT / "integrations" / "cloud-workspace-preflight" / "adapter.py"
_SPEC = importlib.util.spec_from_file_location("cloud_preflight_adapter", _ADAPTER_PATH)
assert _SPEC and _SPEC.loader
adapter = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = adapter
_SPEC.loader.exec_module(adapter)


def _mock_runner(cmd: List[str], timeout_s: float) -> subprocess.CompletedProcess[str]:
    del timeout_s
    manifest_path = Path(cmd[cmd.index("audit") + 1])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    findings: List[dict] = []
    for key in ("public_ingress",):
        if manifest.get(key) is True:
            findings.append({"rule": key, "severity": "critical"})
    for key in ("llm_proxy_auth", "pii_redaction", "encrypted_storage"):
        if manifest.get(key) is False:
            findings.append({"rule": key, "severity": "critical"})
    return subprocess.CompletedProcess(
        args=cmd,
        returncode=2 if findings else 0,
        stdout=json.dumps({"score": 0 if findings else 100, "findings": findings}),
        stderr="",
    )


def test_blocks_all_flawed_workloads_and_allows_compliant() -> None:
    fixture = adapter.load_workload_fixture(_ROOT / "tests" / "fixtures" / "cloud_preflight_workloads.json")
    report = adapter.gate_survey_workloads(fixture, runner=_mock_runner)
    assert report.rows_in == 10
    assert report.rows_allowed == 5
    assert report.rows_blocked == 5
    assert report.rows_rejected == 0
    assert report.flawed_total == 5
    assert report.flawed_blocked == 5


def test_cli_invoked_with_public_interface_and_packs() -> None:
    seen: List[List[str]] = []

    def spy_runner(cmd: List[str], timeout_s: float) -> subprocess.CompletedProcess[str]:
        seen.append(cmd)
        return _mock_runner(cmd, timeout_s)

    res = adapter.run_preflight_audit_cli(
        {"public_ingress": False, "llm_proxy_auth": True, "pii_redaction": True, "encrypted_storage": True},
        packs=("ai_platform", "privacy"),
        runner=spy_runner,
    )
    assert res["exit_code"] == 0
    assert len(seen) == 1
    assert seen[0][1:4] == ["-m", "cloud_preflight.cli", "audit"]
    assert "--pack" in seen[0] and "ai_platform" in seen[0] and "privacy" in seen[0]


def test_missing_fixture_raises_file_not_found(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="Workload fixture not found"):
        adapter.load_workload_fixture(tmp_path / "missing.json")


def test_malformed_fixture_and_manifest_raise_value_error(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"wrong": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="workloads"):
        adapter.load_workload_fixture(bad)
    with pytest.raises(ValueError, match="non-empty"):
        adapter.run_preflight_audit_cli({})


def test_cli_timeout_crash_and_invalid_json_fail_clearly() -> None:
    def timeout_runner(cmd: List[str], timeout_s: float) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout_s)

    with pytest.raises(adapter.CloudPreflightBridgeError, match="timed out"):
        adapter.run_preflight_audit_cli({"a": 1}, timeout_s=0.1, runner=timeout_runner)

    def crash_runner(cmd: List[str], timeout_s: float) -> subprocess.CompletedProcess[str]:
        del timeout_s
        return subprocess.CompletedProcess(args=cmd, returncode=1, stdout="", stderr="boom")

    with pytest.raises(adapter.CloudPreflightBridgeError, match="code 1"):
        adapter.run_preflight_audit_cli({"a": 1}, runner=crash_runner)

    def bad_json_runner(cmd: List[str], timeout_s: float) -> subprocess.CompletedProcess[str]:
        del timeout_s
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="{broken", stderr="")

    with pytest.raises(adapter.CloudPreflightBridgeError, match="invalid JSON"):
        adapter.run_preflight_audit_cli({"a": 1}, runner=bad_json_runner)


def test_empty_workloads_boundary() -> None:
    report = adapter.gate_survey_workloads({"workloads": []}, runner=_mock_runner)
    assert report.rows_in == 0
    assert report.rows_allowed == 0
    assert report.rows_blocked == 0


def test_row_conservation_invariant() -> None:
    fixture = adapter.load_workload_fixture(_ROOT / "tests" / "fixtures" / "cloud_preflight_workloads.json")
    fixture["workloads"].append({"id": "", "manifest": {}})
    fixture["workloads"].append("not-a-dict")
    report = adapter.gate_survey_workloads(fixture, runner=_mock_runner)
    assert report.rows_rejected == 2
    assert report.rows_in == report.rows_allowed + report.rows_blocked + report.rows_rejected
