import pytest

from src.survey_runtime.models import SurveyResponse
from src.survey_runtime.packs import get_country_rule
from src.survey_runtime.privacy import PrivacyEnforcer


def test_gb_unknown_country_raises_clear_error():
    """Refusal first: unknown country code raises ValueError rather than defaulting."""
    with pytest.raises(ValueError, match="Unknown country pack"):
        PrivacyEnforcer(country="xx")


def test_gb_pack_ico_recruitment_k5_worked_example():
    """Validates ICO worked example setting k=5 after k=3 permitted re-identification.
    Official source: https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/data-sharing/anonymisation/case-studies-on-pseudonymisation-and-anonymisation-techniques/case-study-pseudonymising-employee-data-for-recruitment-analytics/
    """
    source_url = (
        "https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/"
        "data-sharing/anonymisation/case-studies-on-pseudonymisation-and-anonymisation-techniques/"
        "case-study-pseudonymising-employee-data-for-recruitment-analytics/"
    )
    enforcer = PrivacyEnforcer(country="gb")
    assert enforcer.country == "gb"
    assert enforcer.k_threshold == 5

    rule = get_country_rule("gb", "gb-ico-k-anonymity")
    assert rule["source_url"] == source_url
    assert rule["threshold"] == 5

    k3_unsafe = [
        SurveyResponse(f"r{i}", "s-gb-1", {"office": "London"}, {"engagement": 4.2})
        for i in range(3)
    ]
    blocked = enforcer.evaluate_cohort({"office": "London"}, k3_unsafe)
    assert blocked.is_anonymized is True
    assert blocked.average_scores == {}
    assert "k=5 (GB)" in blocked.redaction_reason

    k5_safe = [
        SurveyResponse(f"r{i}", "s-gb-1", {"office": "London"}, {"engagement": 4.0 + (i * 0.1)})
        for i in range(5)
    ]
    allowed = enforcer.evaluate_cohort({"office": "London"}, k5_safe)
    assert allowed.is_anonymized is False
    assert allowed.respondent_count == 5
    assert allowed.average_scores["engagement"] == 4.2


def test_gb_pack_ons_births_deaths_small_cell_suppression():
    """Validates ONS small-cell minimum threshold of less than 5 (< 5 suppressed).
    Official source: https://www.ons.gov.uk/methodology/methodologytopicsandstatisticalconcepts/disclosurecontrol/policyonprotectingconfidentialityintablesofbirthanddeathstatistics
    """
    source_url = (
        "https://www.ons.gov.uk/methodology/methodologytopicsandstatisticalconcepts/"
        "disclosurecontrol/policyonprotectingconfidentialityintablesofbirthanddeathstatistics"
    )
    rule = get_country_rule("gb", "gb-ons-cell-suppression")
    assert rule["source_url"] == source_url
    assert rule["threshold"] == 5

    enforcer = PrivacyEnforcer(country="gb")
    under_five = [
        SurveyResponse(f"r{i}", "s-gb-2", {"region": "South East"}, {"wellbeing": 3.8})
        for i in range(4)
    ]
    suppressed = enforcer.evaluate_cohort({"region": "South East"}, under_five)
    assert suppressed.is_anonymized is True


def test_gb_pack_ons_social_survey_open_sample_bound_and_default_preserved():
    """Validates ONS open-data microdata cut-down sample bound (10%) and default='us'.
    Official source: https://www.ons.gov.uk/methodology/methodologytopicsandstatisticalconcepts/disclosurecontrol/policyforsocialsurveymicrodata
    """
    source_url = (
        "https://www.ons.gov.uk/methodology/methodologytopicsandstatisticalconcepts/"
        "disclosurecontrol/policyforsocialsurveymicrodata"
    )
    rule = get_country_rule("gb", "gb-ons-open-sample-max-pct")
    assert rule["source_url"] == source_url
    assert rule["threshold"] == 10

    default_enforcer = PrivacyEnforcer()
    assert default_enforcer.country == "us"
