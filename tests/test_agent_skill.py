import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "run_skill_pipeline.py"
FIXTURE = ROOT / "skills" / "survey-privacy-runtime" / "fixtures" / "cohort_responses.json"
SKILL_MD = ROOT / "skills" / "survey-privacy-runtime" / "SKILL.md"
README_MD = ROOT / "README.md"


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )


def test_skill_commands_execute_end_to_end_on_fixture() -> None:
    fresh = _run("check-freshness", "--country", "sg")
    assert fresh.returncode == 0, fresh.stderr
    assert json.loads(fresh.stdout)["country"] == "sg"

    enf = _run("enforce", "--input", str(FIXTURE))
    assert enf.returncode == 0, enf.stderr
    cohorts = json.loads(enf.stdout)["cohorts"]
    assert len(cohorts) == 2
    assert cohorts[0]["is_anonymized"] is False
    assert cohorts[1]["is_anonymized"] is True

    vr = _run("verify-repair")
    assert vr.returncode == 0, vr.stderr
    assert json.loads(vr.stdout)["repaired_passed"] == 7

    lin = subprocess.run(
        [sys.executable, "-m", "src.survey_runtime.compliance_lineage"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert lin.returncode == 0, lin.stderr
    assert "guarded=12/12 (1.0)" in lin.stdout


def test_empty_and_malformed_fixture_rejected(tmp_path: Path) -> None:
    empty = tmp_path / "empty.json"
    empty.write_text("{}", encoding="utf-8")
    r1 = _run("enforce", "--input", str(empty))
    assert r1.returncode != 0
    assert "cohorts" in (r1.stdout + r1.stderr).lower()

    bad = tmp_path / "bad.json"
    bad.write_text('{"country": "sg", "cohorts": "not-a-list"}', encoding="utf-8")
    r2 = _run("enforce", "--input", str(bad))
    assert r2.returncode != 0


def test_missing_fixture_file_dependency_failure(tmp_path: Path) -> None:
    r = _run("enforce", "--input", str(tmp_path / "missing.json"))
    assert r.returncode != 0
    assert "not found" in (r.stdout + r.stderr).lower()


def test_boundary_country_code_and_unknown_pack() -> None:
    r_bad = _run("check-freshness", "--country", "xx")
    assert r_bad.returncode != 0


def test_write_report_blocks_without_approve_and_succeeds_with_approve(tmp_path: Path) -> None:
    out_file = tmp_path / "report.json"
    blocked = _run("write-report", "--input", str(FIXTURE), "--out", str(out_file))
    assert blocked.returncode != 0
    assert "APPROVAL_REQUIRED" in (blocked.stdout + blocked.stderr)
    assert not out_file.exists()

    ok = _run("write-report", "--input", str(FIXTURE), "--out", str(out_file), "--approve")
    assert ok.returncode == 0, ok.stderr
    assert out_file.exists()
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert len(payload["cohorts"]) == 2


def test_skill_markdown_and_readme_sections_complete() -> None:
    skill_text = SKILL_MD.read_text(encoding="utf-8")
    for token in ("1.", "2.", "3.", "4.", "5.", "6.", "scripts/run_skill_pipeline.py", "--approve"):
        assert token in skill_text
    readme_text = README_MD.read_text(encoding="utf-8")
    assert "Use it from an agent" in readme_text
    assert "skills/survey-privacy-runtime/SKILL.md" in readme_text
