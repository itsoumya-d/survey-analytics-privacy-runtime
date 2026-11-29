#!/usr/bin/env python3
"""Daily watch script for monitoring upstream regulatory source documents.

Fetches URLs declared in sources.lock.json, normalizes HTML text, computes SHA-256 digests,
and records diffs into watch/<country>/<YYYY-MM-DD>.json when content changes.
"""

from __future__ import annotations

import argparse
import datetime
import difflib
import hashlib
import json
import re
import sys
import urllib.request
import urllib.error
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional


def clean_html(html_text: str) -> str:
    """Strips markup, scripts, and styling from HTML and normalizes whitespace."""
    if not html_text:
        return ""
    # Strip script and style blocks
    cleaned = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html_text, flags=re.DOTALL | re.IGNORECASE)
    # Strip HTML tags
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    # Decode basic entities
    cleaned = cleaned.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    # Normalize consecutive whitespace
    lines = [re.sub(r"\s+", " ", line).strip() for line in cleaned.splitlines()]
    return "\n".join(line for line in lines if line)


def compute_content_hash(text: str) -> str:
    """Calculates deterministic SHA-256 hex digest for normalized content."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def default_fetcher(url: str, timeout: int = 15) -> str:
    """Fetches URL contents over HTTP/HTTPS with standard user agent."""
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "SurveyAnalyticsPrivacyWatcher/1.0 (+https://github.com/itsoumya-d)"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        return resp.read().decode(charset, errors="replace")


def check_sources(
    sources_lock_path: Path,
    output_dir: Path,
    date_str: Optional[str] = None,
    fetcher: Optional[Callable[[str], str]] = None
) -> Dict[str, Any]:
    """Inspects sources listed in sources_lock_path, detects diffs, and updates watch/ records."""
    if date_str is None:
        date_str = datetime.date.today().isoformat()
    if fetcher is None:
        fetcher = default_fetcher

    sources_lock_path = Path(sources_lock_path)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    if not sources_lock_path.exists():
        return {"status": "error", "message": f"Lock file not found: {sources_lock_path}"}

    with open(sources_lock_path, "r", encoding="utf-8") as f:
        lock_data = json.load(f)

    latest_file = output_dir / "latest.json"
    latest_data: Dict[str, Any] = {"last_checked": date_str, "sources": {}}
    if latest_file.exists():
        try:
            with open(latest_file, "r", encoding="utf-8") as f:
                latest_data = json.load(f)
        except Exception:
            latest_data = {"last_checked": date_str, "sources": {}}

    sources_map = latest_data.get("sources", {})
    changes_detected = 0
    errors_encountered = 0
    checked_count = 0

    sources = lock_data.get("sources", [])
    for src in sources:
        url = src.get("url")
        country = src.get("country", "general").lower()
        title = src.get("title", url)
        if not url:
            continue

        checked_count += 1
        existing_record = sources_map.get(url, {})
        old_hash = existing_record.get("hash")
        old_text = existing_record.get("cached_text", "")

        try:
            raw_html = fetcher(url)
            normalized_text = clean_html(raw_html)
            new_hash = compute_content_hash(normalized_text)

            if old_hash and old_hash != new_hash:
                diff_generator = difflib.unified_diff(
                    old_text.splitlines(),
                    normalized_text.splitlines(),
                    fromfile=f"{url} ({old_hash[:8]})",
                    tofile=f"{url} ({new_hash[:8]})",
                    lineterm=""
                )
                diff_lines = list(diff_generator)[:100]

                # Save dated change artifact
                country_dir = output_dir / country
                country_dir.mkdir(parents=True, exist_ok=True)
                change_file = country_dir / f"{date_str}.json"
                change_payload = {
                    "source_url": url,
                    "country": country,
                    "title": title,
                    "previous_hash": old_hash,
                    "new_hash": new_hash,
                    "diff_lines": diff_lines,
                    "detected_at": date_str
                }
                with open(change_file, "w", encoding="utf-8") as cf:
                    json.dump(change_payload, cf, indent=2)

                changes_detected += 1
                last_changed = date_str
            else:
                last_changed = existing_record.get("last_changed", date_str)

            sources_map[url] = {
                "country": country,
                "title": title,
                "hash": new_hash,
                "last_changed": last_changed,
                "last_checked": date_str,
                "cached_text": normalized_text[:5000],  # Keep sample for future diff generation
                "status": "ok"
            }
        except Exception as e:
            errors_encountered += 1
            sources_map[url] = {
                "country": country,
                "title": title,
                "hash": old_hash or "",
                "last_changed": existing_record.get("last_changed", date_str),
                "last_checked": date_str,
                "status": f"error: {str(e)[:100]}"
            }

    latest_data["last_checked"] = date_str
    latest_data["sources"] = sources_map
    with open(latest_file, "w", encoding="utf-8") as f:
        json.dump(latest_data, f, indent=2)

    return {
        "status": "ok",
        "date": date_str,
        "checked": checked_count,
        "changes": changes_detected,
        "errors": errors_encountered
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitor regulatory sources declared in sources.lock.json")
    parser.add_argument("--sources", default="sources.lock.json", help="Path to sources.lock.json")
    parser.add_argument("--output", default="watch", help="Output directory for watch records")
    parser.add_argument("--date", default=None, help="Override date string (YYYY-MM-DD)")
    args = parser.parse_args()

    result = check_sources(Path(args.sources), Path(args.output), args.date)
    print(f"Regulatory source watch completed: {result['checked']} checked, {result['changes']} changes, {result['errors']} errors.")
    # Script always exits 0 so transient network blips do not fail automated workflows
    return 0


if __name__ == "__main__":
    sys.exit(main())
