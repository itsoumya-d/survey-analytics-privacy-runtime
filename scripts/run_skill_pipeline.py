#!/usr/bin/env python3
"""Thin CLI wrapper exposing survey-analytics-privacy-runtime workflows to coding-agent skills."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.survey_runtime.models import SurveyResponse
from src.survey_runtime.privacy import PrivacyEnforcer
from src.survey_runtime.verify_repair import run_verify_repair_benchmark


def _load_fixture(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Fixture file not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("cohorts"), list) or len(data["cohorts"]) == 0:
        raise ValueError("Fixture JSON must define a non-empty 'cohorts' list")
    return data


def _evaluate_fixture(path: Path) -> Dict[str, Any]:
    payload = _load_fixture(path)
    country = str(payload.get("country", "us")).strip().lower() or "us"
    enforcer = PrivacyEnforcer(country=country)
    evaluated: List[Dict[str, Any]] = []
    for entry in payload["cohorts"]:
        if not isinstance(entry, dict):
            raise ValueError("Each cohort entry must be a JSON object")
        survey_id = str(entry.get("survey_id", "survey")).strip() or "survey"
        demo = dict(entry.get("demographics") or {})
        raw_resps = entry.get("responses")
        if not isinstance(raw_resps, list):
            raise ValueError("Each cohort must define a 'responses' list")
        responses = [
            SurveyResponse(
                response_id=str(r["response_id"]),
                survey_id=survey_id,
                demographics=demo,
                scores={str(k): float(v) for k, v in dict(r.get("scores") or {}).items()},
            )
            for r in raw_resps
        ]
        res = enforcer.evaluate_cohort(demo, responses)
        evaluated.append(asdict(res))
    return {"country": enforcer.country, "k_threshold": enforcer.k_threshold, "cohorts": evaluated}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="run_skill_pipeline")
    sub = parser.add_subparsers(dest="cmd", required=True)

    cf = sub.add_parser("check-freshness", help="Check country pack freshness against watch/latest.json")
    cf.add_argument("--country", required=True, help="Two-letter country pack code")

    enf = sub.add_parser("enforce", help="Evaluate fixture cohorts against country k-anonymity rules")
    enf.add_argument("--input", type=Path, required=True, help="Path to cohort fixture JSON")

    sub.add_parser("verify-repair", help="Run rubric verify-and-repair benchmark")

    wr = sub.add_parser("write-report", help="Write enforcement JSON output (requires --approve)")
    wr.add_argument("--input", type=Path, required=True, help="Path to cohort fixture JSON")
    wr.add_argument("--out", type=Path, required=True, help="Output JSON report path")
    wr.add_argument("--approve", action="store_true", help="Explicit human approval before writing files")

    args = parser.parse_args(argv)
    try:
        if args.cmd == "check-freshness":
            enforcer = PrivacyEnforcer(country=args.country)
            out = {
                "country": enforcer.country,
                "pack_date": enforcer.pack_date,
                "k_threshold": enforcer.k_threshold,
                "stale_warnings": enforcer.freshness_warnings,
            }
            print(json.dumps(out, indent=2))
            return 0
        if args.cmd == "enforce":
            print(json.dumps(_evaluate_fixture(args.input), indent=2))
            return 0
        if args.cmd == "verify-repair":
            summary = run_verify_repair_benchmark()
            print(json.dumps(asdict(summary), indent=2))
            return 0
        if args.cmd == "write-report":
            report = _evaluate_fixture(args.input)
            if not args.approve:
                print(json.dumps({"error": "APPROVAL_REQUIRED", "message": "Pass --approve to write output file"}), file=sys.stderr)
                return 2
            if not args.out.parent.exists():
                raise FileNotFoundError(f"Output directory not found: {args.out.parent}")
            args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
            print(json.dumps({"written": str(args.out), "cohorts": len(report["cohorts"])}))
            return 0
    except Exception as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}), file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
