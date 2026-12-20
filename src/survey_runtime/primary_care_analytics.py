"""Primary-care population health analytics, equity gap scoring, and de-identified research data request governance."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.survey_runtime.privacy import PrivacyEnforcer


class PrimaryCareAnalyticsError(ValueError):
    """Raised when primary-care cohort inputs or data-request governance checks fail."""


def _req_str(val: Any, label: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise PrimaryCareAnalyticsError(f"{label} must be a non-empty string.")
    return val.strip()


def _req_int(val: Any, label: str, *, minimum: int = 0) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise PrimaryCareAnalyticsError(f"{label} must be an integer (got {type(val).__name__}).")
    if val < minimum:
        raise PrimaryCareAnalyticsError(f"{label} must be >= {minimum} (got {val}).")
    return val


def _stable_digest(payload: Dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class PrimaryCareCohortRecord:
    """Practice-level primary care clinical programme and equity cohort metrics."""

    practice_id: str
    stratum_key: str
    ethnicity_group: str
    deprivation_quintile: int
    programme_name: str
    enrolled_count: int
    screened_count: int
    unmet_need_count: int

    def __post_init__(self) -> None:
        _req_str(self.practice_id, "practice_id")
        _req_str(self.stratum_key, "stratum_key")
        _req_str(self.ethnicity_group, "ethnicity_group")
        _req_str(self.programme_name, "programme_name")
        q = _req_int(self.deprivation_quintile, "deprivation_quintile", minimum=1)
        if q > 5:
            raise PrimaryCareAnalyticsError("deprivation_quintile must be between 1 and 5.")
        enrolled = _req_int(self.enrolled_count, "enrolled_count", minimum=0)
        screened = _req_int(self.screened_count, "screened_count", minimum=0)
        unmet = _req_int(self.unmet_need_count, "unmet_need_count", minimum=0)
        if screened > enrolled:
            raise PrimaryCareAnalyticsError(
                f"screened_count ({screened}) cannot exceed enrolled_count ({enrolled})."
            )
        if unmet > enrolled:
            raise PrimaryCareAnalyticsError(
                f"unmet_need_count ({unmet}) cannot exceed enrolled_count ({enrolled})."
            )


@dataclass(frozen=True)
class CohortCellSummary:
    """Aggregated cohort output cell with primary and complementary suppression metadata."""

    stratum_key: str
    enrolled_count: Optional[int]
    screened_count: Optional[int]
    unmet_need_count: Optional[int]
    coverage_bps: Optional[int]
    suppression_status: str  # "released" | "primary_suppressed" | "secondary_suppressed"
    suppression_reason: Optional[str]


@dataclass(frozen=True)
class PopulationHealthReport:
    """Privacy-safe cohort summary for practice dashboards or de-identified research sharing."""

    country: str
    effective_k: int
    sharing_scope: str
    cells: Tuple[CohortCellSummary, ...]
    released_cell_count: int
    suppressed_cell_count: int
    total_enrolled_if_disclosive_safe: Optional[int]


def aggregate_population_health_cohorts(
    records: Sequence[PrimaryCareCohortRecord],
    *,
    dimension: str = "stratum_key",
    sharing_scope: str = "external",
    country: str = "nz",
    k_override: Optional[int] = None,
) -> PopulationHealthReport:
    """Aggregates primary-care cohorts with StatsNZ/GDPR primary + complementary suppression."""
    if not records:
        raise PrimaryCareAnalyticsError("At least one PrimaryCareCohortRecord is required.")
    if sharing_scope not in ("external", "internal"):
        raise PrimaryCareAnalyticsError(f"Invalid sharing_scope '{sharing_scope}'.")

    allowed_dims = {"stratum_key", "ethnicity_group", "programme_name", "deprivation_quintile"}
    if dimension not in allowed_dims:
        raise PrimaryCareAnalyticsError(f"Unsupported aggregation dimension '{dimension}'.")

    enforcer = PrivacyEnforcer(country=country, k_threshold=k_override)
    # Health records are special category by default for external disclosures.
    if k_override is not None:
        effective_k = k_override
    elif sharing_scope == "external":
        effective_k = enforcer.special_category_k
    elif enforcer.internal_sharing_k is not None:
        effective_k = enforcer.internal_sharing_k
    else:
        effective_k = enforcer.k_threshold

    buckets: Dict[str, List[int]] = {}
    for rec in records:
        if not isinstance(rec, PrimaryCareCohortRecord):
            raise PrimaryCareAnalyticsError("All records must be PrimaryCareCohortRecord instances.")
        key = str(getattr(rec, dimension))
        if key not in buckets:
            buckets[key] = [0, 0, 0]
        buckets[key][0] += rec.enrolled_count
        buckets[key][1] += rec.screened_count
        buckets[key][2] += rec.unmet_need_count

    sorted_keys = sorted(buckets.keys())
    primary_suppressed: set[str] = set()
    for key in sorted_keys:
        enrolled, screened, unmet = buckets[key]
        if enrolled < effective_k or (0 < screened < effective_k) or (0 < unmet < effective_k):
            primary_suppressed.add(key)

    secondary_suppressed: set[str] = set()
    # Complementary disclosure guard: a single suppressed cell can be reconstructed from row total minus released cells.
    if len(primary_suppressed) == 1 and len(sorted_keys) >= 2:
        un_suppressed = sorted(
            (buckets[k][0], k) for k in sorted_keys if k not in primary_suppressed
        )
        if un_suppressed:
            secondary_suppressed.add(un_suppressed[0][1])

    cells: List[CohortCellSummary] = []
    for key in sorted_keys:
        enrolled, screened, unmet = buckets[key]
        if key in primary_suppressed:
            cells.append(
                CohortCellSummary(
                    stratum_key=key,
                    enrolled_count=None,
                    screened_count=None,
                    unmet_need_count=None,
                    coverage_bps=None,
                    suppression_status="primary_suppressed",
                    suppression_reason=f"Cell count below clinical privacy threshold k={effective_k}.",
                )
            )
        elif key in secondary_suppressed:
            cells.append(
                CohortCellSummary(
                    stratum_key=key,
                    enrolled_count=None,
                    screened_count=None,
                    unmet_need_count=None,
                    coverage_bps=None,
                    suppression_status="secondary_suppressed",
                    suppression_reason="Complementary suppression applied to prevent differencing.",
                )
            )
        else:
            cov_bps = (screened * 10_000) // enrolled if enrolled > 0 else 0
            cells.append(
                CohortCellSummary(
                    stratum_key=key,
                    enrolled_count=enrolled,
                    screened_count=screened,
                    unmet_need_count=unmet,
                    coverage_bps=cov_bps,
                    suppression_status="released",
                    suppression_reason=None,
                )
            )

    suppressed_count = len(primary_suppressed) + len(secondary_suppressed)
    released_count = len(cells) - suppressed_count
    # Only expose grand total when either 0 cells or >= 2 cells are suppressed so residual subtraction is non-unique.
    total_enrolled: Optional[int] = (
        sum(buckets[k][0] for k in sorted_keys) if suppressed_count != 1 else None
    )

    return PopulationHealthReport(
        country=country.strip().lower(),
        effective_k=effective_k,
        sharing_scope=sharing_scope,
        cells=tuple(cells),
        released_cell_count=released_count,
        suppressed_cell_count=suppressed_count,
        total_enrolled_if_disclosive_safe=total_enrolled,
    )


@dataclass(frozen=True)
class EquityGapMetric:
    """Equity coverage comparison across ethnicity strata for health programme targeting."""

    ethnicity_group: str
    enrolled_count: int
    screened_count: int
    unmet_need_count: int
    coverage_bps: int
    target_gap_bps: int  # positive when below target_coverage_bps
    reference_equity_gap_bps: int  # positive when below reference_group coverage


def score_equity_target_gaps(
    records: Sequence[PrimaryCareCohortRecord],
    *,
    target_coverage_bps: int = 8000,
    reference_group: str = "non_priority",
) -> Tuple[EquityGapMetric, ...]:
    """Calculates screening/immunisation target shortfalls and equity gaps across ethnicity strata."""
    if not records:
        raise PrimaryCareAnalyticsError("At least one PrimaryCareCohortRecord is required.")
    target_bps = _req_int(target_coverage_bps, "target_coverage_bps", minimum=0)
    if target_bps > 10_000:
        raise PrimaryCareAnalyticsError("target_coverage_bps must be <= 10000.")
    ref = _req_str(reference_group, "reference_group")

    by_eth: Dict[str, List[int]] = {}
    for rec in records:
        if not isinstance(rec, PrimaryCareCohortRecord):
            raise PrimaryCareAnalyticsError("All records must be PrimaryCareCohortRecord instances.")
        g = rec.ethnicity_group.strip()
        if g not in by_eth:
            by_eth[g] = [0, 0, 0]
        by_eth[g][0] += rec.enrolled_count
        by_eth[g][1] += rec.screened_count
        by_eth[g][2] += rec.unmet_need_count

    if ref not in by_eth:
        raise PrimaryCareAnalyticsError(f"Reference ethnicity_group '{ref}' not present in records.")

    ref_enrolled, ref_screened, _ = by_eth[ref]
    ref_cov_bps = (ref_screened * 10_000) // ref_enrolled if ref_enrolled > 0 else 0

    metrics: List[EquityGapMetric] = []
    for g in sorted(by_eth.keys()):
        enrolled, screened, unmet = by_eth[g]
        cov_bps = (screened * 10_000) // enrolled if enrolled > 0 else 0
        metrics.append(
            EquityGapMetric(
                ethnicity_group=g,
                enrolled_count=enrolled,
                screened_count=screened,
                unmet_need_count=unmet,
                coverage_bps=cov_bps,
                target_gap_bps=max(0, target_bps - cov_bps),
                reference_equity_gap_bps=max(0, ref_cov_bps - cov_bps),
            )
        )
    return tuple(metrics)


@dataclass(frozen=True)
class DataRequestReceipt:
    """Governance decision and de-identified release manifest for external research data requests."""

    request_id: str
    requester_org: str
    approved: bool
    rejection_reason: Optional[str]
    report: Optional[PopulationHealthReport]
    manifest_digest: str


def evaluate_external_data_request(
    request_id: str,
    purpose: str,
    requester_org: str,
    records: Sequence[PrimaryCareCohortRecord],
    *,
    ethics_approved: bool,
    dimension: str = "ethnicity_group",
    country: str = "nz",
    min_k: int = 10,
) -> DataRequestReceipt:
    """Evaluates an external academic/agency primary-care data request fail-closed."""
    rid = _req_str(request_id, "request_id")
    purp = _req_str(purpose, "purpose")
    org = _req_str(requester_org, "requester_org")
    k_val = _req_int(min_k, "min_k", minimum=6)

    if not ethics_approved:
        digest = _stable_digest(
            {"request_id": rid, "requester_org": org, "purpose": purp, "approved": False}
        )
        return DataRequestReceipt(
            request_id=rid,
            requester_org=org,
            approved=False,
            rejection_reason="ethics_approval_required_before_disclosure",
            report=None,
            manifest_digest=digest,
        )

    report = aggregate_population_health_cohorts(
        records,
        dimension=dimension,
        sharing_scope="external",
        country=country,
        k_override=k_val,
    )
    digest = _stable_digest(
        {
            "request_id": rid,
            "requester_org": org,
            "purpose": purp,
            "approved": True,
            "effective_k": report.effective_k,
            "released_cell_count": report.released_cell_count,
            "suppressed_cell_count": report.suppressed_cell_count,
            "cells": [
                {
                    "k": c.stratum_key,
                    "s": c.suppression_status,
                    "e": c.enrolled_count,
                    "sc": c.screened_count,
                    "u": c.unmet_need_count,
                }
                for c in report.cells
            ],
        }
    )
    return DataRequestReceipt(
        request_id=rid,
        requester_org=org,
        approved=True,
        rejection_reason=None,
        report=report,
        manifest_digest=digest,
    )
