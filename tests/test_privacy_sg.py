import pytest

from src.survey_runtime.models import SurveyResponse
from src.survey_runtime.packs import get_country_rule, load_country_pack
from src.survey_runtime.privacy import PrivacyEnforcer

SELECTED_TOPICS_PDF = "https://www.pdpc.gov.sg/assets/d1fbaa47-1471-4208-bfad-9f4bf33453ad"
BASIC_ANON_PDF = "https://www.pdpc.gov.sg/assets/f339d33f-63b9-4d92-bbe5-36b92a6e85e1"
DATA_BREACH_PAGE = (
    "https://www.pdpc.gov.sg/organisations/e-services/report-your-organisations-data-breach"
)

# 12 deterministic SG regulatory eval cases anchored to official PDPC documents.
SG_EVAL_CASES = [
    ("unknown_country_refusal", "zz", "external", 5, False, "VALUE_ERROR", None),
    ("invalid_sharing_scope", "sg", "public", 5, False, "VALUE_ERROR", None),
    ("external_k4_suppressed", "sg", "external", 4, False, "SUPPRESSED", "k=5 (SG)"),
    ("external_k5_allowed", "sg", "external", 5, False, "ALLOWED", None),
    ("internal_k2_suppressed", "sg", "internal", 2, False, "SUPPRESSED", "k=3 (SG)"),
    ("internal_k3_allowed", "sg", "internal", 3, False, "ALLOWED", None),
    ("annex_c_outlier_k1_suppressed", "sg", "external", 1, False, "SUPPRESSED", "k=5 (SG)"),
    ("annex_c_generalised_k5_allowed", "sg", "external", 5, False, "ALLOWED", None),
    ("special_category_internal_k9_suppressed", "sg", "internal", 9, True, "SUPPRESSED", "k=10 (SG)"),
    ("breach_scale_500_threshold", "sg", "meta", 500, False, "RULE_EQ", "sg-pdpa-breach-significant-scale"),
    ("breach_notify_3_days_threshold", "sg", "meta", 3, False, "RULE_EQ", "sg-pdpa-breach-notify-days"),
    ("default_us_preserved", None, "external", 4, False, "DEFAULT_US_K5", None),
]


@pytest.mark.parametrize(
    "case_name,country,scope,count,special,expected_outcome,expected_detail",
    SG_EVAL_CASES,
    ids=[c[0] for c in SG_EVAL_CASES],
)
def test_sg_eval_suite(
    case_name, country, scope, count, special, expected_outcome, expected_detail
):
    """Fixed 12-case Singapore PDPC evaluation matrix.

    Official sources:
    - PDPC Selected Topics Ch. 3 (Anonymisation): https://www.pdpc.gov.sg/assets/d1fbaa47-1471-4208-bfad-9f4bf33453ad
    - PDPC Guide to Basic Anonymisation (Annex C): https://www.pdpc.gov.sg/assets/f339d33f-63b9-4d92-bbe5-36b92a6e85e1
    - PDPC Data Breach Reporting: https://www.pdpc.gov.sg/organisations/e-services/report-your-organisations-data-breach
    """
    if expected_outcome == "VALUE_ERROR":
        with pytest.raises(ValueError):
            enforcer = PrivacyEnforcer(country=country)
            enforcer.evaluate_cohort(
                {"dept": "Eng"},
                [SurveyResponse("r0", "s-sg-0", {"dept": "Eng"}, {"score": 4.0})],
                sharing_scope=scope,
            )
        return

    if expected_outcome == "RULE_EQ":
        rule = get_country_rule("sg", expected_detail)
        assert rule["threshold"] == count
        assert rule["source_url"] == DATA_BREACH_PAGE
        assert rule["checked_on"] == "2026-12-04"
        return

    if expected_outcome == "DEFAULT_US_K5":
        enforcer = PrivacyEnforcer()
        assert enforcer.country == "us"
        assert enforcer.k_threshold == 5
        res = enforcer.evaluate_cohort(
            {"dept": "Ops"},
            [SurveyResponse(f"r{i}", "s-us-0", {"dept": "Ops"}, {"score": 4.0}) for i in range(count)],
        )
        assert res.is_anonymized is True
        assert "k=5 (US)" in res.redaction_reason
        return

    enforcer = PrivacyEnforcer(country=country)
    responses = [
        SurveyResponse(
            f"r{i}",
            f"s-{case_name}",
            {"occupation": "Banker" if "outlier" in case_name else "IT"},
            {"score": 4.0 + (i * 0.1)},
        )
        for i in range(count)
    ]
    cohort = enforcer.evaluate_cohort(
        {"occupation": "Banker" if "outlier" in case_name else "IT"},
        responses,
        is_special_category=special,
        sharing_scope=scope,
    )
    if expected_outcome == "SUPPRESSED":
        assert cohort.is_anonymized is True
        assert cohort.average_scores == {}
        assert expected_detail in cohort.redaction_reason
    else:
        assert cohort.is_anonymized is False
        assert cohort.respondent_count == count
        assert "score" in cohort.average_scores


def test_sg_pack_metadata_and_sources():
    """Verify all Singapore PDPC pack entries cite official .pdpc.gov.sg URLs."""
    pack = load_country_pack("sg")
    assert pack["country"] == "sg"
    assert pack["name"] == "Singapore"
    assert pack["checked_on"] == "2026-12-04"

    ext_rule = get_country_rule("sg", "sg-pdpc-external-k-anonymity")
    assert ext_rule["threshold"] == 5
    assert ext_rule["source_url"] == SELECTED_TOPICS_PDF

    int_rule = get_country_rule("sg", "sg-pdpc-internal-k-anonymity")
    assert int_rule["threshold"] == 3
    assert int_rule["source_url"] == SELECTED_TOPICS_PDF

    annex_rule = get_country_rule("sg", "sg-pdpc-basic-anon-k5-suppression")
    assert annex_rule["threshold"] == 5
    assert annex_rule["source_url"] == BASIC_ANON_PDF
