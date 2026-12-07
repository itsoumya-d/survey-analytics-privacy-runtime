import pytest

from src.survey_runtime import (
    EvidenceItem,
    EvidenceSourceSpec,
    HypothesisEvidenceRouter,
    HypothesisRoutingError,
    ResearchQuestion,
    run_routing_eval_benchmark,
)


def _sources(fail_lit: bool = False):
    def kg(_query: str):
        return [
            EvidenceItem("kg-1", "knowledge_graph", "HYP-A", "Target modulates pathway X", "support", 0.90, False, "Assay X in patient cells"),
            EvidenceItem("kg-2", "knowledge_graph", "HYP-B", "Weak edge", "support", 0.50, False, "Screen target B"),
        ]

    def method(_query: str):
        return [
            EvidenceItem("pm-1", "proprietary_method", "HYP-A", "Score 0.85", "support", 0.85, False, "Assay X in patient cells"),
            EvidenceItem("pm-priv", "proprietary_method", "HYP-PRIV", "Restricted cohort hit", "support", 0.95, True, "Holdout assay"),
        ]

    def lit(_query: str):
        if fail_lit:
            raise TimeoutError("literature index timed out")
        return [
            EvidenceItem("lit-1", "literature", "HYP-A", "Confirmed in mouse model", "support", 0.80, False, "Assay X in patient cells"),
            EvidenceItem("lit-2", "literature", "HYP-B", "No rescue observed", "contradict", 0.90, False, "Screen target B"),
        ]

    return [
        EvidenceSourceSpec("kg", "knowledge_graph", 1.2, False, kg),
        EvidenceSourceSpec("prop", "proprietary_method", 1.0, False, method),
        EvidenceSourceSpec("lit", "literature", 0.8, False, lit),
    ]


def test_router_normal_multi_source_ranking():
    router = HypothesisEvidenceRouter(_sources())
    report = router.triage(ResearchQuestion("q-1", "rare pathway X", ("knowledge_graph", "proprietary_method", "literature"), min_confidence=0.70))
    assert report.failed_sources == ()
    assert len(report.ranked_hypotheses) == 2
    top = report.ranked_hypotheses[0]
    assert top.hypothesis_id == "HYP-A"
    assert top.decision == "PROGRESS"
    assert top.missing_source_kinds == ()
    assert set(top.supporting_evidence_ids) == {"kg-1", "pm-1", "lit-1"}
    assert report.ranked_hypotheses[1].decision == "REJECT_CONTRADICTED"


def test_router_empty_inputs():
    with pytest.raises(ValueError, match="sources"):
        HypothesisEvidenceRouter([])
    router = HypothesisEvidenceRouter(_sources())
    with pytest.raises(ValueError, match="query"):
        router.triage(ResearchQuestion("q-empty", "  ", ("knowledge_graph",)))
    empty_router = HypothesisEvidenceRouter([EvidenceSourceSpec("kg", "knowledge_graph", 1.0, False, lambda _q: [])])
    res = empty_router.triage(ResearchQuestion("q-none", "no matches", ("knowledge_graph",)))
    assert res.ranked_hypotheses == ()


def test_router_malformed_inputs():
    with pytest.raises(ValueError, match="weight"):
        HypothesisEvidenceRouter([EvidenceSourceSpec("kg", "knowledge_graph", 0.0, False, lambda _q: [])])
    router = HypothesisEvidenceRouter(_sources())
    with pytest.raises(ValueError, match="min_confidence"):
        router.triage(ResearchQuestion("q-bad", "target", ("knowledge_graph",), min_confidence=1.2))
    bad_router = HypothesisEvidenceRouter([
        EvidenceSourceSpec("kg", "knowledge_graph", 1.0, False, lambda _q: [EvidenceItem("e1", "knowledge_graph", "H1", "c", "invalid", 0.8)])
    ])
    with pytest.raises(ValueError, match="polarity"):
        bad_router.triage(ResearchQuestion("q-pol", "target", ("knowledge_graph",)))


def test_router_boundary_min_confidence_and_missing_source():
    eq_src = [EvidenceSourceSpec("kg", "knowledge_graph", 1.0, False, lambda _q: [EvidenceItem("e1", "knowledge_graph", "H-EQ", "c", "support", 0.70, False, "Run assay")])]
    r_eq = HypothesisEvidenceRouter(eq_src)
    rep_pass = r_eq.triage(ResearchQuestion("q-b1", "t", ("knowledge_graph",), min_confidence=0.70))
    assert rep_pass.ranked_hypotheses[0].decision == "PROGRESS"
    rep_low = r_eq.triage(ResearchQuestion("q-b2", "t", ("knowledge_graph",), min_confidence=0.7001))
    assert rep_low.ranked_hypotheses[0].decision == "REJECT_LOW_CONFIDENCE"
    rep_hold = r_eq.triage(ResearchQuestion("q-b3", "t", ("knowledge_graph", "literature"), min_confidence=0.60))
    assert rep_hold.ranked_hypotheses[0].decision == "HOLD_MISSING_EVIDENCE"
    assert rep_hold.ranked_hypotheses[0].missing_source_kinds == ("literature",)


def test_router_dependency_failure_containment_and_strict_mode():
    router = HypothesisEvidenceRouter(_sources(fail_lit=True))
    contained = router.triage(ResearchQuestion("q-out", "pathway X", ("knowledge_graph", "proprietary_method", "literature"), min_confidence=0.70))
    assert contained.failed_sources == ("lit",)
    assert contained.ranked_hypotheses[0].decision == "HOLD_MISSING_EVIDENCE"
    with pytest.raises(HypothesisRoutingError, match="lit"):
        router.triage(ResearchQuestion("q-strict", "pathway X", ("knowledge_graph", "literature"), fail_fast_on_source_error=True))


def test_router_property_invariants_privacy_and_eval_gain():
    router = HypothesisEvidenceRouter(_sources())
    rep = router.triage(ResearchQuestion("q-prop", "pathway X", ("knowledge_graph", "proprietary_method", "literature"), min_confidence=0.60, allow_restricted=False))
    ids = {h.hypothesis_id for h in rep.ranked_hypotheses}
    assert "HYP-PRIV" not in ids
    for hyp in rep.ranked_hypotheses:
        assert 0.0 <= hyp.composite_score <= 1.0
        assert not (set(hyp.supporting_evidence_ids) & set(hyp.contradicting_evidence_ids))
    bench = run_routing_eval_benchmark()
    assert bench.total_cases == 12
    assert bench.router_accuracy > bench.baseline_accuracy
