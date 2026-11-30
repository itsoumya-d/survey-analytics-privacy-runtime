import pytest
from src.survey_runtime.models import SurveyResponse
from src.survey_runtime.privacy import PrivacyEnforcer
from src.survey_runtime.packs import get_country_rule


def test_au_pack_oaic_k_anonymity_floor():
    """Validates OAIC (Office of the Australian Information Commissioner) k=5 anonymity floor under Privacy Act 1988 (Cth).
    Official source: https://www.oaic.gov.au/privacy/privacy-guidance-for-organisations-and-government-agencies/more-guidance/de-identification-and-the-privacy-act
    """
    source_url = "https://www.oaic.gov.au/privacy/privacy-guidance-for-organisations-and-government-agencies/more-guidance/de-identification-and-the-privacy-act"
    enforcer = PrivacyEnforcer(country="au")
    assert enforcer.country == "au"
    assert enforcer.k_threshold == 5

    rule = get_country_rule("au", "au-oaic-k-anonymity")
    assert rule["source_url"] == source_url
    assert rule["threshold"] == 5

    # 4 responses: must be redacted
    sub_k_responses = [
        SurveyResponse(f"r{i}", "s1", {"location": "Sydney"}, {"satisfaction": 4.0})
        for i in range(4)
    ]
    cohort_sub = enforcer.evaluate_cohort({"location": "Sydney"}, sub_k_responses)
    assert cohort_sub.is_anonymized is True
    assert cohort_sub.respondent_count == 4
    assert cohort_sub.average_scores == {}
    assert "below privacy threshold k=5 (AU)" in cohort_sub.redaction_reason

    # 5 responses: meets k=5 floor
    k_responses = [
        SurveyResponse(f"r{i}", "s1", {"location": "Sydney"}, {"satisfaction": 4.0 + (i * 0.1)})
        for i in range(5)
    ]
    cohort_ok = enforcer.evaluate_cohort({"location": "Sydney"}, k_responses)
    assert cohort_ok.is_anonymized is False
    assert cohort_ok.respondent_count == 5
    assert cohort_ok.average_scores["satisfaction"] == 4.2


def test_au_pack_abs_cell_suppression():
    """Validates Australian Bureau of Statistics (ABS) Statistical Disclosure Control.
    Official source: https://www.abs.gov.au/about/data-services/data-confidentiality-guide
    """
    source_url = "https://www.abs.gov.au/about/data-services/data-confidentiality-guide"
    rule = get_country_rule("au", "au-abs-cell-suppression")
    assert rule["source_url"] == source_url
    assert rule["threshold"] == 5


def test_au_pack_health_sensitive_category_redaction():
    """Validates OAIC health & biometric sensitive category protection (k=10) under APP 11.
    Official source: https://www.oaic.gov.au/privacy/privacy-guidance-for-organisations-and-government-agencies/health-service-providers
    """
    source_url = "https://www.oaic.gov.au/privacy/privacy-guidance-for-organisations-and-government-agencies/health-service-providers"
    rule = get_country_rule("au", "au-oaic-health-sensitive-category")
    assert rule["source_url"] == source_url
    assert rule["threshold"] == 10

    enforcer = PrivacyEnforcer(country="au")

    # 9 responses with special category flag: must be suppressed because k < 10
    special_responses = [
        SurveyResponse(f"r{i}", "s1", {"health_support_needed": "yes"}, {"wellbeing": 3.5})
        for i in range(9)
    ]
    cohort_special = enforcer.evaluate_cohort(
        {"health_support_needed": "yes"},
        special_responses,
        is_special_category=True
    )
    assert cohort_special.is_anonymized is True
    assert cohort_special.respondent_count == 9
    assert "special category protection active" in cohort_special.redaction_reason
    assert "k=10 (AU)" in cohort_special.redaction_reason

    # 10 responses with special category flag: allowed
    special_10_responses = [
        SurveyResponse(f"r{i}", "s1", {"health_support_needed": "yes"}, {"wellbeing": 4.0})
        for i in range(10)
    ]
    cohort_special_ok = enforcer.evaluate_cohort(
        {"health_support_needed": "yes"},
        special_10_responses,
        is_special_category=True
    )
    assert cohort_special_ok.is_anonymized is False
    assert cohort_special_ok.respondent_count == 10
    assert cohort_special_ok.average_scores["wellbeing"] == 4.0
