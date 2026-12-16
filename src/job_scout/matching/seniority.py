"""Multilingual seniority level classifier (EN / FI / VI)."""

from __future__ import annotations

import re
from typing import Any


def _contains_term(text_lower: str, term: str) -> bool:
    escaped = re.escape(term.lower())
    # Word-boundary matching so "intern" doesn't match "international" or "internal"
    pattern = rf"(?<![a-z0-9à-ỹäöå]){escaped}(?![a-z0-9à-ỹäöå])"
    return re.search(pattern, text_lower) is not None


def detect_seniority_levels(
    title: str,
    description: str,
    keywords_cfg: dict[str, Any],
) -> list[str]:
    """Classify posting seniority levels; title signals take precedence over body signals."""
    seniority_map: dict[str, list[str]] = keywords_cfg.get("seniority", {})
    title_lower = title.lower()
    desc_lower = description.lower()

    title_matches: list[str] = []
    body_matches: list[str] = []

    for level, terms in seniority_map.items():
        if any(_contains_term(title_lower, t) for t in terms):
            title_matches.append(level)
        elif any(_contains_term(desc_lower, t) for t in terms):
            body_matches.append(level)

    if title_matches:
        # Preserve entry-level signals from body if title didn't mark senior
        combined = list(dict.fromkeys(title_matches + [b for b in body_matches if b in ("intern", "thesis", "student")]))
        return combined

    if body_matches:
        return body_matches

    return ["unknown"]
