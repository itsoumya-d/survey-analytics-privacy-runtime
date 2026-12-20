import json
from pathlib import Path

import pytest

from bench.run_privacy_benchmark import (
    evaluate_benchmark,
    write_benchmark_report,
)


def test_benchmark_discovers_all_country_pack_controls():
    report = evaluate_benchmark()
    countries = {row["country"] for row in report["per_country"]}
    assert countries == {"au", "de", "gb", "ie", "in", "nl", "nz", "sg", "us"}
    assert report["controls_total"] == 32
    assert report["baseline_controls_checked"] < report["enforcer_controls_checked"]
    assert report["enforcer_controls_checked"] > 0


def test_benchmark_measures_baseline_vs_pack_enforcer():
    report = evaluate_benchmark()
    assert report["cases_total"] == 18
    assert report["baseline_passed"] < report["cases_total"]
    assert report["enforcer_passed"] == report["cases_total"]
    assert report["p95_ms"] >= 0.0
    assert report["cohorts_per_sec"] > 0.0


def test_benchmark_enforces_special_category_and_internal_sharing_rules():
    report = evaluate_benchmark()
    by_case = {row["case_id"]: row for row in report["case_results"]}
    assert by_case["in_k9_external"]["baseline_passed"] is False
    assert by_case["in_k9_external"]["enforcer_passed"] is True
    assert by_case["sg_k3_internal"]["baseline_passed"] is False
    assert by_case["sg_k3_internal"]["enforcer_passed"] is True
    assert by_case["nl_k15_special"]["baseline_passed"] is False
    assert by_case["nl_k15_special"]["enforcer_passed"] is True
    assert by_case["de_k3_external"]["baseline_passed"] is False
    assert by_case["de_k3_external"]["enforcer_passed"] is True


def test_benchmark_rejects_invalid_sharing_scope_and_k_threshold():
    report = evaluate_benchmark()
    by_case = {row["case_id"]: row for row in report["case_results"]}
    assert by_case["invalid_sharing_scope_error"]["enforcer_passed"] is True
    assert by_case["invalid_k_threshold_error"]["enforcer_passed"] is True


def test_benchmark_detects_missing_or_empty_pack_dir(tmp_path: Path):
    with pytest.raises(ValueError, match="No country packs found"):
        evaluate_benchmark(packs_dir=tmp_path)


def test_benchmark_writes_results_artifact_matching_schema(tmp_path: Path):
    out_file = tmp_path / "privacy_benchmark.json"
    report = write_benchmark_report(output_path=out_file)
    assert out_file.exists()
    loaded = json.loads(out_file.read_text(encoding="utf-8"))
    assert loaded["enforcer_passed"] == report["enforcer_passed"]
    assert loaded["controls_total"] == 32
    for row in loaded["per_country"]:
        assert row["rules"]
        assert all(rule.get("source_url") for rule in row["rules"])
