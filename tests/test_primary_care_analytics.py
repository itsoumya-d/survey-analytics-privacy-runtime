"""Tests for primary-care population health cohort aggregation, equity gaps, and research governance."""

from __future__ import annotations

import pytest

from src.survey_runtime import (
    PrimaryCareAnalyticsError,
    PrimaryCareCohortRecord,
    aggregate_population_health_cohorts,
    evaluate_external_data_request,
    score_equity_target_gaps,
)


def _sample_records() -> list[PrimaryCareCohortRecord]:
    return [
        PrimaryCareCohortRecord("prac-01", "auckland_central", "Maori", 5, "childhood_immunisation", 120, 84, 36),
        PrimaryCareCohortRecord("prac-02", "auckland_central", "Pacific", 5, "childhood_immunisation", 90, 66, 24),
        PrimaryCareCohortRecord("prac-01", "auckland_central", "non_priority", 2, "childhood_immunisation", 250, 225, 25),
        PrimaryCareCohortRecord("prac-03", "auckland_west", "Asian", 3, "childhood_immunisation", 8, 6, 2),
    ]


def test_population_health_complementary_suppression_blocks_differencing() -> None:
    # Single small cell ("auckland_west": 8 < k=10 external) triggers secondary suppression on next smallest ("auckland_central").
    rep = aggregate_population_health_cohorts(
        _sample_records(), dimension="stratum_key", sharing_scope="external", country="nz"
    )
    assert rep.effective_k == 10
    assert rep.suppressed_cell_count == 2
    assert rep.released_cell_count == 0
    statuses = {c.stratum_key: c.suppression_status for c in rep.cells}
    assert statuses == {
        "auckland_west": "primary_suppressed",
        "auckland_central": "secondary_suppressed",
    }
    for cell in rep.cells:
        assert cell.enrolled_count is None
        assert cell.coverage_bps is None


def test_population_health_internal_nz_k6_and_multi_cell_disclosure() -> None:
    records = _sample_records() + [
        PrimaryCareCohortRecord("prac-04", "auckland_south", "Other", 4, "childhood_immunisation", 4, 3, 1),
        PrimaryCareCohortRecord("prac-05", "auckland_east", "European", 1, "childhood_immunisation", 5, 4, 1),
    ]
    # Note: internal StatsNZ k=6 triggers suppression if enrolled_count < 6 OR screened < 6 OR unmet_need < 6
    # Wait: let's test pure internal cell size release >= 6 when unmet/screened >= 6 vs small unmet_need.
    clean_records = [
        PrimaryCareCohortRecord("prac-01", "auckland_central", "Maori", 5, "cervical_screening", 100, 70, 30),
        PrimaryCareCohortRecord("prac-02", "auckland_north", "European", 2, "cervical_screening", 200, 180, 20),
        PrimaryCareCohortRecord("prac-03", "waiheke_rural", "Asian", 3, "cervical_screening", 4, 2, 2),
        PrimaryCareCohortRecord("prac-04", "great_barrier", "Other", 4, "cervical_screening", 5, 3, 2),
    ]
    rep = aggregate_population_health_cohorts(
        clean_records, dimension="stratum_key", sharing_scope="internal", country="nz"
    )
    assert rep.effective_k == 6
    assert rep.released_cell_count == 2
    assert rep.suppressed_cell_count == 2
    assert rep.total_enrolled_if_disclosive_safe == 309
    by_k = {c.stratum_key: c for c in rep.cells}
    assert by_k["auckland_central"].coverage_bps == 7000
    assert by_k["auckland_north"].coverage_bps == 9000
    assert by_k["waiheke_rural"].suppression_status == "primary_suppressed"
    assert by_k["great_barrier"].suppression_status == "primary_suppressed"


def test_equity_target_gap_scoring() -> None:
    metrics = score_equity_target_gaps(
        _sample_records(), target_coverage_bps=8500, reference_group="non_priority"
    )
    by_eth = {m.ethnicity_group: m for m in metrics}
    assert by_eth["non_priority"].coverage_bps == 9000
    assert by_eth["non_priority"].target_gap_bps == 0
    assert by_eth["non_priority"].reference_equity_gap_bps == 0
    # Maori: 84/120 = 7000 bps -> 1500 below 8500 target, 2000 below 9000 non_priority ref
    assert by_eth["Maori"].coverage_bps == 7000
    assert by_eth["Maori"].target_gap_bps == 1500
    assert by_eth["Maori"].reference_equity_gap_bps == 2000


def test_external_data_request_ethics_gate_and_manifest_determinism() -> None:
    recs = [
        PrimaryCareCohortRecord("prac-01", "c1", "Maori", 5, "immunisation", 120, 84, 36),
        PrimaryCareCohortRecord("prac-02", "c2", "Pacific", 5, "immunisation", 90, 66, 24),
        PrimaryCareCohortRecord("prac-03", "c3", "non_priority", 2, "immunisation", 250, 225, 25),
        PrimaryCareCohortRecord("prac-04", "c4", "Asian", 3, "immunisation", 150, 120, 30),
    ]
    denied = evaluate_external_data_request(
        "DR-001", "Childhood equity study", "University of Auckland", recs, ethics_approved=False
    )
    assert denied.approved is False
    assert denied.rejection_reason == "ethics_approval_required_before_disclosure"
    assert denied.report is None

    ok1 = evaluate_external_data_request(
        "DR-002", "Childhood equity study", "University of Auckland", recs, ethics_approved=True
    )
    ok2 = evaluate_external_data_request(
        "DR-002", "Childhood equity study", "University of Auckland", recs, ethics_approved=True
    )
    assert ok1.approved is True
    assert ok1.manifest_digest == ok2.manifest_digest
    assert ok1.report is not None and ok1.report.released_cell_count == 4


def test_primary_care_validation_errors() -> None:
    with pytest.raises(PrimaryCareAnalyticsError):
        PrimaryCareCohortRecord("", "s1", "Maori", 3, "prog", 10, 5, 2)
    with pytest.raises(PrimaryCareAnalyticsError):
        PrimaryCareCohortRecord("p1", "s1", "Maori", 6, "prog", 10, 5, 2)
    with pytest.raises(PrimaryCareAnalyticsError):
        PrimaryCareCohortRecord("p1", "s1", "Maori", 3, "prog", 10, 12, 2)
    with pytest.raises(PrimaryCareAnalyticsError):
        PrimaryCareCohortRecord("p1", "s1", "Maori", 3, "prog", 10, 5, 11)
    with pytest.raises(PrimaryCareAnalyticsError):
        PrimaryCareCohortRecord("p1", "s1", "Maori", 3, "prog", True, 5, 2)  # type: ignore[arg-type]
    with pytest.raises(PrimaryCareAnalyticsError):
        aggregate_population_health_cohorts([])
    with pytest.raises(PrimaryCareAnalyticsError):
        aggregate_population_health_cohorts(_sample_records(), sharing_scope="public")
    with pytest.raises(PrimaryCareAnalyticsError):
        aggregate_population_health_cohorts(_sample_records(), dimension="practice_id")
    with pytest.raises(PrimaryCareAnalyticsError):
        score_equity_target_gaps([])
    with pytest.raises(PrimaryCareAnalyticsError):
        score_equity_target_gaps(_sample_records(), target_coverage_bps=12000)
    with pytest.raises(PrimaryCareAnalyticsError):
        score_equity_target_gaps(_sample_records(), reference_group="missing")
