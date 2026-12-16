"""Offline language detection and Finnish-requirement classifier (EN / FI / VI)."""

from __future__ import annotations

import re
from typing import Any

from job_scout.models import LanguageAssessment, LanguageCode

_VIETNAMESE_CHARS = re.compile(r"[ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]")
_VIETNAMESE_WORDS = {
    "tuyển", "dụng", "thực", "tập", "sinh", "công", "ty", "việc", "làm",
    "kỹ", "sư", "cơ", "khí", "bảo", "mật", "an", "ninh", "mạng",
}
_FINNISH_WORDS = {
    "haemme", "etsimme", "työpaikka", "harjoittelija", "harjoittelu", "kesätyö",
    "tehtävä", "tarjoamme", "edellytämme", "osaaminen", "suomen", "kieli",
    "työkieli", "insinööri", "suunnittelija", "tietoturva", "kyberturvallisuus",
    "mekaniikka", "konetekniikka", "pääkaupunkiseutu",
    "ja", "tai", "sekä", "kanssa", "meillä", "sinulta",
}
_ENGLISH_WORDS = {
    "the", "and", "with", "for", "you", "will", "our", "team", "work", "experience",
    "intern", "internship", "trainee", "summer", "student", "thesis", "junior", "graduate",
    "engineer", "engineering", "security", "cybersecurity", "mechanical", "mechatronics",
    "design", "analyst", "developer", "management", "hardware", "software", "cloud",
    "system", "systems", "product", "manufacturing", "automation", "robotics",
    "operations", "specialist", "research", "requirements", "responsibilities",
    "apply", "english", "skills", "looking",
}


def detect_language(text: str) -> LanguageCode:
    """Fast heuristic language detector optimized for EN / FI / VI job posts."""
    lower = text.lower()
    if not lower.strip():
        return "unknown"

    vi_diacritics = len(_VIETNAMESE_CHARS.findall(lower))
    tokens = re.findall(r"[a-zà-ỹäöå]+", lower)
    if not tokens:
        return "unknown"

    vi_score = vi_diacritics * 2 + sum(3 for t in tokens if t in _VIETNAMESE_WORDS)
    fi_diacritics = lower.count("ä") + lower.count("ö")
    fi_score = fi_diacritics + sum(3 for t in tokens if t in _FINNISH_WORDS)
    en_score = sum(2 for t in tokens if t in _ENGLISH_WORDS)

    if vi_score >= 4 and vi_score >= fi_score and vi_score >= en_score:
        return "vi"
    if fi_score >= 4 and fi_score > en_score:
        return "fi"
    if en_score >= 2:
        return "en"
    if fi_score > 0:
        return "fi"
    if vi_score > 0:
        return "vi"
    return "unknown"


def assess_language(text: str, keywords_cfg: dict[str, Any]) -> LanguageAssessment:
    """Detect posting language and whether Finnish fluency is strictly required."""
    lower = text.lower()
    lang = detect_language(text)

    fi_required_phrases: list[str] = keywords_cfg.get("finnish_required_phrases", [])
    en_friendly_phrases: list[str] = keywords_cfg.get("english_friendly_phrases", [])

    matched_fi_req = [p for p in fi_required_phrases if p.lower() in lower]
    matched_en_ok = [p for p in en_friendly_phrases if p.lower() in lower]

    # Explicit Finnish-optional note (e.g. "Finnish is not required" / "Finnish is a plus")
    finnish_explicitly_optional = any(
        p in matched_en_ok
        for p in (
            "finnish is not required",
            "no finnish required",
            "finnish not required",
            "finnish is a plus",
            "finnish is an advantage",
            "suomen kieli katsotaan eduksi",
        )
    )

    if matched_fi_req and not finnish_explicitly_optional:
        return LanguageAssessment(
            language=lang,
            finnish_required=True,
            english_friendly=False,
            reason=f"Explicit Finnish requirement: '{matched_fi_req[0]}'",
        )

    if matched_en_ok:
        return LanguageAssessment(
            language=lang,
            finnish_required=False,
            english_friendly=True,
            reason=f"English-friendly signal: '{matched_en_ok[0]}'",
        )

    # If the posting itself is written predominantly in Finnish with no English-friendly note
    if lang == "fi":
        return LanguageAssessment(
            language="fi",
            finnish_required=True,
            english_friendly=False,
            reason="Posting written in Finnish with no English-working-language note",
        )

    return LanguageAssessment(
        language=lang,
        finnish_required=False,
        english_friendly=True,
        reason="No Finnish-only requirement detected",
    )
