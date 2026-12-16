"""Core domain models for job postings, searches, filters, and match results."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

TrackType = Literal["cybersecurity", "mechanical", "any"]
SeniorityLevel = Literal["intern", "thesis", "student", "junior", "fulltime", "senior", "unknown"]
LanguageCode = Literal["en", "fi", "vi", "unknown"]


def _normalize_for_hash(value: str) -> str:
    cleaned = re.sub(r"\s+", " ", value.strip().lower())
    cleaned = re.sub(r"[^a-z0-9à-ỹäöå ]+", "", cleaned)
    return cleaned


class JobPosting(BaseModel):
    """Normalized job posting returned by any public scout or email ingester."""

    source: str
    external_id: str = ""
    title: str
    company: str = "Unknown"
    location: str = ""
    url: str
    description: str = ""
    salary: str | None = None
    remote_type: str | None = None
    posted_at: str | None = None
    raw_tags: list[str] = Field(default_factory=list)

    def dedupe_hash(self) -> str:
        """Stable hash across sources to prevent duplicate Discord alerts."""
        canonical_url = self.url.split("?")[0].rstrip("/").lower()
        if canonical_url and self.source != "email":
            key = f"url:{canonical_url}"
        else:
            key = (
                f"title:{_normalize_for_hash(self.title)}|"
                f"company:{_normalize_for_hash(self.company)}|"
                f"loc:{_normalize_for_hash(self.location)}"
            )
        return hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]

    def full_text(self) -> str:
        parts = [self.title, self.company, self.location, " ".join(self.raw_tags), self.description]
        return "\n".join(p for p in parts if p)


class SearchConfig(BaseModel):
    """Saved user search managed via Discord slash commands."""

    id: str
    name: str
    track: TrackType = "any"
    keywords: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=lambda: ["helsinki", "hcmc", "hanoi"])
    levels: list[str] = Field(default_factory=lambda: ["intern", "thesis", "student"])
    min_score: int = 35
    paused: bool = False
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


class GlobalFilters(BaseModel):
    """Global runtime filters adjustable from Discord (`/filters`, `/set-level`)."""

    allowed_levels: list[str] = Field(default_factory=lambda: ["intern", "thesis", "student"])
    helsinki_english_only: bool = True
    max_intern_months: int | None = 4
    min_score: int = 35
    excluded_keywords: list[str] = Field(default_factory=list)
    paused: bool = False


class LanguageAssessment(BaseModel):
    """Result of offline language & Finnish-requirement analysis."""

    language: LanguageCode = "unknown"
    finnish_required: bool = False
    english_friendly: bool = True
    reason: str = ""


class MatchResult(BaseModel):
    """Structured scoring & filter output for a candidate job posting."""

    job: JobPosting
    passed: bool
    score: int = 0
    matched_track: str = "other"
    matched_location: str = "other"
    detected_levels: list[str] = Field(default_factory=list)
    language: LanguageAssessment = Field(default_factory=LanguageAssessment)
    matched_skills: list[str] = Field(default_factory=list)
    matched_searches: list[str] = Field(default_factory=list)
    rejection_reasons: list[str] = Field(default_factory=list)
    feedback_delta: int = 0
    duration_label: str = ""
