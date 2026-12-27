"""Runs the original `check_sample_ratio_mismatch` of this repo and writes fixtures/check_sample_ratio_mismatch.json.

The Rust core in rust/check_sample_ratio_mismatch must give the same answer for every case.
"""

import dataclasses
import enum
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from src.survey_runtime.campaign_incrementality import check_sample_ratio_mismatch  # noqa: E402

# Each case: ("short_name", [first argument, second argument, ...]).
CASES = [
    # 6 normal cases
    ("exact_50_50_split", [500, 500, 0.5]),
    ("mild_imbalance_50_50", [520, 480, 0.5]),
    ("severe_srm_50_50", [600, 400, 0.5]),
    ("unequal_allocation_70_30", [705, 295, 0.7]),
    ("small_holdout_10_90", [115, 885, 0.1]),
    ("small_sample_split", [12, 8, 0.5]),
    # 6 hard cases
    ("zero_treatment_users", [0, 100, 0.5]),
    ("negative_control_users", [100, -5, 0.5]),
    ("limit_extreme_skew", [9900, 100, 0.5]),
    ("limit_tiny_valid_counts", [1, 1, 0.5]),
    ("invalid_share_zero", [50, 50, 0.0]),
    ("invalid_share_one", [50, 50, 1.0]),
]


def call(args):
    """Calls the original function with the arguments of one case."""
    return check_sample_ratio_mismatch(*args)


def plain(value):
    """Turns a result into plain JSON data."""
    if dataclasses.is_dataclass(value):
        return plain(dataclasses.asdict(value))
    if isinstance(value, enum.Enum):
        return plain(value.value)
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted(plain(v) for v in value)
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def main():
    cases = []
    for name, args in CASES:
        case = {"name": name, "args": plain(args)}
        try:
            case["expected"] = plain(call(args))
        except Exception as error:
            case["error"] = type(error).__name__
        cases.append(case)
    data = {"unit": "check_sample_ratio_mismatch", "source": "src/survey_runtime/campaign_incrementality.py:check_sample_ratio_mismatch", "cases": cases}
    out = ROOT / "fixtures" / "check_sample_ratio_mismatch.json"
    out.parent.mkdir(exist_ok=True)
    text = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False)
    out.write_text(text + "\n", encoding="utf-8")
    print(f"{len(cases)} cases written to fixtures/check_sample_ratio_mismatch.json")


if __name__ == "__main__":
    main()
