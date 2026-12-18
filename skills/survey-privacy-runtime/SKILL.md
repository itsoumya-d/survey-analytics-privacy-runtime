# Survey Analytics Privacy Runtime Skill

Use this skill from Claude Code, Codex, or Cursor whenever an engineer needs to verify country privacy thresholds, run cohort k-anonymity enforcement, score outputs against `data/rubric.json`, verify compliance lineage, or audit source freshness in `survey-analytics-privacy-runtime` without manually reading the README. Every step below runs deterministically against repository data and stops before writing any report or ledger file until the human user explicitly approves `--approve`.

## Workflow Steps

1. **Verify baseline unit suite**: confirm all country packs and core evaluators pass before inspecting cohorts.
   - Command: `pytest -v`
   - Good result: exits `0` with all existing tests passing and zero skipped assertions.

2. **Check regulatory watch freshness**: inspect `watch/latest.json` against the target country pack certification date.
   - Command: `PYTHONPATH=. python3 scripts/run_skill_pipeline.py check-freshness --country sg`
   - Good result: prints JSON with `"country": "sg"`, `"stale_warnings": []`, and exits `0`.

3. **Run k-anonymity enforcement on fixture cohorts**: evaluate demographic cohorts using `PrivacyEnforcer`.
   - Command: `PYTHONPATH=. python3 scripts/run_skill_pipeline.py enforce --input skills/survey-privacy-runtime/fixtures/cohort_responses.json`
   - Good result: prints JSON showing the 5-response cohort unredacted (`"is_anonymized": false`) and the 2-response sub-k cohort redacted (`"is_anonymized": true`).

4. **Run the verify-and-repair rubric benchmark**: score cohort payloads against `data/rubric.json` and check mechanical repair counts.
   - Command: `PYTHONPATH=. python3 scripts/run_skill_pipeline.py verify-repair`
   - Good result: exits `0` with `"baseline_passed": 2`, `"repaired_passed": 7`, and `"human_escalated": 3`.

5. **Run the compliance lineage DQC benchmark**: verify ODS -> CDM -> Mart row-count, watermark, and jurisdiction gates.
   - Command: `PYTHONPATH=. python3 -m src.survey_runtime.compliance_lineage`
   - Good result: exits `0` with `"baseline_passed": 4` and `"pipeline_passed": 12` out of `12` cases.

6. **Stop for approval before writing any output report**: writing files is refused unless `--approve` is explicitly provided after human confirmation.
   - Preview without writing: `PYTHONPATH=. python3 scripts/run_skill_pipeline.py write-report --input skills/survey-privacy-runtime/fixtures/cohort_responses.json --out /tmp/survey_report.json` (exits non-zero with `"APPROVAL_REQUIRED"` and writes nothing).
   - Approved write: `PYTHONPATH=. python3 scripts/run_skill_pipeline.py write-report --input skills/survey-privacy-runtime/fixtures/cohort_responses.json --out /tmp/survey_report.json --approve`
   - Good result: creates the report JSON only after `--approve` is explicitly granted.
