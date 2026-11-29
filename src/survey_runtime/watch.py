"""Runtime utilities for regulatory source freshness checking."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional


def load_source_freshness(country: str, watch_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Loads source monitoring entries from watch/latest.json matching the target country."""
    if watch_dir is None:
        watch_dir = Path("watch")
    latest_file = watch_dir / "latest.json"
    if not latest_file.exists():
        return []

    try:
        with open(latest_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return []

    target = country.strip().lower()
    sources = data.get("sources", {})
    return [
        {"url": url, **details}
        for url, details in sources.items()
        if details.get("country", "").lower() == target
    ]


def check_rule_freshness(
    country: str,
    pack_date_str: str,
    watch_dir: Optional[Path] = None
) -> List[str]:
    """Compares the country pack certification date against upstream source change timestamps.

    Returns a list of warning messages if any upstream source was modified after pack_date_str.
    """
    records = load_source_freshness(country, watch_dir)
    warnings: List[str] = []

    for rec in records:
        last_changed = rec.get("last_changed")
        if not last_changed:
            continue
        # ISO string date comparison (YYYY-MM-DD)
        if last_changed > pack_date_str:
            url = rec.get("url", "unknown url")
            title = rec.get("title", url)
            warnings.append(
                f"Source freshness alert for [{country.upper()}]: '{title}' ({url}) changed on "
                f"{last_changed}, which is newer than country pack certified date {pack_date_str}."
            )

    return warnings
