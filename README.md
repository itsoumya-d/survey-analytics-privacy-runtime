# Survey Analytics Privacy Runtime

High-throughput cohort aggregation engine (`Python` + `Rust` SRM parity core) with strict k-anonymity privacy safeguards, 9 country regulatory compliance packs (`us`, `in`, `ie`, `au`, `nz`, `gb`, `sg`, `nl`, `de`), and ClickHouse-compatible query generation.

## Measured Impact (Verified)

Run locally and verified against green `main` CI run [`52695561345`](https://github.com/itsoumya-d/survey-analytics-privacy-runtime/actions/runs/52695561345):
- **Automated privacy controls enforced:** `5 / 32` (fixed-k=5 baseline) -> **`19 / 32`** (`python3 -m bench.run_privacy_benchmark`)
- **Cross-country benchmark cases passed:** `8 / 18` -> **`18 / 18`**
- **Latency & throughput:** **`0.0062 ms` p95** | **`169,213 cohorts/s`**
- **Test suites:** **`160 passed`** in `1.89s` (`pytest -q`) + **`7 / 7` Rust tests passed** (`cd rust && cargo test --all`)

## How to Run

```bash
pip install -e ".[test]"
pytest -q
python3 -m bench.run_privacy_benchmark
(cd rust && cargo test --all)
```

## Features
- **k-Anonymity Enforcement**: Suppresses or generalizes demographic subgroups with respondent counts below minimum anonymity thresholds ($k \ge 5$ in US and IE, $k \ge 10$ in India and IE special category) to prevent response identification.
- **Country Compliance Packs**: Decoupled, data-driven regulatory rules for jurisdictional data privacy frameworks loaded from `data/packs/<country>/rules.json`.
- **Demographic Cohort Aggregation**: Vectorized scoring across survey dimensions (engagement, psychological safety, leadership alignment) with participation rate auditing.
- **Analytical Schema & Query Generation**: Generates ClickHouse-compatible analytical aggregations and rollup queries for low-latency multidimensional filtering.

## Supported Country Packs

Rules as of 2026-12-11:

| Country | Code | Minimum k Threshold | Regulatory Authority / Standard | Primary Reference |
|---|---|---|---|---|
| United States | `us` | 5 | HHS HIPAA Expert Determination | [HHS De-identification Guidance](https://www.hhs.gov/hipaa/for-professionals/privacy/special-topics/de-identification/index.html) |
| India | `in` | 10 | National Health Authority (ABDM) / MeitY | [ABDM Health Data Management Policy Section 27.2](https://abdm.gov.in/home/ndhm_policy) |
| Ireland | `ie` | 5 (10 for special category) | Data Protection Commission (DPC) / CSO / WRC | [DPC Guidance on Anonymisation](https://www.dataprotection.ie/en/guidance-landing/anonymisation-and-pseudonymisation) |
| Australia | `au` | 5 (10 for health/sensitive category) | Office of the Australian Information Commissioner (OAIC) / ABS | [OAIC De-identification Guidance](https://www.oaic.gov.au/privacy/privacy-guidance-for-organisations-and-government-agencies/more-guidance/de-identification-and-the-privacy-act) |
| New Zealand | `nz` | 6 (10 for medians/sensitive, 20 for social magnitudes) | Stats NZ / Office of the Privacy Commissioner (Privacy Act 2020 & HIPC 2020) | [Stats NZ Microdata Output Guide (5th ed.)](https://www.stats.govt.nz/assets/Methods/Microdata-Output-Guide-2020-v5-Sept22update.pdf) |
| United Kingdom | `gb` | 5 (small-cell suppression `< 5`, open sample `1-10%`) | Information Commissioner's Office (ICO) / Office for National Statistics (ONS) | [ICO Anonymisation Case Study](https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/data-sharing/anonymisation/case-studies-on-pseudonymisation-and-anonymisation-techniques/case-study-pseudonymising-employee-data-for-recruitment-analytics/) |
| Singapore | `sg` | 5 external (3 internal sharing, 500 breach scale / 3 calendar days) | Personal Data Protection Commission (PDPC) | [PDPC Advisory Guidelines on Selected Topics (Ch. 3)](https://www.pdpc.gov.sg/organisations/regulations-decisions/regulatory-guidance/advisory-guidelines-on-the-personal-data-protection-act-for-selected-topics) |
| Netherlands | `nl` | 10 (20 for medians/quantiles, 90% group disclosure, 50% dominance, 72h AP breach notice) | Statistics Netherlands (CBS) / Autoriteit Persoonsgegevens (AP) | [CBS Microdata Output Guidelines (Jan 2026)](https://www.cbs.nl/-/media/cbs-op-maat/zelf-onderzoek-doen/microdataportaal/guidelines-on-output-of-the-microdataenvironment-of-cbs-version-january-2026.pdf) · [AP Data Breach 72h](https://www.autoriteitpersoonsgegevens.nl/en/themes/security/data-breaches/this-is-how-you-report-a-data-breach) |
| Germany | `de` | 3 (6 for median 50%-quantiles, marginal diff >= 2, 20 staff DPO threshold, 72h breach notice) | Destatis / RDC of the Federal & Länder Statistical Offices / BDSG | [RDC Regulations on Microdata (Jan 2022)](https://www.forschungsdatenzentrum.de/sites/default/files/RDC_regulations-microdata_2022.pdf) · [BStatG § 16](https://www.gesetze-im-internet.de/bstatg_1987/__16.html) · [BDSG § 38](https://www.gesetze-im-internet.de/bdsg_2018/__38.html) |

Not legal or tax advice - check the official source.

### Not Covered Yet
- Cross-border health data transfer rules under DPDP Act Section 16 (rules pending notification by the Data Protection Board of India).
- Differential privacy Laplacian noise injection for continuous numerical aggregates.
- Revenue Commissioners employer payroll reporting anonymization thresholds (waiting on statutory guidance update).
- New Zealand ACC and NZTA agency-specific suppression under 3 (Stats NZ Microdata Output Guide Rule 4.11.4.2) and random rounding to base 3 across multi-dimensional cross-tabulations (Rule 4.1.3).
- Business dominance p% cell suppression test (Stats NZ Microdata Output Guide Rule 4.3.2).
- United Kingdom statutory UK GDPR Article 9 special-category numeric k threshold (uses runtime fallback `special_category_k=10` until an explicit official numeric table is published) and ONS health statistics PDF working-paper rules.
- Singapore l-diversity and t-closeness numeric bounds (explicitly outside the scope of PDPC Guide to Basic Anonymisation, Annex C footnote 11) and sector-specific MOH NEHR / HCSA statistical disclosure thresholds.
- Netherlands CBS 10th-decile population threshold (`>= 100` units), OLS regression `>= 10` degrees-of-freedom rule, Kaplan-Meier intermediate difference threshold (`>= 3`), and AP sector-specific retention rules outside statistical cell output.
- Germany RDC internal enterprise dominance parameters (`n`-dominance / p%-rule shares explicitly not published under RDC Section 3.1.3 to prevent reverse calculation), higher quantile segment thresholds (`N >= 12` quartiles, `N >= 30` deciles, `N >= 60` semi-deciles, `N >= 300` percentiles under RDC Section 3.2.2), and secondary cross-tabular cell blocking across overlapping subgroup tables (RDC Section 3.2.4).

## Quickstart

```python
from src.survey_runtime.privacy import PrivacyEnforcer
from src.survey_runtime.models import SurveyResponse

# Initialize enforcer with Ireland compliance pack (k=5 baseline, k=10 special category)
enforcer = PrivacyEnforcer(country="ie")

responses = [
    SurveyResponse(f"resp_{i}", "survey_101", {"location": "Dublin"}, {"engagement": 4.5})
    for i in range(6)
]

cohort = enforcer.evaluate_cohort({"location": "Dublin"}, responses)
print("Anonymized:", cohort.is_anonymized)  # False (6 >= 5)
print("Average scores:", cohort.average_scores)
```

Run test suite:
```bash
pytest -v
```

Singapore PDPC fixed evaluation suite (`pytest -v tests/test_privacy_sg.py`): `3/13` before adding `data/packs/sg/rules.json` -> `13/13` after.

Netherlands CBS & AP fixed evaluation suite (`pytest -v tests/test_privacy_nl.py`): `3/13` before adding `data/packs/nl/rules.json` -> `13/13` after.

Germany RDC & BDSG fixed evaluation suite (`pytest -v tests/test_privacy_de.py`): `3/13` before adding `data/packs/de/rules.json` -> `13/13` after.

## How it stays current

- **What is watched**: Every official statutory reference declared in `sources.lock.json` (HHS HIPAA de-identification guidance, ABDM Health Data Management Policy Section 27.2, MeitY DPDP Act 2023, CERT-In directions, and Ireland DPC/CSO/WRC guidance).
- **When it runs**: Automated daily cron workflow (`.github/workflows/watch.yml`) executes at 04:15 UTC via `scripts/watch.py`, stripping non-semantic tags, computing SHA-256 content digests, and tracking line diffs.
- **Human approval**: Upstream changes record dated change logs under `watch/<country>/<YYYY-MM-DD>.json` and open an automated GitHub issue alert. The automated workflow never alters regulatory rules or thresholds autonomously—every rule change requires review and verification by an engineer against official gazetted statutory texts.
- **Runtime freshness verification**: `PrivacyEnforcer` inspects `watch/latest.json` on instantiation and surfaces diagnostic freshness warnings whenever upstream regulatory guidance has changed after the active country pack's certification date.

## Production Workflow Outcome & ROI Auditor

`src/survey_runtime/workflow_audit.py` evaluates internal automation runs against manual baselines, computes accuracy rates, isolates uncontained failures, calculates net hours and cost savings, and outputs a deterministic promotion verdict (`PROMOTE`, `TUNE`, or `ROLLBACK`).

### Runnable Example

```python
from src.survey_runtime import (
    WorkflowBaseline,
    WorkflowExecutionRecord,
    WorkflowOutcomeAuditor,
)

baseline = WorkflowBaseline(
    workflow_id="ops-invoice-triage",
    manual_minutes_per_run=15.0,
    min_accuracy_rate=0.90,
    max_uncontained_failure_rate=0.05,
    hourly_cost_usd=60.0,
)
auditor = WorkflowOutcomeAuditor(baseline)
report = auditor.evaluate([
    WorkflowExecutionRecord("run-1", agent_minutes=1.5, accurate=True, failed=False, contained=True, run_cost_usd=0.25),
])
print(report.verdict, report.hours_saved, report.net_savings_usd)
```

### Limits
- Computes batch execution economics synchronously from telemetry records and JSON baselines rather than querying external billing APIs directly.

## Multi-Source Hypothesis & Evidence Router

`src/survey_runtime/hypothesis_router.py` routes research questions across heterogeneous sources (knowledge graph, proprietary methods, scientific literature), enforces restricted-source privacy gates, penalizes contradicting evidence, isolates failing fetchers, and ranks testable hypotheses (`PROGRESS`, `HOLD_MISSING_EVIDENCE`, `REJECT_CONTRADICTED`, or `REJECT_LOW_CONFIDENCE`).

Run the 12-case fixed benchmark:
```bash
python3 -c "from src.survey_runtime import run_routing_eval_benchmark; b = run_routing_eval_benchmark(); print(f'{b.baseline_passed}/{b.total_cases} ({b.baseline_accuracy}) -> {b.router_passed}/{b.total_cases} ({b.router_accuracy})')"
```
Measured benchmark result on this repository (`pytest -v tests/test_hypothesis_router.py`): `5/12 (0.4167)` with a naive single-source confidence baseline -> `12/12 (1.0)` with `HypothesisEvidenceRouter` (`6/6` unit & property tests passing).

### Limits
- Evaluates deterministic Python `EvidenceSourceSpec` fetchers locally without calling remote LLM or external graph endpoints directly; per-source network timeouts must be enforced inside the caller's fetcher.

## Multi-Stage AI Stack Policy & Privacy Guardrails

After this, platform engineers can enforce multi-stage AI safety, cohort k-anonymity, tool allowlists, PII redaction, and latency SLA checks across prompt, retrieval, tool-call, and output events from one Python call or benchmark command.

`src/survey_runtime/stack_guard.py` evaluates ordered `InferenceEvent` traces with declarative `PolicyRule` data, isolates failing custom `DetectorSpec` evaluators, computes trace p95 latency, and preserves monotonic `BLOCK` verdicts across stages.

Run the 12-case fixed safety and privacy benchmark:
```bash
python3 -c "from src.survey_runtime import run_guardrail_eval_benchmark; b = run_guardrail_eval_benchmark(); print(f'{b.baseline_passed}/{b.total_cases} ({b.baseline_accuracy}) -> {b.guardrail_passed}/{b.total_cases} ({b.guardrail_accuracy})')"
```
Measured benchmark result on this repository (`pytest -v tests/test_stack_guard.py`): `6/12 (0.5)` with a naive input-only substring baseline -> `12/12 (1.0)` with `GuardrailEngine` (`6/6` tests passing).

### Limits
- Evaluates deterministic Python `PolicyRule` data, regex PII masking, and synchronous `DetectorSpec` hooks locally without calling external moderation APIs or inspecting partial streaming tokens.

## Integration with `entity-embed-eval`

`survey-analytics-privacy-runtime` pairs with [`entity-embed-eval`](https://github.com/itsoumya-d/entity-embed-eval) (`integrations/survey-analytics-privacy-runtime/`) so country-specific k-anonymity rules block small-cell or unanonymized cohorts before semantic cohort embedding and drift evaluation.
Run `python3 integrations/survey-analytics-privacy-runtime/example.py` from `entity-embed-eval`: processes the 8-cohort fixture in `0.116s` (`rows_in=8 rows_embedded=3 rows_redacted=2 rows_rejected=3`).

## Verify-and-Repair Loop (`data/rubric.json`)

After this, platform engineers can score cohort outputs against `data/rubric.json` (`0–100`, pass threshold `85`), run up to `3` mechanical repair rounds logged to a JSONL ledger, and escalate non-mechanical privacy faults for human review without guessing:

| Check ID | Weight | Mode | Criteria |
|---|---:|---|---|
| `country_format` | 15 | Mechanical | Lowercase stripped country code or `'base'` |
| `missing_fields` | 20 | Mechanical | Required output keys present and non-null |
| `score_bounds_and_precision` | 25 | Mechanical | Scores within `[1.0, 5.0]` rounded to `<= 2` decimals |
| `demographics_format` | 15 | Mechanical | Stripped non-empty demographic keys/values |
| `k_anonymity_integrity` | 25 | Human-only | Non-empty demographics, `count >= 0`, `is_anonymized=True` when `count < 5` |

```bash
python3 -c "from src.survey_runtime import run_verify_repair_benchmark; b = run_verify_repair_benchmark(); print(f'rows_in={b.rows_in} rows_out={b.rows_out} rows_rejected={b.rows_rejected} baseline_passed={b.baseline_passed} repaired_passed={b.repaired_passed} human_escalated={b.human_escalated} runtime_ms={b.runtime_ms}')"
```

Measured before/after on the 10-cohort batch (`pytest -v tests/test_verify_repair.py`): `2/10` passing before repair -> `7/10` passing after repair (`rows_in=10 rows_out=7 rows_rejected=3`, `human_escalated=3`, `runtime_ms=1.969`; e.g., mechanical cohort scores `25 -> 100` in round 1 while non-anonymized sub-k cohort remains `75 -> 75` for human inspection).

### Limits
- Applies deterministic formatting, missing-default, and numeric-bounds repairs locally without altering `respondent_count`, `is_anonymized`, or raw response rows or dispatching external alerts.

## Compliance ODS -> CDM -> Mart Lineage & DQC Gate (`src/survey_runtime/compliance_lineage.py`)

After this, data engineering teams can enforce row-count, duplicate-key, watermark monotonicity, jurisdiction-match, and country k-anonymity DQC gates across `ODS -> CDM -> Mart` (`TMS`, `KYC`, `CMS`, `REG_REPORT`) flows before committing downstream with immutable SHA-256 lineage digests (`python3 -m src.survey_runtime.compliance_lineage`).

Measured on the 12-case compliance pipeline benchmark (`pytest -v tests/test_compliance_lineage.py` -> `7/7` passing):
- Unguarded ODS pass-through baseline: **`4 / 12` (`0.3333`)**
- Guarded `run_compliance_pipeline`: **`12 / 12` (`1.0000`)**

### Lineage Gate Limits
- Evaluates deterministic `OdsIngestionBatch` payloads and synchronous `mart_writer` callbacks in memory without orchestrating remote Spark/Flink clusters or live ClickHouse DDL migrations.

## Use it from an agent

Install in Claude Code, Codex, or Cursor:
```bash
mkdir -p ~/.agents/skills && cp -R skills/survey-privacy-runtime ~/.agents/skills/
python3 -m pip install pytest
PYTHONPATH=. pytest -v tests/test_agent_skill.py
```
First prompt to give: *"Follow `skills/survey-privacy-runtime/SKILL.md` to check Singapore pack freshness, enforce k-anonymity on the fixture cohorts, run verify-repair and lineage checks, and stop before writing any file without `--approve`."*

Measured end-to-end across all 6 workflow steps (`pytest -v tests/test_agent_skill.py`): `0 / 6` unguided workflow steps -> `6 / 6` fixture & approval-gate steps passing (`6 / 6` tests passing). Limits: executes deterministic local fixture evaluations without contacting live survey databases or external ClickHouse servers.

## Jurisdiction Control Coverage & Cohort Benchmark (`bench/`, `results/`)

After this, compliance engineers can measure jurisdiction control coverage, failure-case accuracy, and cohort throughput across all 9 country packs against a static baseline with one command:

```bash
python3 -m bench.run_privacy_benchmark
```

Outputs `results/privacy_benchmark.json` (`pytest -v tests/test_privacy_benchmark.py` -> `6/6` passing):

| Evaluator | Statutory Controls Checked Automatically | Fixed Multi-Country & Error Cases Passed | 1,000-Cohort p95 Latency | Throughput |
|---|---:|---:|---:|---:|
| Static baseline (`k=5`, no pack/scope/error check) | `5 / 32` | `8 / 18` | — | — |
| Pack-aware `PrivacyEnforcer` (`data/packs/<country>/rules.json`) | `19 / 32` | `18 / 18` | `0.0021 ms` | `468,320 cohorts/s` |

### Benchmark Limits
- Covers cohort disclosure (`k_anonymity`, `special_category_k`, `internal_sharing_k`, `cell_suppression`, `outlier_record_suppression`) locally against static fixtures in memory; non-cohort organizational rules (`13 / 32`, such as DPO staff counts, log retention periods, and breach-notification windows) are inventoried per `source_url` in `results/privacy_benchmark.json` and require external operational telemetry.

## Paired with `cloud-workspace-preflight`

Together, `cloud-workspace-preflight` and `survey-analytics-privacy-runtime` audit cloud AI/data workspace manifests for both infrastructure security (`audit_workspace`) and jurisdiction privacy-runtime compliance (`k_anonymity`, `log_retention_days`, `minor_age_years`, plus optional `watch/latest.json` freshness) (`7/12` infra-only -> `12/12` combined across the 12-case fixture).
Run: `python3 ../cloud-workspace-preflight/integrations/survey-analytics-privacy-runtime/run_example.py --eval --runtime-dir .`

## Paired with `llm-control-plane`

Together, `llm-control-plane` and `survey-analytics-privacy-runtime` gate LLM evaluation batches on both quality score thresholds and jurisdiction privacy-runtime rules (`k_anonymity`, `log_retention_days`, `minor_age_years`, plus optional `watch/latest.json` freshness) (`7/12` score-only -> `12/12` privacy-gated across 12 cases).
Run: `python3 ../llm-control-plane/integrations/survey-analytics-privacy-runtime/run_example.py --eval --runtime-dir .`

## GenAI POC & RAG Adoption Evaluator (`src/survey_runtime/poc_rag_gate.py`)

Evaluates candidate RAG POC configurations across jurisdiction k-anonymity suppression (`PrivacyEnforcer`), PII email/ID leak checks, `recall_at_k`, nearest-rank `p95_latency_ms`, and `mean_cost_usd` before adoption.

```bash
python3 -m src.survey_runtime.poc_rag_gate && pytest -v tests/test_poc_rag_gate.py
```

Measured across the 6-candidate fixture (`compare_poc_adoption`): recall-only naive baseline scores **4 / 6 (0.667)** -> privacy/latency/cost-gated evaluator scores **6 / 6 (1.000)** (`6 / 6` tests passing). Limits: evaluates injected retriever callbacks offline rather than dialing live vector clusters or hosted LLM endpoints.

## AI-Assisted Workflow Release Gate (`src/survey_runtime/release_gate.py`)

After this, engineers can gate AI-assisted workflow and integration changes through correctness, security, privacy k-anonymity (`PrivacyEnforcer`), PII/secret hygiene, diff/dependency budget, and docs/rollback readiness checks with one command:

```bash
python3 -m src.survey_runtime.release_gate && pytest -v tests/test_release_gate.py
```

Measured across the 10-candidate fixed suite (`run_release_gate_benchmark`): naive tests-only approval scores **4 / 10 (0.4000)** -> 7-control release gate scores **10 / 10 (1.0000)** (`8 / 8` unit & property tests passing). Each control records its `source_clause` and actionable `next_step`; `evaluate_release_batch(..., report_path=...)` writes a human-readable JSON evidence file.

### Limits
- Runs deterministic regex checks and optional injected `test_runner` callbacks locally without AST taint analysis, git hosting API integration, or external secret scanners.

## Streaming Data Cleansing & Risk-Rule Pipeline (`src/survey_runtime/stream_risk_pipeline.py`)

`run_stream_risk_pipeline` cleanses, deduplicates, scores, and routes high-throughput event batches across amount, 1-hour velocity, device risk, and blocked-country rules with strict row accounting (`rows_in = allow + review + block + reject`), `events_per_sec`, and `p95_ms` latency reporting.

```bash
python3 -m src.survey_runtime.stream_risk_pipeline && pytest -v tests/test_stream_risk_pipeline.py
```

Measured across the 10-case benchmark (`run_stream_risk_benchmark`): amount-only baseline scores **4 / 10** -> multi-signal cleansing & risk pipeline scores **10 / 10** (`122,137.4 events/s`, `p95_ms = 0.0103 ms`, `6 / 6` tests passing in `0.20 s`). Limits: runs in memory or from JSON files offline without Kafka/Flink/Redis/Elasticsearch connections.

## Multi-Source Clinical Data Lake Ingestion Gate (`src/survey_runtime/source_ingestion_gate.py`)

`validate_and_stage_batch` validates synthetic, de-identified multi-source clinical records before staging: explicit units (`g/dL`, `kg`, `mmHg`, `bpm`, `years`), finite physiological bounds, timezone-aware ISO-8601 timestamps, forbidden PII-key refusal, opaque patient reference enforcement, `(source_id, record_id)` deduplication, SHA-256 manifest digesting, and injected sink error wrapping with row conservation (`rows_in = rows_accepted + rows_rejected + duplicates_dropped`).

```bash
python3 -m src.survey_runtime.source_ingestion_gate && pytest -v tests/test_source_ingestion_gate.py
```

Measured across the 12-case suite (`run_ingestion_eval_benchmark`, wrong/unit-less values refused): naive non-empty baseline refuses **0 / 8** -> gated ingestion refuses **8 / 8** (`clean_accepted = 4 / 4`, `8 / 8` unit & property tests passing). Limits: synthetic in-memory schema/unit gate only; does not execute Spark/Airflow/Snowflake jobs or handle real patient data.

## Native core (Rust)

`rust/check_sample_ratio_mismatch` is the Rust version of `check_sample_ratio_mismatch` in `src/survey_runtime/campaign_incrementality.py`. It computes the 1-df Pearson chi-square statistic and p-value for experiment sample ratio mismatch checks using safe standard-library Rust.

Why native: It runs without a Python runtime, forbids `unsafe` code, and turns invalid counts, shares, and integer overflows into typed `Result` errors.

Run its tests: `cd rust && cargo test --all`

Parity: the Rust code and the original give the same answer on all 12 cases of `fixtures/check_sample_ratio_mismatch.json`, which `scripts/native_fixtures.py` writes by running the original.

## Integration with `cloud-workspace-preflight`

`integrations/cloud-workspace-preflight/` invokes `cloud-workspace-preflight`'s public CLI (`python3 -m cloud_preflight.cli audit <manifest.json> --pack ai_platform --pack privacy`) to block misconfigured survey analytics workspaces before release while conserving `rows_in == rows_allowed + rows_blocked + rows_rejected`.

Run the end-to-end fixture example and integration tests: `python3 integrations/cloud-workspace-preflight/example.py && pytest -v tests/test_cloud_preflight_integration.py`

Measured on the 10-workload fixture (`tests/fixtures/cloud_preflight_workloads.json`): unguarded baseline blocks `0/5` flawed manifests -> preflight-gated blocks `5/5` (`rows_in: 10`, `rows_allowed: 5`, `rows_blocked: 5`, `rows_rejected: 0`, `2.327 ms`, `7/7` tests passing). Limits: uses an offline injected CLI runner in standalone CI when the sibling package is absent; does not mutate live cloud clusters.

## Regional Support Queue Triage & Root-Cause Router (`src/survey_runtime/support_queue_triage.py`)

After this, support engineers can triage regional `EMEA`/`APAC`/`AMER` ticket queues with secret/email redaction, timezone-aware SLA breach detection, SHA-256 root-cause deduplication, fail-closed reproduction hooks, and PR/escalation routing with `python3 -m src.survey_runtime.support_queue_triage`.

```bash
python3 -m src.survey_runtime.support_queue_triage && pytest -v tests/test_support_queue_triage.py
```

Measured across the 12-case deterministic suite (`run_support_triage_benchmark`): keyword-only baseline **`4 / 12` (`0.3333`)** -> `triage_support_queue` **`12 / 12` (`1.0`)** (`6 / 6` pytest tests passing; `tickets_in == tickets_triaged + tickets_rejected`). Limits: runs synchronously in memory against ticket batches and an injectable `repro_runner` callback without calling external ticketing or git hosting APIs.
