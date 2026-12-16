"""Fuzzy cross-source deduplication (company normalization + title token Jaccard)."""

from __future__ import annotations

import re

_COMPANY_STOP_SUFFIXES = {
    "oy", "oyj", "ab", "as", "aps", "ltd", "limited", "inc", "incorporated",
    "corp", "corporation", "co", "company", "gmbh", "ag", "llc", "plc", "sa",
    "nv", "bv", "group", "holdings", "suomi", "finland", "vietnam", "vn",
    "global", "international", "solutions", "technologies", "technology",
    "services", "systems", "nordic", "nordics", "europe",
}

_TITLE_NOISE_TOKENS = {
    "2025", "2026", "2027", "2028", "summer", "spring", "autumn", "fall", "winter",
    "helsinki", "espoo", "vantaa", "finland", "suomi", "hanoi", "hcmc", "vietnam",
    "remote", "hybrid", "onsite", "on-site", "full", "time", "part", "new",
    "the", "and", "for", "with", "in", "at", "of", "to", "a", "an",
}


def normalize_company(company: str) -> str:
    """Normalize company names so 'F-Secure Oyj' == 'F-Secure' and 'Bosch Vietnam Ltd' == 'Bosch'."""
    lower = re.sub(r"[^a-z0-9à-ỹäöå]+", " ", company.lower()).strip()
    tokens = [t for t in lower.split() if t and t not in _COMPANY_STOP_SUFFIXES]
    if not tokens:
        return lower
    return " ".join(tokens)


def tokenize_title(title: str) -> set[str]:
    """Extract meaningful title tokens, stripping years/cities/punctuation."""
    lower = re.sub(r"[^a-z0-9à-ỹäöå]+", " ", title.lower()).strip()
    tokens = {t for t in lower.split() if len(t) >= 2 and t not in _TITLE_NOISE_TOKENS}
    return tokens


def _companies_match(norm_a: str, norm_b: str) -> bool:
    if not norm_a or not norm_b or norm_a == "unknown" or norm_b == "unknown":
        return False
    if norm_a == norm_b:
        return True
    if len(norm_a) >= 4 and len(norm_b) >= 4 and (norm_a in norm_b or norm_b in norm_a):
        return True
    toks_a = set(norm_a.split())
    toks_b = set(norm_b.split())
    if not toks_a or not toks_b:
        return False
    overlap = len(toks_a & toks_b) / max(len(toks_a), len(toks_b))
    return overlap >= 0.8


def title_jaccard(tokens_a: set[str], tokens_b: set[str]) -> float:
    if not tokens_a or not tokens_b:
        return 0.0
    union = tokens_a | tokens_b
    return len(tokens_a & tokens_b) / len(union)


class FuzzyDeduplicator:
    """Tracks normalized (company, title_tokens) pairs to stop cross-board double alerts."""

    def __init__(self, existing_pairs: list[tuple[str, str]] | None = None, threshold: float = 0.72) -> None:
        self.threshold = threshold
        self._entries: list[tuple[str, set[str]]] = []
        for title, company in existing_pairs or []:
            self.add(title, company)

    def add(self, title: str, company: str) -> None:
        norm_comp = normalize_company(company)
        title_toks = tokenize_title(title)
        if norm_comp and title_toks:
            self._entries.append((norm_comp, title_toks))

    def is_duplicate(self, title: str, company: str) -> bool:
        norm_comp = normalize_company(company)
        title_toks = tokenize_title(title)
        if not norm_comp or not title_toks:
            return False
        for existing_comp, existing_toks in self._entries:
            if _companies_match(norm_comp, existing_comp):
                if title_jaccard(title_toks, existing_toks) >= self.threshold:
                    return True
        return False
