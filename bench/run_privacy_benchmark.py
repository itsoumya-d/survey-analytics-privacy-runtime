from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.survey_runtime.models import SurveyResponse
from src.survey_runtime.privacy import PrivacyEnforcer

AUTO_ENFORCED_METRICS = frozenset({
    "k_anonymity",
    "special_category_k",
    "internal_sharing_k",
    "cell_suppression",
    "outlier_record_suppression",
})


@dataclass(frozen=True)
class BenchmarkCase:
    case_id: str
    country: str
    count: int
    special_category: bool
    sharing_scope: str
    expected_anonymized: Optional[bool]
    expect_error: Optional[type[Exception]] = None
    override_k: Optional[int] = None


FIXED_CASES: List[BenchmarkCase] = [
    BenchmarkCase("us_k4_external", "us", 4, False, "external", True),
    BenchmarkCase("us_k5_external", "us", 5, False, "external", False),
    BenchmarkCase("au_k9_special", "au", 9, True, "external", True),
    BenchmarkCase("au_k10_special", "au", 10, True, "external", False),
    BenchmarkCase("ie_k9_special", "ie", 9, True, "external", True),
    BenchmarkCase("gb_k5_external", "gb", 5, False, "external", False),
    BenchmarkCase("in_k9_external", "in", 9, False, "external", True),
    BenchmarkCase("in_k10_external", "in", 10, False, "external", False),
    BenchmarkCase("nz_k5_external", "nz", 5, False, "external", True),
    BenchmarkCase("nz_k6_external", "nz", 6, False, "external", False),
    BenchmarkCase("sg_k3_internal", "sg", 3, False, "internal", False),
    BenchmarkCase("sg_k4_external", "sg", 4, False, "external", True),
    BenchmarkCase("nl_k15_special", "nl", 15, True, "external", True),
    BenchmarkCase("nl_k20_special", "nl", 20, True, "external", False),
    BenchmarkCase("de_k3_external", "de", 3, False, "external", False),
    BenchmarkCase("de_k5_special", "de", 5, True, "external", True),
    BenchmarkCase("invalid_sharing_scope_error", "sg", 5, False, "public", None, expect_error=ValueError),
    BenchmarkCase("invalid_k_threshold_error", "us", 5, False, "external", None, expect_error=ValueError, override_k=0),
]


def _make_responses(count: int, country: str) -> List[SurveyResponse]:
    return [
        SurveyResponse(
            response_id=f"r_{i}",
            survey_id="bench_survey",
            demographics={"country": country, "dept": "Eng"},
            scores={"engagement": 4.2},
        )
        for i in range(count)
    ]


def _run_naive_baseline(case: BenchmarkCase) -> bool:
    if case.expect_error is not None:
        return False
    return (case.count < 5) == bool(case.expected_anonymized)


def _run_pack_enforcer(case: BenchmarkCase, packs_dir: Optional[Path]) -> bool:
    if case.expect_error is not None:
        try:
            enforcer = PrivacyEnforcer(
                k_threshold=case.override_k,
                country=case.country,
                packs_dir=packs_dir,
            )
            enforcer.evaluate_cohort(
                {"country": case.country},
                _make_responses(case.count, case.country),
                is_special_category=case.special_category,
                sharing_scope=case.sharing_scope,
            )
        except case.expect_error:
            return True
        return False

    enforcer = PrivacyEnforcer(country=case.country, packs_dir=packs_dir)
    cohort = enforcer.evaluate_cohort(
        {"country": case.country, "dept": "Eng"},
        _make_responses(case.count, case.country),
        is_special_category=case.special_category,
        sharing_scope=case.sharing_scope,
    )
    return cohort.is_anonymized == bool(case.expected_anonymized)


def _discover_pack_controls(packs_dir: Path) -> List[Dict[str, Any]]:
    pack_files = sorted(packs_dir.glob("*/rules.json"))
    if not pack_files:
        raise ValueError(f"No country packs found in {packs_dir}")
    rows: List[Dict[str, Any]] = []
    for path in pack_files:
        data = json.loads(path.read_text(encoding="utf-8"))
        rules = data.get("rules", [])
        rows.append({
            "country": path.parent.name,
            "pack_date": data.get("checked_on", "unknown"),
            "rule_count": len(rules),
            "auto_enforced": sum(1 for r in rules if r.get("metric") in AUTO_ENFORCED_METRICS),
            "rules": [
                {
                    "id": r.get("id"),
                    "metric": r.get("metric"),
                    "threshold": r.get("threshold"),
                    "source_url": r.get("source_url"),
                }
                for r in rules
            ],
        })
    return rows


def evaluate_benchmark(packs_dir: Optional[Path] = None, iterations: int = 1000) -> Dict[str, Any]:
    root = Path(__file__).resolve().parents[1]
    resolved_packs_dir = packs_dir if packs_dir is not None else root / "data" / "packs"
    per_country = _discover_pack_controls(resolved_packs_dir)

    controls_total = sum(row["rule_count"] for row in per_country)
    enforcer_controls_checked = sum(row["auto_enforced"] for row in per_country)
    baseline_controls_checked = sum(
        1
        for row in per_country
        for r in row["rules"]
        if r.get("metric") == "k_anonymity" and int(r.get("threshold", 0)) == 5
    )

    case_results: List[Dict[str, Any]] = []
    for case in FIXED_CASES:
        base_ok = _run_naive_baseline(case)
        enf_ok = _run_pack_enforcer(case, resolved_packs_dir)
        case_results.append({
            "case_id": case.case_id,
            "country": case.country,
            "baseline_passed": base_ok,
            "enforcer_passed": enf_ok,
        })

    baseline_passed = sum(1 for r in case_results if r["baseline_passed"])
    enforcer_passed = sum(1 for r in case_results if r["enforcer_passed"])

    sg_enforcer = PrivacyEnforcer(country="sg", packs_dir=resolved_packs_dir)
    sample = _make_responses(10, "sg")
    latencies_ms: List[float] = []
    t_total_start = time.perf_counter()
    for _ in range(iterations):
        t0 = time.perf_counter()
        sg_enforcer.evaluate_cohort({"country": "sg", "dept": "Eng"}, sample)
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
    total_sec = max(time.perf_counter() - t_total_start, 1e-9)
    latencies_ms.sort()
    p95_idx = min(len(latencies_ms) - 1, math.ceil(len(latencies_ms) * 0.95) - 1)

    return {
        "controls_total": controls_total,
        "baseline_controls_checked": baseline_controls_checked,
        "enforcer_controls_checked": enforcer_controls_checked,
        "cases_total": len(FIXED_CASES),
        "baseline_passed": baseline_passed,
        "enforcer_passed": enforcer_passed,
        "iterations": iterations,
        "p95_ms": round(latencies_ms[p95_idx], 4),
        "cohorts_per_sec": round(iterations / total_sec, 1),
        "per_country": per_country,
        "case_results": case_results,
    }


def write_benchmark_report(output_path: Optional[Path] = None) -> Dict[str, Any]:
    root = Path(__file__).resolve().parents[1]
    target = output_path if output_path is not None else root / "results" / "privacy_benchmark.json"
    report = evaluate_benchmark()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    report = write_benchmark_report()
    print(
        f"controls_auto={report['enforcer_controls_checked']}/{report['controls_total']} "
        f"(baseline={report['baseline_controls_checked']}/{report['controls_total']}) | "
        f"cases={report['baseline_passed']}/{report['cases_total']} -> "
        f"{report['enforcer_passed']}/{report['cases_total']} | "
        f"p95_ms={report['p95_ms']} | cohorts_per_sec={report['cohorts_per_sec']}"
    )


if __name__ == "__main__":
    main()
