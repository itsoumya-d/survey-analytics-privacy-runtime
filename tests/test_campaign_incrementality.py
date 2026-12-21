"""Tests for campaign incrementality, DiD causal lift, SRM, and ROI evaluation."""

from __future__ import annotations

import pytest

from src.survey_runtime.campaign_incrementality import (
    CampaignExperimentSpec,
    CampaignVerdict,
    CohortArmSummary,
    IncrementalityError,
    check_sample_ratio_mismatch,
    evaluate_campaign_did,
    summarize_portfolio,
)


def test_scale_verdict_with_positive_lift_and_roi() -> None:
    spec = CampaignExperimentSpec(
        campaign_id="camp_fuel_loyalty_q4",
        expected_treatment_share=0.5,
        margin_rate=0.3,
        campaign_cost=10_000.0,
    )
    treat = CohortArmSummary("treatment", users=10_000, pre_mean=40.0, pre_std=10.0, post_mean=47.0, post_std=10.0)
    ctrl = CohortArmSummary("control", users=10_000, pre_mean=40.0, pre_std=10.0, post_mean=42.0, post_std=10.0)
    res = evaluate_campaign_did(spec, treat, ctrl)
    assert res.verdict is CampaignVerdict.SCALE
    assert res.did_lift_per_user == pytest.approx(5.0, abs=1e-6)
    assert res.incremental_revenue == pytest.approx(50_000.0)
    assert res.incremental_margin == pytest.approx(15_000.0)
    assert res.roi == pytest.approx(0.5, abs=1e-4)
    assert res.ci95_low > 0
    assert res.did_p_value < 0.001
    # Deterministic digest
    res2 = evaluate_campaign_did(spec, treat, ctrl)
    assert res.manifest_digest == res2.manifest_digest


def test_srm_and_pretrend_guards_block_bad_experiments() -> None:
    spec = CampaignExperimentSpec(campaign_id="camp_bad_srm", expected_treatment_share=0.5)
    treat_skew = CohortArmSummary("treatment", users=10_000, pre_mean=50.0, pre_std=5.0, post_mean=58.0, post_std=5.0)
    ctrl_skew = CohortArmSummary("control", users=8_500, pre_mean=50.0, pre_std=5.0, post_mean=50.0, post_std=5.0)
    srm_res = evaluate_campaign_did(spec, treat_skew, ctrl_skew)
    assert srm_res.verdict is CampaignVerdict.INVALID_SRM

    treat_pt = CohortArmSummary("treatment", users=5_000, pre_mean=60.0, pre_std=5.0, post_mean=65.0, post_std=5.0)
    ctrl_pt = CohortArmSummary("control", users=5_000, pre_mean=40.0, pre_std=5.0, post_mean=40.0, post_std=5.0)
    pt_res = evaluate_campaign_did(CampaignExperimentSpec("camp_bad_pt"), treat_pt, ctrl_pt)
    assert pt_res.verdict is CampaignVerdict.INVALID_PRETREND


def test_hold_negative_and_portfolio_summary() -> None:
    r_hold = evaluate_campaign_did(
        CampaignExperimentSpec("camp_flat"),
        CohortArmSummary("t", 1000, 20.0, 15.0, 20.4, 15.0),
        CohortArmSummary("c", 1000, 20.0, 15.0, 20.2, 15.0),
    )
    assert r_hold.verdict is CampaignVerdict.HOLD_NO_SIGNAL

    r_neg = evaluate_campaign_did(
        CampaignExperimentSpec("camp_neg"),
        CohortArmSummary("t", 5000, 30.0, 5.0, 28.0, 5.0),
        CohortArmSummary("c", 5000, 30.0, 5.0, 30.0, 5.0),
    )
    assert r_neg.verdict is CampaignVerdict.RETHINK_NEGATIVE

    r_srm = evaluate_campaign_did(
        CampaignExperimentSpec("camp_srm"),
        CohortArmSummary("t", 1000, 30.0, 5.0, 40.0, 5.0),
        CohortArmSummary("c", 500, 30.0, 5.0, 30.0, 5.0),
    )
    assert r_srm.verdict is CampaignVerdict.INVALID_SRM

    roll = summarize_portfolio([r_hold, r_neg, r_srm])
    assert roll["campaign_count"] == 3
    assert roll["verdict_counts"] == {
        "HOLD_NO_SIGNAL": 1,
        "INVALID_SRM": 1,
        "RETHINK_NEGATIVE": 1,
    }
    # Invalid SRM revenue must NOT inflate trusted revenue total.
    assert roll["trusted_incremental_revenue"] == pytest.approx(r_hold.incremental_revenue + r_neg.incremental_revenue)


def test_validation_errors() -> None:
    with pytest.raises(IncrementalityError):
        CampaignExperimentSpec(" ")
    with pytest.raises(IncrementalityError):
        CampaignExperimentSpec("x", expected_treatment_share=1.0)
    with pytest.raises(IncrementalityError):
        CampaignExperimentSpec("x", margin_rate=1.2)
    with pytest.raises(IncrementalityError):
        CohortArmSummary("t", users=1, pre_mean=1.0, pre_std=1.0, post_mean=1.0, post_std=1.0)
    with pytest.raises(IncrementalityError):
        check_sample_ratio_mismatch(0, 10)
    with pytest.raises(IncrementalityError):
        summarize_portfolio([])
