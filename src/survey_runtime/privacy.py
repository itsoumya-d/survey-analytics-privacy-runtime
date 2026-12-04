from typing import List, Dict, Optional
from pathlib import Path
from src.survey_runtime.models import SurveyResponse, AggregatedCohort
from src.survey_runtime.packs import load_country_pack
from src.survey_runtime.watch import check_rule_freshness


class PrivacyEnforcer:
    """Enforces country-specific k-anonymity thresholds on cohort aggregations."""

    def __init__(
        self,
        k_threshold: Optional[int] = None,
        country: str = "us",
        packs_dir: Optional[Path] = None,
        watch_dir: Optional[Path] = None
    ):
        self.country = country.strip().lower()
        self.pack_data = load_country_pack(self.country, base_dir=packs_dir)
        self.watch_dir = watch_dir

        # Determine pack certification date and check freshness against watched sources
        self.pack_date = self.pack_data.get("checked_on") or max(
            (r.get("checked_on", "2000-01-01") for r in self.pack_data.get("rules", [])),
            default="2000-01-01"
        )
        self.freshness_warnings = check_rule_freshness(
            self.country, self.pack_date, watch_dir=self.watch_dir
        )

        # Resolve special category and internal sharing k thresholds if present in pack
        self.special_category_k = 10
        self.internal_sharing_k: Optional[int] = None
        for rule in self.pack_data.get("rules", []):
            if rule.get("metric") == "special_category_k":
                self.special_category_k = int(rule["threshold"])
            elif rule.get("metric") == "internal_sharing_k":
                self.internal_sharing_k = int(rule["threshold"])

        if k_threshold is not None:
            if k_threshold < 1:
                raise ValueError("k_threshold must be >= 1")
            self.k_threshold = k_threshold
        else:
            resolved = None
            for rule in self.pack_data.get("rules", []):
                if rule.get("metric") == "k_anonymity":
                    resolved = int(rule["threshold"])
                    break
            if resolved is None or resolved < 1:
                raise ValueError(f"No valid k_anonymity rule defined for country '{self.country}'")
            self.k_threshold = resolved

    def get_rule(self, rule_id: str) -> Dict:
        for r in self.pack_data.get("rules", []):
            if r.get("id") == rule_id:
                return r
        raise KeyError(f"Rule '{rule_id}' not found in country pack '{self.country}'")

    def evaluate_cohort(
        self,
        demographics: Dict[str, str],
        responses: List[SurveyResponse],
        is_special_category: bool = False,
        sharing_scope: str = "external"
    ) -> AggregatedCohort:
        if sharing_scope not in ("external", "internal"):
            raise ValueError(
                f"Invalid sharing_scope: '{sharing_scope}'. Must be 'external' or 'internal'."
            )

        count = len(responses)
        if is_special_category:
            effective_k = self.special_category_k
        elif sharing_scope == "internal" and self.internal_sharing_k is not None:
            effective_k = self.internal_sharing_k
        else:
            effective_k = self.k_threshold

        if count < effective_k:
            reason = f"Cohort size {count} is below privacy threshold k={effective_k} ({self.country.upper()})"
            if is_special_category:
                reason += " - special category protection active"
            return AggregatedCohort(
                demographics=demographics,
                respondent_count=count,
                is_anonymized=True,
                average_scores={},
                redaction_reason=reason
            )

        # Compute averages across numeric score metrics
        score_sums: Dict[str, float] = {}
        score_counts: Dict[str, int] = {}

        for resp in responses:
            for metric, val in resp.scores.items():
                score_sums[metric] = score_sums.get(metric, 0.0) + val
                score_counts[metric] = score_counts.get(metric, 0) + 1

        averages = {
            metric: round(score_sums[metric] / score_counts[metric], 2)
            for metric in score_sums
        }

        return AggregatedCohort(
            demographics=demographics,
            respondent_count=count,
            is_anonymized=False,
            average_scores=averages
        )
