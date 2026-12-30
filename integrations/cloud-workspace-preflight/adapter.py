"""Subprocess adapter calling cloud-workspace-preflight's public CLI to gate survey workloads."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional, Sequence

CliRunner = Callable[[List[str], float], subprocess.CompletedProcess[str]]
DEFAULT_PACKS = ("ai_platform", "privacy")


class CloudPreflightBridgeError(RuntimeError):
    """Raised when cloud-workspace-preflight CLI fails, times out, or emits invalid JSON."""


@dataclass(frozen=True)
class PreflightGateReport:
    """Outcome summary for a batch of survey analytics workloads."""

    rows_in: int
    rows_allowed: int
    rows_blocked: int
    rows_rejected: int
    flawed_total: int
    flawed_blocked: int
    allowed_ids: List[str]
    blocked_ids: List[str]
    rejected_ids: List[str]
    elapsed_ms: float


def load_workload_fixture(path: Path) -> Dict[str, Any]:
    """Load and validate a JSON fixture of survey analytics workspace manifests."""
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"Workload fixture not found: {target}")
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("workloads"), list):
        raise ValueError("Fixture must be a JSON object containing a 'workloads' list")
    return data


def _default_runner(cmd: List[str], timeout_s: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s, check=False)


def run_preflight_audit_cli(
    manifest: Dict[str, Any],
    packs: Sequence[str] = DEFAULT_PACKS,
    timeout_s: float = 10.0,
    runner: Optional[CliRunner] = None,
) -> Dict[str, Any]:
    """Invoke `python3 -m cloud_preflight.cli audit <manifest.json> --pack ...`."""
    if not isinstance(manifest, dict) or not manifest:
        raise ValueError("manifest must be a non-empty dict")
    if not packs:
        raise ValueError("At least one rule pack is required")
    exec_runner = runner or _default_runner
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", encoding="utf-8", delete=True) as tmp:
        json.dump(manifest, tmp)
        tmp.flush()
        cmd = [sys.executable, "-m", "cloud_preflight.cli", "audit", tmp.name]
        for pack in packs:
            cmd.extend(["--pack", pack])
        try:
            proc = exec_runner(cmd, timeout_s)
        except subprocess.TimeoutExpired as exc:
            raise CloudPreflightBridgeError(f"cloud_preflight CLI timed out after {timeout_s}s") from exc
        except OSError as exc:
            raise CloudPreflightBridgeError(f"Failed to launch cloud_preflight CLI: {exc}") from exc

    if proc.returncode not in (0, 2):
        raise CloudPreflightBridgeError(
            f"cloud_preflight CLI exited with code {proc.returncode}: {proc.stderr.strip()}"
        )
    try:
        parsed = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise CloudPreflightBridgeError(f"cloud_preflight CLI returned invalid JSON: {exc}") from exc
    if not isinstance(parsed, dict) or "findings" not in parsed:
        raise CloudPreflightBridgeError("cloud_preflight CLI JSON missing required 'findings' key")
    parsed.setdefault("exit_code", proc.returncode)
    return parsed


def gate_survey_workloads(
    fixture: Dict[str, Any],
    packs: Sequence[str] = DEFAULT_PACKS,
    runner: Optional[CliRunner] = None,
    timeout_s: float = 10.0,
) -> PreflightGateReport:
    """Audit each survey workload manifest via cloud-workspace-preflight before release."""
    if not isinstance(fixture, dict) or not isinstance(fixture.get("workloads"), list):
        raise ValueError("Fixture must be a dict containing a 'workloads' list")
    t0 = time.perf_counter()
    allowed_ids: List[str] = []
    blocked_ids: List[str] = []
    rejected_ids: List[str] = []
    flawed_total = 0
    flawed_blocked = 0

    for idx, item in enumerate(fixture["workloads"]):
        if not isinstance(item, dict):
            rejected_ids.append(f"invalid-{idx}")
            continue
        wid = str(item.get("id") or "").strip()
        manifest = item.get("manifest")
        if not wid or not isinstance(manifest, dict) or not manifest:
            rejected_ids.append(wid or f"invalid-{idx}")
            continue
        expected_allowed = item.get("expected_allowed")
        if expected_allowed is False:
            flawed_total += 1
        result = run_preflight_audit_cli(manifest, packs=packs, timeout_s=timeout_s, runner=runner)
        findings = result.get("findings") or []
        passed = result.get("exit_code") == 0 and len(findings) == 0
        if passed:
            allowed_ids.append(wid)
        else:
            blocked_ids.append(wid)
            if expected_allowed is False:
                flawed_blocked += 1

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return PreflightGateReport(
        rows_in=len(fixture["workloads"]),
        rows_allowed=len(allowed_ids),
        rows_blocked=len(blocked_ids),
        rows_rejected=len(rejected_ids),
        flawed_total=flawed_total,
        flawed_blocked=flawed_blocked,
        allowed_ids=allowed_ids,
        blocked_ids=blocked_ids,
        rejected_ids=rejected_ids,
        elapsed_ms=elapsed_ms,
    )
