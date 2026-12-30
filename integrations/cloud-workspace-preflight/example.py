"""Runnable end-to-end fixture combining cloud-workspace-preflight CLI with privacy workload gating."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from typing import List

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from adapter import gate_survey_workloads, load_workload_fixture  # noqa: E402


def _fixture_cli_runner(cmd: List[str], timeout_s: float) -> subprocess.CompletedProcess[str]:
    """Offline CLI contract runner used when sibling cloud-workspace-preflight is not installed."""
    del timeout_s
    manifest_path = Path(cmd[cmd.index("audit") + 1])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    findings: List[dict] = []
    if manifest.get("public_ingress") is True:
        findings.append({"rule": "no_public_ingress", "severity": "critical"})
    if manifest.get("llm_proxy_auth") is False:
        findings.append({"rule": "llm_proxy_requires_auth", "severity": "critical"})
    if manifest.get("pii_redaction") is False:
        findings.append({"rule": "pii_redaction_enabled", "severity": "critical"})
    if manifest.get("encrypted_storage") is False:
        findings.append({"rule": "encrypted_storage_required", "severity": "critical"})
    code = 2 if findings else 0
    return subprocess.CompletedProcess(
        args=cmd,
        returncode=code,
        stdout=json.dumps({"score": 0 if findings else 100, "findings": findings}),
        stderr="",
    )


def main() -> int:
    fixture = load_workload_fixture(_ROOT / "tests" / "fixtures" / "cloud_preflight_workloads.json")
    report = gate_survey_workloads(fixture, runner=_fixture_cli_runner)
    assert report.rows_in == report.rows_allowed + report.rows_blocked + report.rows_rejected
    print(
        json.dumps(
            {
                "rows_in": report.rows_in,
                "rows_allowed": report.rows_allowed,
                "rows_blocked": report.rows_blocked,
                "rows_rejected": report.rows_rejected,
                "flawed_blocked_before": f"0/{report.flawed_total}",
                "flawed_blocked_after": f"{report.flawed_blocked}/{report.flawed_total}",
                "elapsed_ms": report.elapsed_ms,
                "blocked_ids": report.blocked_ids,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
