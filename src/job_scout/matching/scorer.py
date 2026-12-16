"""Zero-LLM deterministic weighted scorer with clean Scorer protocol for future extensions."""

from __future__ import annotations

import re
from typing import Any, Protocol

from job_scout.matching.bm25 import BM25SkillScorer, RocchioFeedbackBooster
from job_scout.matching.duration import extract_duration
from job_scout.matching.language import assess_language
from job_scout.matching.seniority import detect_seniority_levels
from job_scout.models import GlobalFilters, JobPosting, MatchResult, SearchConfig


class JobScorer(Protocol):
    """Pluggable scorer interface (implemented deterministically now; optional Modal LLM later)."""

    def evaluate(
        self,
        job: JobPosting,
        searches: list[SearchConfig],
        filters: GlobalFilters,
    ) -> MatchResult: ...


def _contains_phrase(text_lower: str, phrase: str) -> bool:
    p = phrase.strip().lower()
    if not p:
        return False
    # For very short tokens like "c", "go", "hn", require strict boundaries
    escaped = re.escape(p)
    pattern = rf"(?<![a-z0-9à-ỹäöå]){escaped}(?![a-z0-9à-ỹäöå])"
    return re.search(pattern, text_lower) is not None


class DeterministicScorer:
    """Zero-LLM multilingual CV scorer combining rules, Okapi BM25, and Rocchio 👍/👎 feedback."""

    def __init__(
        self,
        profile_cfg: dict[str, Any],
        keywords_cfg: dict[str, Any],
        corpus_texts: list[str] | None = None,
        feedback_rows: list[dict[str, Any]] | None = None,
    ) -> None:
        self.profile_cfg = profile_cfg
        self.keywords_cfg = keywords_cfg
        self.bm25 = BM25SkillScorer(corpus_texts=corpus_texts)
        self.rocchio = RocchioFeedbackBooster(feedback_rows=feedback_rows)

    def _match_location(self, job: JobPosting) -> tuple[str, int]:
        haystack = f"{job.location} {job.title} {job.description[:600]}".lower()
        target_locations: dict[str, dict[str, Any]] = self.profile_cfg.get("target_locations", {})
        for loc_key, loc_data in target_locations.items():
            aliases = loc_data.get("aliases", [])
            if any(_contains_phrase(haystack, alias) for alias in aliases):
                return loc_key, int(loc_data.get("weight", 15))
        return "other", 0

    def _match_track_and_skills(self, job: JobPosting) -> tuple[str, int, list[str]]:
        full_lower = job.full_text().lower()
        title_lower = job.title.lower()

        best_track = "other"
        best_points = 0
        best_skills: list[str] = []

        profile_tracks: dict[str, dict[str, Any]] = self.profile_cfg.get("tracks", {})
        kw_tracks: dict[str, dict[str, list[str]]] = self.keywords_cfg.get("tracks", {})

        for track_name, track_cfg in profile_tracks.items():
            multilingual_terms: list[str] = []
            for lang_terms in kw_tracks.get(track_name, {}).values():
                multilingual_terms.extend(lang_terms)

            title_track_hits = [t for t in multilingual_terms if _contains_phrase(title_lower, t)]
            body_track_hits = [t for t in multilingual_terms if _contains_phrase(full_lower, t)]

            core_skills = track_cfg.get("core_skills", [])
            bonus_skills = track_cfg.get("bonus_skills", [])
            core_hits = [s for s in core_skills if _contains_phrase(full_lower, s)]
            bonus_hits = [s for s in bonus_skills if _contains_phrase(full_lower, s)]

            points = 0
            if title_track_hits:
                points += int(track_cfg.get("base_weight", 25)) + 10
            elif body_track_hits:
                points += int(track_cfg.get("base_weight", 25))

            # Combine exact skill hits with Okapi BM25 (rewards rare high-signal skills + length normalization)
            weighted_terms: dict[str, float] = {s: 2.0 for s in core_skills}
            weighted_terms.update({s: 1.0 for s in bonus_skills})
            bm25_raw = self.bm25.score_terms(job.full_text(), weighted_terms)
            bm25_points = min(round(bm25_raw * 2.5), 25)
            exact_skill_points = min(len(core_hits) * 4 + len(bonus_hits) * 2, 20)
            points += min(bm25_points + exact_skill_points, 45)

            skills = list(dict.fromkeys(core_hits + bonus_hits))
            if points > best_points:
                best_points = points
                best_track = track_name
                best_skills = skills

        return best_track, best_points, best_skills

    def evaluate(
        self,
        job: JobPosting,
        searches: list[SearchConfig],
        filters: GlobalFilters,
    ) -> MatchResult:
        full_text = job.full_text()
        full_lower = full_text.lower()
        title_lower = job.title.lower()

        rejection_reasons: list[str] = []

        # 1. Language assessment
        lang_assessment = assess_language(full_text, self.keywords_cfg)

        # 2. Location match
        matched_location, loc_points = self._match_location(job)

        # 3. Seniority classification
        detected_levels = detect_seniority_levels(job.title, job.description, self.keywords_cfg)

        # 4. Track & skill matching
        matched_track, track_points, matched_skills = self._match_track_and_skills(job)

        # 5. Excluded keywords check (profile + dynamic Discord filters)
        profile_excludes = self.profile_cfg.get("exclude_title_keywords", [])
        dynamic_excludes = filters.excluded_keywords

        # Only reject senior-exclude titles when user hasn't explicitly allowed "senior"
        allow_senior = "senior" in filters.allowed_levels
        if not allow_senior:
            for term in profile_excludes:
                if _contains_phrase(title_lower, term):
                    rejection_reasons.append(f"Excluded title keyword: '{term}'")
                    break

        for term in dynamic_excludes:
            if _contains_phrase(full_lower, term):
                rejection_reasons.append(f"User-excluded keyword: '{term}'")
                break

        # 6. Helsinki English-only rule
        if (
            matched_location == "helsinki"
            and filters.helsinki_english_only
            and lang_assessment.finnish_required
        ):
            rejection_reasons.append(f"Helsinki English-only filter: {lang_assessment.reason}")

        # 6b. Maximum internship duration filter (e.g. skip explicit 6-month roles for a 3-month summer break)
        duration = extract_duration(full_text)
        if (
            filters.max_intern_months
            and duration.min_months is not None
            and duration.min_months > filters.max_intern_months
            and any(lvl in ("intern", "student") for lvl in detected_levels)
        ):
            rejection_reasons.append(
                f"Duration too long: requires {duration.label} (max {filters.max_intern_months} months)"
            )

        # 7. Seniority filter against active allowed_levels
        allowed_set = {lvl.lower() for lvl in filters.allowed_levels}
        level_points = 0
        if any(lvl in allowed_set for lvl in detected_levels):
            level_points = 20
        elif "senior" in detected_levels and "senior" not in allowed_set:
            rejection_reasons.append(f"Seniority mismatch: detected {detected_levels}, allowed {sorted(allowed_set)}")
        elif "fulltime" in detected_levels and "fulltime" not in allowed_set and "intern" not in detected_levels:
            rejection_reasons.append(f"Seniority mismatch: detected {detected_levels}, allowed {sorted(allowed_set)}")
        elif detected_levels == ["unknown"]:
            # Unknown seniority is not hard-rejected if title/search strongly matches, but gets 0 seniority bonus
            # Unless only intern/thesis/student are allowed and there's no entry-level hint at all
            if allowed_set.issubset({"intern", "thesis", "student"}):
                rejection_reasons.append("No intern/thesis/student signal detected")

        # 8. Match against active saved searches
        matched_searches: list[str] = []
        search_keyword_bonus = 0
        active_searches = [s for s in searches if not s.paused]
        if active_searches:
            for s in active_searches:
                track_ok = s.track == "any" or s.track == matched_track
                loc_ok = not s.locations or matched_location in s.locations
                kw_ok = not s.keywords or any(_contains_phrase(full_lower, kw) for kw in s.keywords)
                lvl_ok = (
                    not s.levels
                    or any(lvl in {x.lower() for x in s.levels} for lvl in detected_levels)
                    or detected_levels == ["unknown"]
                )
                if track_ok and loc_ok and kw_ok and lvl_ok:
                    matched_searches.append(s.name)
                    search_keyword_bonus = 10
            if not matched_searches:
                rejection_reasons.append("Did not match any active saved search")

        # 9. Bonus for trusted student-targeted sources like JobTeaser + Rocchio 👍/👎 preference nudge
        source_bonus = 10 if "jobteaser" in job.source.lower() else 0
        feedback_delta = self.rocchio.score_adjustment(full_text)

        raw_score = loc_points + track_points + level_points + search_keyword_bonus + source_bonus + feedback_delta
        score = max(0, min(100, raw_score))

        # Threshold check
        effective_min_score = filters.min_score
        if matched_searches:
            matching_thresholds = [s.min_score for s in active_searches if s.name in matched_searches]
            if matching_thresholds:
                effective_min_score = min(effective_min_score, min(matching_thresholds))

        if score < effective_min_score:
            rejection_reasons.append(f"Score {score} below threshold {effective_min_score}")

        passed = len(rejection_reasons) == 0

        return MatchResult(
            job=job,
            passed=passed,
            score=score,
            matched_track=matched_track,
            matched_location=matched_location,
            detected_levels=detected_levels,
            language=lang_assessment,
            matched_skills=matched_skills[:10],
            matched_searches=matched_searches,
            rejection_reasons=rejection_reasons,
            feedback_delta=feedback_delta,
            duration_label=duration.label,
        )
