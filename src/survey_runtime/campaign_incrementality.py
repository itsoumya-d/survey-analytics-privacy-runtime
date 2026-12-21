"""Campaign incrementality, Difference-in-Differences (DiD) causal lift, SRM, and ROI engine."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import Enum


class IncrementalityError(ValueError):
    """Raised when experiment cohorts, allocations, or cost parameters are invalid."""


class CampaignVerdict(str, Enum):
    SCALE = "SCALE"
    HOLD_NO_SIGNAL = "HOLD_NO_SIGNAL"
    RETHINK_NEGATIVE = "RETHINK_NEGATIVE"
    INVALID_SRM = "INVALID_SRM"
    INVALID_PRETREND = "INVALID_PRETREND"


def _non_empty(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise IncrementalityError(f"{name} must be a non-empty string")
    return value.strip()


def _finite(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise IncrementalityError(f"{name} must be finite numeric")
    return float(value)


def _normal_two_sided_p(z: float) -> float:
    """Exact two-sided p-value under standard normal using math.erfc."""
    return math.erfc(abs(z) / math.sqrt(2.0))


@dataclass(frozen=True)
class CohortArmSummary:
    """Observed pre- and post-period metrics for one experiment arm (test or control)."""

    arm: str
    users: int
    pre_mean: float
    pre_std: float
    post_mean: float
    post_std: float

    def __post_init__(self) -> None:
        _non_empty(self.arm, "arm")
        if isinstance(self.users, bool) or not isinstance(self.users, int) or self.users < 2:
            raise IncrementalityError("users must be an integer >= 2")
        _finite(self.pre_mean, "pre_mean")
        pre_s = _finite(self.pre_std, "pre_std")
        _finite(self.post_mean, "post_mean")
        post_s = _finite(self.post_std, "post_std")
        if pre_s < 0 or post_s < 0:
            raise IncrementalityError("standard deviations must be >= 0")


@dataclass(frozen=True)
class CampaignExperimentSpec:
    """Configuration for a test-vs-control campaign incrementality evaluation."""

    campaign_id: str
    expected_treatment_share: float = 0.5
    alpha: float = 0.05
    srm_alpha: float = 0.001
    max_pretrend_z: float = 2.5
    margin_rate: float = 0.25
    campaign_cost: float = 0.0

    def __post_init__(self) -> None:
        _non_empty(self.campaign_id, "campaign_id")
        share = _finite(self.expected_treatment_share, "expected_treatment_share")
        alpha = _finite(self.alpha, "alpha")
        srm_alpha = _finite(self.srm_alpha, "srm_alpha")
        max_pt = _finite(self.max_pretrend_z, "max_pretrend_z")
        margin = _finite(self.margin_rate, "margin_rate")
        cost = _finite(self.campaign_cost, "campaign_cost")
        if not (0.0 < share < 1.0):
            raise IncrementalityError("expected_treatment_share must be in (0, 1)")
        if not (0.0 < alpha < 1.0) or not (0.0 < srm_alpha < 1.0):
            raise IncrementalityError("alpha and srm_alpha must be in (0, 1)")
        if max_pt <= 0:
            raise IncrementalityError("max_pretrend_z must be > 0")
        if not (0.0 <= margin <= 1.0):
            raise IncrementalityError("margin_rate must be in [0, 1]")
        if cost < 0:
            raise IncrementalityError("campaign_cost must be >= 0")


@dataclass(frozen=True)
class IncrementalityResult:
    """Causal lift report with SRM/pre-trend guards, CI, ROI, and SHA-256 digest."""

    campaign_id: str
    verdict: CampaignVerdict
    srm_chi2: float
    srm_p_value: float
    pretrend_diff: float
    pretrend_z: float
    did_lift_per_user: float
    did_se: float
    did_z: float
    did_p_value: float
    ci95_low: float
    ci95_high: float
    relative_lift_pct: float
    incremental_revenue: float
    incremental_margin: float
    roi: float | None
    manifest_digest: str


def check_sample_ratio_mismatch(
    treatment_users: int,
    control_users: int,
    expected_treatment_share: float = 0.5,
) -> tuple[float, float]:
    """Compute Pearson chi-square statistic (1 df) and p-value for test/control split."""
    if treatment_users < 1 or control_users < 1:
        raise IncrementalityError("treatment_users and control_users must be >= 1")
    share = _finite(expected_treatment_share, "expected_treatment_share")
    if not (0.0 < share < 1.0):
        raise IncrementalityError("expected_treatment_share must be in (0, 1)")
    total = treatment_users + control_users
    exp_t = total * share
    exp_c = total * (1.0 - share)
    chi2 = ((treatment_users - exp_t) ** 2) / exp_t + ((control_users - exp_c) ** 2) / exp_c
    # For df=1, chi2 == z^2, so P(Chi2_1 >= x) == erfc(sqrt(x / 2)).
    p_val = math.erfc(math.sqrt(chi2 / 2.0))
    return chi2, p_val


def evaluate_campaign_did(
    spec: CampaignExperimentSpec,
    treatment: CohortArmSummary,
    control: CohortArmSummary,
) -> IncrementalityResult:
    """Evaluate campaign incrementality using pre/post Difference-in-Differences."""
    srm_chi2, srm_p = check_sample_ratio_mismatch(
        treatment.users,
        control.users,
        spec.expected_treatment_share,
    )

    # Pre-period baseline difference guard (parallel-trends proxy check).
    pre_diff = treatment.pre_mean - control.pre_mean
    pre_se = math.sqrt((treatment.pre_std**2) / treatment.users + (control.pre_std**2) / control.users)
    pre_z = (pre_diff / pre_se) if pre_se > 0 else (0.0 if pre_diff == 0 else math.copysign(math.inf, pre_diff))

    # Difference-in-Differences causal estimator.
    t_delta = treatment.post_mean - treatment.pre_mean
    c_delta = control.post_mean - control.pre_mean
    did = t_delta - c_delta

    # Conservative independent-variance SE across the four arm-period cells.
    var = (
        (treatment.post_std**2) / treatment.users
        + (treatment.pre_std**2) / treatment.users
        + (control.post_std**2) / control.users
        + (control.pre_std**2) / control.users
    )
    se = math.sqrt(var)
    if se > 0:
        z = did / se
        p_val = _normal_two_sided_p(z)
    else:
        z = 0.0 if did == 0 else math.copysign(math.inf, did)
        p_val = 1.0 if did == 0 else 0.0

    z_crit = 1.959963984540054
    ci_lo = did - z_crit * se
    ci_hi = did + z_crit * se

    counterfactual = treatment.pre_mean + c_delta
    rel_pct = (did / abs(counterfactual) * 100.0) if counterfactual != 0 else 0.0

    inc_rev = did * treatment.users
    inc_margin = inc_rev * spec.margin_rate
    roi = ((inc_margin - spec.campaign_cost) / spec.campaign_cost) if spec.campaign_cost > 0 else None

    if srm_p < spec.srm_alpha:
        verdict = CampaignVerdict.INVALID_SRM
    elif abs(pre_z) > spec.max_pretrend_z:
        verdict = CampaignVerdict.INVALID_PRETREND
    elif p_val < spec.alpha and did > 0:
        verdict = CampaignVerdict.SCALE
    elif p_val < spec.alpha and did < 0:
        verdict = CampaignVerdict.RETHINK_NEGATIVE
    else:
        verdict = CampaignVerdict.HOLD_NO_SIGNAL

    payload = {
        "campaign_id": spec.campaign_id,
        "verdict": verdict.value,
        "treatment_users": treatment.users,
        "control_users": control.users,
        "did_lift_per_user": round(did, 6),
        "did_se": round(se, 6),
        "did_p_value": round(p_val, 8),
        "srm_chi2": round(srm_chi2, 6),
        "pretrend_z": round(pre_z, 6) if math.isfinite(pre_z) else str(pre_z),
        "incremental_revenue": round(inc_rev, 2),
        "incremental_margin": round(inc_margin, 2),
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    return IncrementalityResult(
        campaign_id=spec.campaign_id,
        verdict=verdict,
        srm_chi2=round(srm_chi2, 6),
        srm_p_value=round(srm_p, 8),
        pretrend_diff=round(pre_diff, 6),
        pretrend_z=round(pre_z, 6) if math.isfinite(pre_z) else pre_z,
        did_lift_per_user=round(did, 6),
        did_se=round(se, 6),
        did_z=round(z, 6) if math.isfinite(z) else z,
        did_p_value=round(p_val, 8),
        ci95_low=round(ci_lo, 6),
        ci95_high=round(ci_hi, 6),
        relative_lift_pct=round(rel_pct, 4),
        incremental_revenue=round(inc_rev, 2),
        incremental_margin=round(inc_margin, 2),
        roi=round(roi, 4) if roi is not None else None,
        manifest_digest=digest,
    )


def summarize_portfolio(results: Iterable[IncrementalityResult]) -> dict[str, object]:
    """Produce a DAX/BI-ready rollup table across evaluated campaigns."""
    items: Sequence[IncrementalityResult] = list(results)
    if not items:
        raise IncrementalityError("at least one IncrementalityResult is required")
    verdict_counts: dict[str, int] = {}
    valid_inc_rev = 0.0
    valid_inc_margin = 0.0
    for r in items:
        verdict_counts[r.verdict.value] = verdict_counts.get(r.verdict.value, 0) + 1
        if r.verdict not in (CampaignVerdict.INVALID_SRM, CampaignVerdict.INVALID_PRETREND):
            valid_inc_rev += r.incremental_revenue
            valid_inc_margin += r.incremental_margin
    return {
        "campaign_count": len(items),
        "verdict_counts": dict(sorted(verdict_counts.items())),
        "trusted_incremental_revenue": round(valid_inc_rev, 2),
        "trusted_incremental_margin": round(valid_inc_margin, 2),
    }
