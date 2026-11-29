"""Tests for automated regulatory source watching and freshness detection."""

import json
from pathlib import Path
from scripts.watch import clean_html, compute_content_hash, check_sources
from src.survey_runtime.watch import load_source_freshness, check_rule_freshness
from src.survey_runtime.privacy import PrivacyEnforcer
from src.survey_runtime.models import SurveyResponse


def test_clean_html_strips_tags_and_whitespace():
    """Verify script, style, HTML tags, and extra spaces are stripped deterministically."""
    raw_html = """
    <html>
      <head>
        <title>Test Guidance</title>
        <style>body { font-size: 14px; }</style>
        <script>console.log("tracking");</script>
      </head>
      <body>
        <h1>HHS Guidance</h1>
        <p>Minimum cell count   is &nbsp; 5 respondents.</p>
      </body>
    </html>
    """
    cleaned = clean_html(raw_html)
    assert "Test Guidance" in cleaned
    assert "HHS Guidance" in cleaned
    assert "Minimum cell count is 5 respondents." in cleaned
    assert "font-size" not in cleaned
    assert "console.log" not in cleaned


def test_watch_detects_content_change_and_writes_diff(tmp_path: Path):
    """Fixture page with changed text triggers dated diff recording and updates latest.json."""
    lock_file = tmp_path / "sources.lock.json"
    watch_dir = tmp_path / "watch"
    url = "https://example.gov/privacy-rules"

    lock_file.write_text(json.dumps({
        "sources": [
            {"url": url, "country": "in", "title": "ABDM Policy"}
        ]
    }))

    # Initial run establishing baseline
    initial_html = "<html><body><h1>ABDM Baseline</h1><p>k=10 required</p></body></html>"
    res1 = check_sources(lock_file, watch_dir, date_str="2026-11-20", fetcher=lambda u: initial_html)
    assert res1["changes"] == 0
    assert (watch_dir / "latest.json").exists()

    # Second run with updated regulatory text
    updated_html = "<html><body><h1>ABDM Baseline</h1><p>k=15 required for minors</p></body></html>"
    res2 = check_sources(lock_file, watch_dir, date_str="2026-11-25", fetcher=lambda u: updated_html)
    assert res2["changes"] == 1

    diff_file = watch_dir / "in" / "2026-11-25.json"
    assert diff_file.exists()
    diff_data = json.loads(diff_file.read_text())
    assert diff_data["source_url"] == url
    assert diff_data["previous_hash"] != diff_data["new_hash"]
    assert any("k=15" in line for line in diff_data["diff_lines"])

    latest_data = json.loads((watch_dir / "latest.json").read_text())
    assert latest_data["sources"][url]["last_changed"] == "2026-11-25"


def test_watch_unchanged_content_writes_no_diff(tmp_path: Path):
    """Identical content hashes result in zero new change files written."""
    lock_file = tmp_path / "sources.lock.json"
    watch_dir = tmp_path / "watch"
    url = "https://example.gov/hipaa"

    lock_file.write_text(json.dumps({
        "sources": [{"url": url, "country": "us", "title": "HIPAA De-identification"}]
    }))

    html_payload = "<html><body><p>Cell threshold 5</p></body></html>"
    check_sources(lock_file, watch_dir, date_str="2026-11-20", fetcher=lambda u: html_payload)

    # Run again on a later date with unchanged content
    res = check_sources(lock_file, watch_dir, date_str="2026-11-28", fetcher=lambda u: html_payload)
    assert res["changes"] == 0
    assert not (watch_dir / "us" / "2026-11-28.json").exists()


def test_watch_network_error_handled_gracefully(tmp_path: Path):
    """Simulated network timeouts or 500 errors log status without raising or exiting non-zero."""
    lock_file = tmp_path / "sources.lock.json"
    watch_dir = tmp_path / "watch"
    url = "https://flaky-server.gov/guidance"

    lock_file.write_text(json.dumps({
        "sources": [{"url": url, "country": "ie", "title": "DPC Guidance"}]
    }))

    def failing_fetcher(u: str) -> str:
        raise ConnectionResetError("Connection reset by peer")

    res = check_sources(lock_file, watch_dir, date_str="2026-11-29", fetcher=failing_fetcher)
    assert res["status"] == "ok"
    assert res["errors"] == 1

    latest_data = json.loads((watch_dir / "latest.json").read_text())
    assert "error: Connection reset by peer" in latest_data["sources"][url]["status"]


def test_freshness_checker_warns_on_stale_pack(tmp_path: Path):
    """Pack certified date older than source change date emits actionable warning message."""
    watch_dir = tmp_path / "watch"
    watch_dir.mkdir(parents=True)
    latest_file = watch_dir / "latest.json"

    latest_file.write_text(json.dumps({
        "last_checked": "2026-11-29",
        "sources": {
            "https://abdm.gov.in/policy": {
                "country": "in",
                "title": "ABDM Policy",
                "last_changed": "2026-11-25"
            }
        }
    }))

    warnings = check_rule_freshness("in", pack_date_str="2026-11-20", watch_dir=watch_dir)
    assert len(warnings) == 1
    assert "Source freshness alert for [IN]" in warnings[0]
    assert "changed on 2026-11-25" in warnings[0]


def test_freshness_checker_silent_when_pack_is_newer(tmp_path: Path):
    """Pack certified on or after the latest upstream source change produces zero warnings."""
    watch_dir = tmp_path / "watch"
    watch_dir.mkdir(parents=True)
    latest_file = watch_dir / "latest.json"

    latest_file.write_text(json.dumps({
        "last_checked": "2026-11-29",
        "sources": {
            "https://dataprotection.ie/guidance": {
                "country": "ie",
                "title": "DPC Anonymisation",
                "last_changed": "2026-11-25"
            }
        }
    }))

    warnings = check_rule_freshness("ie", pack_date_str="2026-11-28", watch_dir=watch_dir)
    assert len(warnings) == 0


def test_privacy_enforcer_integrates_freshness_check(tmp_path: Path):
    """PrivacyEnforcer retains freshness warnings on instance without interrupting cohort evaluation."""
    watch_dir = tmp_path / "watch"
    watch_dir.mkdir(parents=True)
    latest_file = watch_dir / "latest.json"

    latest_file.write_text(json.dumps({
        "last_checked": "2026-11-29",
        "sources": {
            "https://abdm.gov.in/home/ndhm_policy": {
                "country": "in",
                "title": "ABDM Policy",
                "last_changed": "2026-11-30"  # Newer than 2026-11-28 pack date
            }
        }
    }))

    enforcer = PrivacyEnforcer(country="in", watch_dir=watch_dir)
    assert len(enforcer.freshness_warnings) >= 1
    assert "Source freshness alert" in enforcer.freshness_warnings[0]

    # Evaluation continues to operate accurately
    responses = [SurveyResponse(f"r_{i}", "s1", {"dept": "eng"}, {"score": 5.0}) for i in range(12)]
    cohort = enforcer.evaluate_cohort({"dept": "eng"}, responses)
    assert cohort.is_anonymized is False
    assert cohort.average_scores["score"] == 5.0
