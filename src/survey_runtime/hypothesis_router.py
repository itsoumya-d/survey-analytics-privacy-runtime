"""Multi-source evidence routing, privacy gating, and hypothesis triage workflows."""
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple


class HypothesisRoutingError(RuntimeError):
    """Raised when an evidence source fails under strict routing."""


@dataclass(frozen=True)
class EvidenceItem:
    evidence_id: str
    source_kind: str
    hypothesis_id: str
    claim: str
    polarity: str
    confidence: float
    restricted: bool = False
    testable_prediction: str = ""


@dataclass(frozen=True)
class EvidenceSourceSpec:
    source_id: str
    source_kind: str
    weight: float
    restricted: bool
    fetcher: Callable[[str], List[EvidenceItem]]


@dataclass(frozen=True)
class ResearchQuestion:
    question_id: str
    query: str
    required_source_kinds: Tuple[str, ...]
    min_confidence: float = 0.60
    allow_restricted: bool = False
    fail_fast_on_source_error: bool = False


@dataclass(frozen=True)
class SourceTrace:
    source_id: str
    source_kind: str
    status: str
    item_count: int
    error: Optional[str] = None


@dataclass(frozen=True)
class RankedHypothesis:
    hypothesis_id: str
    claim: str
    composite_score: float
    supporting_evidence_ids: Tuple[str, ...]
    contradicting_evidence_ids: Tuple[str, ...]
    source_kinds_covered: Tuple[str, ...]
    missing_source_kinds: Tuple[str, ...]
    testable_prediction: str
    decision: str


@dataclass(frozen=True)
class HypothesisTriageReport:
    question_id: str
    ranked_hypotheses: Tuple[RankedHypothesis, ...]
    traces: Tuple[SourceTrace, ...]
    failed_sources: Tuple[str, ...]


@dataclass(frozen=True)
class EvalBenchmarkSummary:
    total_cases: int
    baseline_passed: int
    router_passed: int
    baseline_accuracy: float
    router_accuracy: float


def _validate_item(item: EvidenceItem) -> None:
    if not isinstance(item, EvidenceItem):
        raise TypeError("Evidence fetcher must return EvidenceItem objects")
    if not item.evidence_id.strip() or not item.hypothesis_id.strip() or not item.source_kind.strip():
        raise ValueError("EvidenceItem requires non-empty evidence_id, hypothesis_id, and source_kind")
    if item.polarity not in {"support", "contradict"}:
        raise ValueError(f"Unsupported evidence polarity: {item.polarity!r}")
    if not (0.0 <= item.confidence <= 1.0):
        raise ValueError("EvidenceItem confidence must lie within [0.0, 1.0]")


class HypothesisEvidenceRouter:
    """Routes research questions across heterogeneous sources and triages hypotheses."""

    def __init__(self, sources: List[EvidenceSourceSpec]) -> None:
        if not isinstance(sources, list) or len(sources) == 0:
            raise ValueError("sources must be a non-empty list of EvidenceSourceSpec")
        for src in sources:
            if not isinstance(src, EvidenceSourceSpec):
                raise TypeError("Every source must be an EvidenceSourceSpec")
            if not src.source_id.strip() or not src.source_kind.strip():
                raise ValueError("Source must have non-empty source_id and source_kind")
            if src.weight <= 0.0:
                raise ValueError("Source weight must be positive")
        self._sources = list(sources)

    def triage(self, question: ResearchQuestion) -> HypothesisTriageReport:
        if not isinstance(question, ResearchQuestion):
            raise TypeError("question must be a ResearchQuestion")
        if not question.question_id.strip() or not question.query.strip():
            raise ValueError("question_id and query must be non-empty")
        if not question.required_source_kinds:
            raise ValueError("required_source_kinds must be non-empty")
        if not (0.0 <= question.min_confidence <= 1.0):
            raise ValueError("min_confidence must lie within [0.0, 1.0]")

        required = tuple(dict.fromkeys(question.required_source_kinds))
        traces: List[SourceTrace] = []
        failed_sources: List[str] = []
        grouped: Dict[str, List[Tuple[EvidenceItem, float]]] = {}

        for src in self._sources:
            if src.source_kind not in required:
                continue
            if src.restricted and not question.allow_restricted:
                traces.append(SourceTrace(src.source_id, src.source_kind, "skipped_restricted", 0))
                continue
            try:
                items = src.fetcher(question.query)
            except Exception as exc:
                if question.fail_fast_on_source_error:
                    raise HypothesisRoutingError(f"Evidence source '{src.source_id}' failed: {exc}") from exc
                traces.append(SourceTrace(src.source_id, src.source_kind, "failed", 0, str(exc)))
                failed_sources.append(src.source_id)
                continue

            accepted = 0
            for item in items:
                _validate_item(item)
                if item.restricted and not question.allow_restricted:
                    continue
                grouped.setdefault(item.hypothesis_id, []).append((item, src.weight))
                accepted += 1
            traces.append(SourceTrace(src.source_id, src.source_kind, "ok", accepted))

        ranked: List[RankedHypothesis] = []
        for hyp_id, entries in grouped.items():
            sup_ids = tuple(item.evidence_id for item, _ in entries if item.polarity == "support")
            con_ids = tuple(item.evidence_id for item, _ in entries if item.polarity == "contradict")
            covered = tuple(sorted({item.source_kind for item, _ in entries if item.polarity == "support"}))
            missing = tuple(kind for kind in required if kind not in covered)

            sup_score = sum(w * item.confidence for item, w in entries if item.polarity == "support")
            con_score = sum(w * item.confidence for item, w in entries if item.polarity == "contradict")
            total_w = sum(w for _, w in entries)
            composite = round(max(0.0, (sup_score - con_score) / total_w), 4) if total_w > 0 else 0.0

            prediction = next((item.testable_prediction.strip() for item, _ in entries if item.testable_prediction.strip()), "")
            claim = next((item.claim for item, _ in entries if item.polarity == "support"), entries[0][0].claim)

            if con_ids and (con_score >= sup_score or composite < question.min_confidence):
                decision = "REJECT_CONTRADICTED"
            elif missing or not prediction:
                decision = "HOLD_MISSING_EVIDENCE"
            elif composite >= question.min_confidence:
                decision = "PROGRESS"
            else:
                decision = "REJECT_LOW_CONFIDENCE"

            ranked.append(RankedHypothesis(hyp_id, claim, composite, sup_ids, con_ids, covered, missing, prediction, decision))

        order = {"PROGRESS": 0, "HOLD_MISSING_EVIDENCE": 1, "REJECT_LOW_CONFIDENCE": 2, "REJECT_CONTRADICTED": 3}
        ranked.sort(key=lambda h: (order[h.decision], -h.composite_score, h.hypothesis_id))
        return HypothesisTriageReport(question.question_id, tuple(ranked), tuple(traces), tuple(failed_sources))


def _naive_single_source_baseline(items: List[EvidenceItem], min_conf: float) -> Tuple[str, str]:
    best = max(items, key=lambda x: (x.confidence, x.hypothesis_id))
    return best.hypothesis_id, ("PROGRESS" if best.confidence >= min_conf else "REJECT_LOW_CONFIDENCE")


def run_routing_eval_benchmark() -> EvalBenchmarkSummary:
    """Evaluates naive single-source ranking vs multi-source evidence routing on 12 fixed cases."""
    def ev(eid: str, kind: str, hid: str, pol: str, conf: float, priv: bool = False, pred: str = "assay") -> EvidenceItem:
        return EvidenceItem(eid, kind, hid, "claim", pol, conf, priv, pred)

    cases = [
        ("c1-tri", ("knowledge_graph", "proprietary_method", "literature"), 0.70, False, "H1", "PROGRESS", [ev("1", "knowledge_graph", "H1", "support", 0.9), ev("2", "proprietary_method", "H1", "support", 0.85), ev("3", "literature", "H1", "support", 0.8)]),
        ("c2-multi", ("knowledge_graph", "literature"), 0.70, False, "HM", "PROGRESS", [ev("4", "knowledge_graph", "HS", "support", 0.95), ev("5", "knowledge_graph", "HM", "support", 0.85), ev("6", "literature", "HM", "support", 0.85)]),
        ("c3-contra", ("knowledge_graph", "literature"), 0.70, False, "HC", "REJECT_CONTRADICTED", [ev("7", "knowledge_graph", "HC", "support", 0.88), ev("8", "literature", "HC", "contradict", 0.92)]),
        ("c4-miss", ("knowledge_graph", "literature"), 0.70, False, "HM", "HOLD_MISSING_EVIDENCE", [ev("9", "knowledge_graph", "HM", "support", 0.9)]),
        ("c5-priv-no", ("knowledge_graph", "proprietary_method"), 0.70, False, "HP", "HOLD_MISSING_EVIDENCE", [ev("10", "knowledge_graph", "HX", "support", 0.99, True), ev("11", "knowledge_graph", "HP", "support", 0.75)]),
        ("c6-priv-ok", ("knowledge_graph",), 0.70, True, "HX", "PROGRESS", [ev("12", "knowledge_graph", "HX", "support", 0.92, True)]),
        ("c7-bound-ok", ("knowledge_graph",), 0.70, False, "HB", "PROGRESS", [ev("13", "knowledge_graph", "HB", "support", 0.70)]),
        ("c8-bound-lo", ("knowledge_graph",), 0.70, False, "HL", "REJECT_LOW_CONFIDENCE", [ev("14", "knowledge_graph", "HL", "support", 0.69)]),
        ("c9-outage", ("knowledge_graph", "literature"), 0.70, False, "HO", "HOLD_MISSING_EVIDENCE", [ev("15", "knowledge_graph", "HO", "support", 0.90)]),
        ("c10-nopred", ("knowledge_graph", "literature"), 0.70, False, "HN", "HOLD_MISSING_EVIDENCE", [ev("16", "knowledge_graph", "HN", "support", 0.9, False, ""), ev("17", "literature", "HN", "support", 0.9, False, "")]),
        ("c11-strong", ("knowledge_graph", "literature"), 0.70, False, "H2", "PROGRESS", [ev("18", "knowledge_graph", "H1", "support", 0.60), ev("19", "knowledge_graph", "H2", "support", 0.85), ev("20", "literature", "H2", "support", 0.85)]),
        ("c12-partcon", ("knowledge_graph", "literature"), 0.75, False, "HP", "REJECT_CONTRADICTED", [ev("21", "knowledge_graph", "HP", "support", 0.95), ev("22", "literature", "HP", "contradict", 0.40)]),
    ]

    base_ok = 0
    router_ok = 0
    for cid, req, min_c, allow_r, exp_id, exp_dec, items in cases:
        b_id, b_dec = _naive_single_source_baseline(items, min_c)
        if (b_id, b_dec) == (exp_id, exp_dec):
            base_ok += 1

        by_kind: Dict[str, List[EvidenceItem]] = {}
        for it in items:
            by_kind.setdefault(it.source_kind, []).append(it)
        specs = []
        for idx, kind in enumerate(dict.fromkeys(req)):
            if cid == "c9-outage" and kind == "literature":
                specs.append(EvidenceSourceSpec(f"s-{idx}", kind, 1.0, False, lambda _q: (_ for _ in ()).throw(TimeoutError("down"))))
            else:
                batch = list(by_kind.get(kind, ()))
                specs.append(EvidenceSourceSpec(f"s-{idx}", kind, 1.0, False, lambda _q, b=batch: b))
        rep = HypothesisEvidenceRouter(specs).triage(ResearchQuestion(cid, cid, req, min_c, allow_r))
        top = rep.ranked_hypotheses[0]
        if (top.hypothesis_id, top.decision) == (exp_id, exp_dec):
            router_ok += 1

    total = len(cases)
    return EvalBenchmarkSummary(total, base_ok, router_ok, round(base_ok / total, 4), round(router_ok / total, 4))


if __name__ == "__main__":
    summary = run_routing_eval_benchmark()
    print(f"baseline={summary.baseline_passed}/{summary.total_cases} ({summary.baseline_accuracy}) -> router={summary.router_passed}/{summary.total_cases} ({summary.router_accuracy})")
