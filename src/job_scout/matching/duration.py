"""Multilingual internship duration extractor (EN / FI / VI)."""

from __future__ import annotations

import re

from pydantic import BaseModel


class DurationInfo(BaseModel):
    min_months: int | None = None
    max_months: int | None = None
    label: str = ""


# Matches ranges like "3-6 months", "3 to 6 months", "3–4 kk", "3 - 6 tháng"
_RANGE_MONTHS_RE = re.compile(
    r"\b(\d{1,2})\s*(?:-|–|—|to|à|đến)\s*(\d{1,2})\s*(?:months?|mos\.?|kk|kuukautta|tháng)\b",
    re.IGNORECASE,
)

# Matches single values like "6 months", "6-month", "6 kk", "6 tháng", "minimum 6 months"
_SINGLE_MONTHS_RE = re.compile(
    r"\b(?:min(?:imum|\.)?\s+|at\s+least\s+|ít\s+nhất\s+|tối\s+thiểu\s+|vähintään\s+)?(\d{1,2})\s*(?:-|\s)?(?:months?|month-long|mos\.?|kk|kuukautta|tháng)\b",
    re.IGNORECASE,
)

# Matches "1 year", "1-year", "12 months", "1 năm", "1 vuosi"
_YEAR_CONTRACT_RE = re.compile(
    r"\b(?:1|one)\s*(?:-|\s)?(?:year|yr|vuosi|vuoden|năm)\s*(?:contract|internship|program|trainee|fixed[- ]term|duration)?\b",
    re.IGNORECASE,
)

_HALF_YEAR_RE = re.compile(r"\b(?:half\s+a?\s*year|puoli\s+vuotta|nửa\s+năm)\b", re.IGNORECASE)


def extract_duration(text: str) -> DurationInfo:
    """Extract internship duration in months from EN / FI / VI job text."""
    if not text:
        return DurationInfo()

    # Check explicit ranges first so "3-6 months" gets min=3, max=6 (not min=6)
    range_match = _RANGE_MONTHS_RE.search(text)
    if range_match:
        lo, hi = int(range_match.group(1)), int(range_match.group(2))
        if 1 <= lo <= hi <= 24:
            return DurationInfo(min_months=lo, max_months=hi, label=f"{lo}–{hi} months")

    single_matches = [
        int(m.group(1))
        for m in _SINGLE_MONTHS_RE.finditer(text)
        if 1 <= int(m.group(1)) <= 24
    ]
    if single_matches:
        # Take the smallest explicit duration mentioned (conservative against false rejections)
        val = min(single_matches)
        return DurationInfo(min_months=val, max_months=val, label=f"{val} months")

    if _HALF_YEAR_RE.search(text):
        return DurationInfo(min_months=6, max_months=6, label="6 months")

    if _YEAR_CONTRACT_RE.search(text) and any(
        w in text.lower() for w in ("contract", "internship", "trainee", "duration", "fixed-term", "fixed term")
    ):
        return DurationInfo(min_months=12, max_months=12, label="12 months")

    return DurationInfo()
