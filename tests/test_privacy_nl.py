import json
from pathlib import Path
import pytest

from src.survey_runtime.models import SurveyResponse
from src.survey_runtime.packs import get_country_rule, load_country_pack
from src.survey_runtime.privacy import PrivacyEnforcer

CBS_MICRODATA_PDF = (
    "https://www.cbs.nl/-/media/cbs-op-maat/zelf-onderzoek-doen/microdataportaal/"
    "guidelines-on-output-of-the-microdataenvironment-of-cbs-version-january-2026.pdf"
)
AP_BREACH_PAGE = (
    "https://www.autoriteitpersoonsgegevens.nl/en/themes/security/data-breaches/"
    "this-is-how-you-report-a-data-breach"
)

# 12 deterministic NL regulatory eval cases anchored to official CBS & AP publications.
NL_EVAL_CASES = [
    ("unknown_country_refusal", "zz", "external", 10, False, "VALUE_ERROR", None),
    ("invalid_sharing_scope", "nl", "public", 10, False, "VALUE_ERROR", None),
    ("zero_cell_suppressed", "nl", "external", 0, False, "SUPPRESSED", "k=10 (NL)"),
    ("sub_k9_suppressed", "nl", "external", 9, False, "SUPPRESSED", "k=10 (NL)"),
    ("exact_k10_allowed", "nl", "external", 10, False, "ALLOWED", None),
    ("cbs_table4a_activity1_14_allowed", "nl", "external", 14, False, "ALLOWED", None),
    ("special_median_k19_suppressed", "nl", "external", 19, True, "SUPPRESSED", "k=20 (NL)"),
    ("special_median_k20_allowed", "nl", "external", 20, True, "ALLOWED", None),
    ("cbs_group_disclosure_90pct_rule", "nl", "meta", 90, False, "RULE_EQ_CBS", "nl-cbs-group-disclosure-max-pct"),
    ("cbs_dominance_50pct_rule", "nl", "meta", 50, False, "RULE_EQ_CBS", "nl-cbs-dominance-max-share-pct"),
    ("ap_breach_notify_72h_rule", "nl", "meta", 72, False, "RULE_EQ_AP", "nl-ap-gdpr-breach-notify-hours"),
    ("default_us_k5_preserved", None, "external", 4, False, "DEFAULT_US_K5", None),
]


@pytest.mark.parametrize(
    "case_name,country,scope,count,special,expected_outcome,expected_detail",
    NL_EVAL_CASES,
    ids=[c[0] for c in NL_EVAL_CASES],
)
def test_nl_eval_suite(
    case_name, country, scope, count, special, expected_outcome, expected_detail
):
    """Fixed 12-case Netherlands CBS Microdata & AP AVG evaluation matrix.

    Official sources:
    - CBS Microdata Output Guidelines (Jan 2026):
      https://www.cbs.nl/-/media/cbs-op-maat/zelf-onderzoek-doen/microdataportaal/guidelines-on-output-of-the-microdataenvironment-of-cbs-version-january-2026.pdf
    - Autoriteit Persoonsgegevens Data Breach 72h Rule:
      https://www.autoriteitpersoonsgegevens.nl/en/themes/security/data-breaches/this-is-how-you-report-a-data-breach
    """
    if expected_outcome == "VALUE_ERROR":
        with pytest.raises(ValueError):
            enforcer = PrivacyEnforcer(country=country)
            enforcer.evaluate_cohort(
                {"region": "Region 1"},
                [SurveyResponse("r0", "s-nl-0", {"region": "Region 1"}, {"score": 4.0})],
                sharing_scope=scope,
            )
        return

    if expected_outcome == "RULE_EQ_CBS":
        rule = get_country_rule("nl", expected_detail)
        assert rule["threshold"] == count
        assert rule["source_url"] == CBS_MICRODATA_PDF
        assert rule["checked_on"] == "2026-12-06"
        return

    if expected_outcome == "RULE_EQ_AP":
        rule = get_country_rule("nl", expected_detail)
        assert rule["threshold"] == count
        assert rule["source_url"] == AP_BREACH_PAGE
        assert rule["checked_on"] == "2026-12-06"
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
            {"region": "Region 1"},
            {"score": 4.0 + (i * 0.05)},
        )
        for i in range(count)
    ]
    cohort = enforcer.evaluate_cohort(
        {"region": "Region 1"},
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


def test_nl_pack_metadata_and_sources_lock():
    """Verify Netherlands pack cites official CBS / AP URLs and syncs with sources.lock.json."""
    pack = load_country_pack("nl")
    assert pack["country"] == "nl"
    assert pack["name"] == "Netherlands"
    assert pack["checked_on"] == "2026-12-06"

    k_rule = get_country_rule("nl", "nl-cbs-min-cell-observations")
    assert k_rule["threshold"] == 10
    assert k_rule["source_url"] == CBS_MICRODATA_PDF

    med_rule = get_country_rule("nl", "nl-cbs-median-special-category-k")
    assert med_rule["threshold"] == 20
    assert med_rule["source_url"] == CBS_MICRODATA_PDF

    root = Path(__file__).resolve().parent.parent
    lock = json.loads((root / "sources.lock.json").read_text(encoding="utf-8"))["sources"]
    nl_urls = {entry["url"] for entry in lock if entry.get("country") == "nl"}
    assert CBS_MICRODATA_PDF in nl_urls
    assert AP_BREACH_PAGE in nl_urls
