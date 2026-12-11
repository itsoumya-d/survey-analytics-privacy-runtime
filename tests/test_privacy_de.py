import json
from pathlib import Path
import pytest

from src.survey_runtime.models import SurveyResponse
from src.survey_runtime.packs import get_country_rule, load_country_pack
from src.survey_runtime.privacy import PrivacyEnforcer

RDC_MICRODATA_PDF = (
    "https://www.forschungsdatenzentrum.de/sites/default/files/"
    "RDC_regulations-microdata_2022.pdf"
)
BDSG_38_URL = "https://www.gesetze-im-internet.de/bdsg_2018/__38.html"
BDSG_65_URL = "https://www.gesetze-im-internet.de/bdsg_2018/__65.html"
BSTATG_16_URL = "https://www.gesetze-im-internet.de/bstatg_1987/__16.html"

# 12 deterministic DE regulatory eval cases anchored to German RDC & BDSG sources.
DE_EVAL_CASES = [
    ("unknown_country_refusal", "zz", "external", 3, False, "VALUE_ERROR", None),
    ("invalid_sharing_scope", "de", "public", 3, False, "VALUE_ERROR", None),
    ("zero_cell_suppressed", "de", "external", 0, False, "SUPPRESSED", "k=3 (DE)"),
    ("sub_k2_suppressed", "de", "external", 2, False, "SUPPRESSED", "k=3 (DE)"),
    ("exact_k3_allowed", "de", "external", 3, False, "ALLOWED", None),
    ("quantile_sub_k5_suppressed", "de", "external", 5, True, "SUPPRESSED", "k=6 (DE)"),
    ("quantile_median_k6_allowed", "de", "external", 6, True, "ALLOWED", None),
    ("rdc_marginal_diff_2_rule", "de", "meta", 2, False, "RULE_EQ_RDC", "de-rdc-marginal-value-min-diff"),
    ("bdsg_38_dpo_staff_20_rule", "de", "meta", 20, False, "RULE_EQ_BDSG38", "de-bdsg-dpo-automated-staff"),
    ("bdsg_65_breach_notify_72h_rule", "de", "meta", 72, False, "RULE_EQ_BDSG65", "de-bdsg-breach-notify-hours"),
    ("default_us_k5_preserved", None, "external", 4, False, "DEFAULT_US_K5", None),
    ("explicit_override_k10_on_de", "de", "external", 9, False, "SUPPRESSED_K10", None),
]


@pytest.mark.parametrize(
    "case_name,country,scope,count,special,expected_outcome,expected_detail",
    DE_EVAL_CASES,
    ids=[c[0] for c in DE_EVAL_CASES],
)
def test_de_eval_suite(
    case_name, country, scope, count, special, expected_outcome, expected_detail
):
    """Fixed 12-case Germany RDC Microdata & BDSG evaluation matrix.

    Official sources:
    - RDC Regulations on the analysis of microdata (Jan 2022):
      https://www.forschungsdatenzentrum.de/sites/default/files/RDC_regulations-microdata_2022.pdf
    - BStatG Section 16: https://www.gesetze-im-internet.de/bstatg_1987/__16.html
    - BDSG Section 38: https://www.gesetze-im-internet.de/bdsg_2018/__38.html
    - BDSG Section 65: https://www.gesetze-im-internet.de/bdsg_2018/__65.html
    """
    if expected_outcome == "VALUE_ERROR":
        with pytest.raises(ValueError):
            enforcer = PrivacyEnforcer(country=country)
            enforcer.evaluate_cohort(
                {"region": "Berlin"},
                [SurveyResponse("r0", "s-de-0", {"region": "Berlin"}, {"score": 4.0})],
                sharing_scope=scope,
            )
        return

    if expected_outcome == "RULE_EQ_RDC":
        rule = get_country_rule("de", expected_detail)
        assert rule["threshold"] == count
        assert rule["source_url"] == RDC_MICRODATA_PDF
        assert rule["checked_on"] == "2026-12-11"
        return

    if expected_outcome == "RULE_EQ_BDSG38":
        rule = get_country_rule("de", expected_detail)
        assert rule["threshold"] == count
        assert rule["source_url"] == BDSG_38_URL
        assert rule["checked_on"] == "2026-12-11"
        return

    if expected_outcome == "RULE_EQ_BDSG65":
        rule = get_country_rule("de", expected_detail)
        assert rule["threshold"] == count
        assert rule["source_url"] == BDSG_65_URL
        assert rule["checked_on"] == "2026-12-11"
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

    if expected_outcome == "SUPPRESSED_K10":
        enforcer = PrivacyEnforcer(k_threshold=10, country=country)
        res = enforcer.evaluate_cohort(
            {"region": "Berlin"},
            [SurveyResponse(f"r{i}", "s-de-override", {"region": "Berlin"}, {"score": 4.2}) for i in range(count)],
        )
        assert res.is_anonymized is True
        assert "k=10 (DE)" in res.redaction_reason
        return

    enforcer = PrivacyEnforcer(country=country)
    responses = [
        SurveyResponse(
            f"r{i}",
            f"s-{case_name}",
            {"region": "Berlin"},
            {"score": 4.0 + (i * 0.05)},
        )
        for i in range(count)
    ]
    cohort = enforcer.evaluate_cohort(
        {"region": "Berlin"},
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


def test_de_pack_metadata_and_sources_lock():
    """Verify Germany pack cites official RDC & BDSG URLs and syncs with sources.lock.json."""
    pack = load_country_pack("de")
    assert pack["country"] == "de"
    assert pack["name"] == "Germany"
    assert pack["checked_on"] == "2026-12-11"

    k_rule = get_country_rule("de", "de-rdc-min-cases")
    assert k_rule["threshold"] == 3
    assert k_rule["source_url"] == RDC_MICRODATA_PDF

    med_rule = get_country_rule("de", "de-rdc-median-quantile-min-cases")
    assert med_rule["threshold"] == 6
    assert med_rule["source_url"] == RDC_MICRODATA_PDF

    root = Path(__file__).resolve().parent.parent
    lock = json.loads((root / "sources.lock.json").read_text(encoding="utf-8"))["sources"]
    de_urls = {entry["url"] for entry in lock if entry.get("country") == "de"}
    assert RDC_MICRODATA_PDF in de_urls
    assert BDSG_38_URL in de_urls
    assert BDSG_65_URL in de_urls
    assert BSTATG_16_URL in de_urls
