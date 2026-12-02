import pytest
from src.survey_runtime.models import SurveyResponse
from src.survey_runtime.privacy import PrivacyEnforcer
from src.survey_runtime.packs import get_country_rule


MOG_URL = "https://www.stats.govt.nz/assets/Methods/Microdata-Output-Guide-2020-v5-Sept22update.pdf"
SURVEY_PRIVACY_URL = "https://www.stats.govt.nz/help-with-surveys/privacy-security-and-confidentiality-of-survey-data/"


def test_nz_pack_statsnz_suppression_under_6():
    """Stats NZ Microdata Output Guide Rule 4.11.4.1 requires suppressing unrounded counts below 6.
    Official source: https://www.stats.govt.nz/assets/Methods/Microdata-Output-Guide-2020-v5-Sept22update.pdf
    """
    enforcer = PrivacyEnforcer(country="nz")
    assert enforcer.country == "nz"
    assert enforcer.k_threshold == 6

    rule = get_country_rule("nz", "nz-statsnz-cell-suppression-under-6")
    assert rule["source_url"] == MOG_URL
    assert rule["threshold"] == 6

    # 5 responses: must be suppressed (raw counts of 4 and 5 must not be rounded to 6)
    sub_6 = [
        SurveyResponse(f"r{i}", "s1", {"region": "Auckland"}, {"satisfaction": 4.0})
        for i in range(5)
    ]
    cohort_suppressed = enforcer.evaluate_cohort({"region": "Auckland"}, sub_6)
    assert cohort_suppressed.is_anonymized is True
    assert cohort_suppressed.respondent_count == 5
    assert cohort_suppressed.average_scores == {}
    assert "below privacy threshold k=6 (NZ)" in cohort_suppressed.redaction_reason

    # 6 responses: meets k=6 floor
    at_6 = [
        SurveyResponse(f"r{i}", "s1", {"region": "Auckland"}, {"satisfaction": 4.0 + (i * 0.1)})
        for i in range(6)
    ]
    cohort_ok = enforcer.evaluate_cohort({"region": "Auckland"}, at_6)
    assert cohort_ok.is_anonymized is False
    assert cohort_ok.respondent_count == 6
    assert cohort_ok.average_scores["satisfaction"] == 4.25


def test_nz_pack_median_and_special_category_k10():
    """Stats NZ Microdata Output Guide Rules 4.4.1 & 4.3.4 suppress medians and growth/log means under 10.
    Official source: https://www.stats.govt.nz/assets/Methods/Microdata-Output-Guide-2020-v5-Sept22update.pdf
    """
    rule = get_country_rule("nz", "nz-statsnz-median-quantile-k10")
    assert rule["source_url"] == MOG_URL
    assert rule["threshold"] == 10

    enforcer = PrivacyEnforcer(country="nz")
    # 9 special-category responses -> suppressed
    sub_10 = [
        SurveyResponse(f"r{i}", "s1", {"health_flag": "yes"}, {"wellbeing": 3.5})
        for i in range(9)
    ]
    cohort_suppressed = enforcer.evaluate_cohort({"health_flag": "yes"}, sub_10, is_special_category=True)
    assert cohort_suppressed.is_anonymized is True
    assert cohort_suppressed.respondent_count == 9
    assert "special category protection active" in cohort_suppressed.redaction_reason
    assert "k=10 (NZ)" in cohort_suppressed.redaction_reason

    # 10 special-category responses -> allowed
    at_10 = [
        SurveyResponse(f"r{i}", "s1", {"health_flag": "yes"}, {"wellbeing": 4.0})
        for i in range(10)
    ]
    cohort_ok = enforcer.evaluate_cohort({"health_flag": "yes"}, at_10, is_special_category=True)
    assert cohort_ok.is_anonymized is False
    assert cohort_ok.respondent_count == 10
    assert cohort_ok.average_scores["wellbeing"] == 4.0


def test_nz_pack_social_magnitude_and_retention_rules():
    """Validates Stats NZ Rule 4.3.3 social magnitude (k=20) and 12-month survey data retention floor.
    Official sources:
      - https://www.stats.govt.nz/assets/Methods/Microdata-Output-Guide-2020-v5-Sept22update.pdf
      - https://www.stats.govt.nz/help-with-surveys/privacy-security-and-confidentiality-of-survey-data/
    """
    social_rule = get_country_rule("nz", "nz-statsnz-social-magnitude-k20")
    assert social_rule["source_url"] == MOG_URL
    assert social_rule["threshold"] == 20

    retention_rule = get_country_rule("nz", "nz-statsnz-survey-retention-months")
    assert retention_rule["source_url"] == SURVEY_PRIVACY_URL
    assert retention_rule["threshold"] == 12


def test_nz_explicit_country_choice_and_unknown_country_error():
    """Country is explicit (default preserves US k=5); unknown country codes fail closed."""
    default_enforcer = PrivacyEnforcer()
    assert default_enforcer.country == "us"
    assert default_enforcer.k_threshold == 5

    nz_enforcer = PrivacyEnforcer(country="NZ")
    assert nz_enforcer.country == "nz"
    assert nz_enforcer.k_threshold == 6

    with pytest.raises(ValueError) as exc:
        PrivacyEnforcer(country="zz")
    assert "Unknown country pack" in str(exc.value)
