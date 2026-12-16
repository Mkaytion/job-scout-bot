"""End-to-end scouting pipeline: fetch -> deduplicate -> score -> notify."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

import httpx

from job_scout.config import (
    Settings,
    get_settings,
    load_ats_targets,
    load_keywords_config,
    load_profile_config,
)
from job_scout.db import Database
from job_scout.discord_app.embeds import post_matches_to_discord
from job_scout.matching.dedupe import FuzzyDeduplicator
from job_scout.matching.scorer import DeterministicScorer
from job_scout.models import JobPosting, MatchResult
from job_scout.scouts.ats import (
    AshbyScout,
    GreenhouseScout,
    LeverScout,
    SmartRecruitersScout,
    TeamtailorScout,
    WorkdayScout,
)
from job_scout.scouts.base import DEFAULT_HEADERS, BaseScout
from job_scout.scouts.email_imap import EmailAlertScout
from job_scout.scouts.finland import DuunitoriScout, TyomarkkinatoriScout
from job_scout.scouts.vietnam import TopDevScout

logger = logging.getLogger(__name__)


@dataclass
class ScoutRunSummary:
    skipped_paused: bool = False
    total_fetched: int = 0
    new_candidates: int = 0
    matched: int = 0
    notified: int = 0
    errors: list[str] = field(default_factory=list)
    matches: list[MatchResult] = field(default_factory=list)


def _build_default_scouts(settings: Settings, include_email: bool = True) -> list[BaseScout]:
    ats_cfg = load_ats_targets(settings.resolve_config_dir())
    scouts: list[BaseScout] = [
        GreenhouseScout(ats_cfg.get("greenhouse", [])),
        LeverScout(ats_cfg.get("lever", [])),
        AshbyScout(ats_cfg.get("ashby", [])),
        SmartRecruitersScout(ats_cfg.get("smartrecruiters", [])),
        TeamtailorScout(ats_cfg.get("teamtailor", [])),
        WorkdayScout(ats_cfg.get("workday", [])),
        DuunitoriScout(),
        TyomarkkinatoriScout(),
        TopDevScout(),
    ]
    if include_email and settings.imap_configured:
        scouts.append(EmailAlertScout(settings))
    return scouts


def _collect_queries(searches_keywords: list[list[str]]) -> list[str]:
    unique: list[str] = []
    for group in searches_keywords:
        for kw in group:
            k = kw.strip()
            if k and k not in unique:
                unique.append(k)
    return unique


async def run_scout_cycle(
    settings: Settings | None = None,
    db: Database | None = None,
    scouts: list[BaseScout] | None = None,
    dry_run: bool = False,
    include_email: bool = True,
) -> ScoutRunSummary:
    cfg = settings or get_settings()
    owns_db = db is None
    database = db or Database.from_settings(cfg)
    summary = ScoutRunSummary()

    try:
        filters = database.get_filters()
        if filters.paused:
            summary.skipped_paused = True
            return summary

        searches = database.seed_default_searches_if_empty()
        active_searches = [s for s in searches if not s.paused]
        if not active_searches:
            summary.skipped_paused = True
            return summary

        config_dir = cfg.resolve_config_dir()
        queries = _collect_queries([s.keywords for s in active_searches])
        active_scouts = scouts if scouts is not None else _build_default_scouts(cfg, include_email=include_email)

        raw_jobs: list[JobPosting] = []
        async with httpx.AsyncClient(headers=DEFAULT_HEADERS, follow_redirects=True) as client:
            tasks = [scout.fetch(client, queries) for scout in active_scouts]
            results = await asyncio.gather(*tasks, return_exceptions=True)

            for scout, outcome in zip(active_scouts, results, strict=False):
                if isinstance(outcome, Exception):
                    msg = f"Scout '{scout.name}' error: {outcome}"
                    logger.warning(msg)
                    summary.errors.append(msg)
                    continue
                raw_jobs.extend(outcome)

        summary.total_fetched = len(raw_jobs)

        # Fit Okapi BM25 on the live batch corpus + Rocchio booster on past 👍/👎 feedback
        scorer = DeterministicScorer(
            profile_cfg=load_profile_config(config_dir),
            keywords_cfg=load_keywords_config(config_dir),
            corpus_texts=[j.full_text() for j in raw_jobs],
            feedback_rows=database.list_feedback(),
        )

        # Exact hash + fuzzy cross-source deduplication against shared DB
        seen_hashes = database.get_all_seen_hashes()
        fuzzy_deduper = FuzzyDeduplicator(database.get_recent_seen_signatures(limit=500))
        passing_matches: list[MatchResult] = []
        to_mark_seen: list[tuple[JobPosting, int, bool, str]] = []

        for job in raw_jobs:
            job_hash = job.dedupe_hash()
            if job_hash in seen_hashes:
                continue
            seen_hashes.add(job_hash)

            if fuzzy_deduper.is_duplicate(job.title, job.company):
                if not dry_run:
                    to_mark_seen.append((job, 0, False, "duplicate"))
                continue
            fuzzy_deduper.add(job.title, job.company)
            summary.new_candidates += 1

            result = scorer.evaluate(job, active_searches, filters)
            if result.passed:
                passing_matches.append(result)
            elif not dry_run:
                to_mark_seen.append((job, result.score, False, result.matched_track))

        passing_matches.sort(key=lambda m: m.score, reverse=True)
        capped = passing_matches[: cfg.scout_max_alerts_per_run]
        summary.matched = len(passing_matches)
        summary.matches = capped

        if not dry_run:
            if capped:
                sent = await post_matches_to_discord(capped, cfg)
                summary.notified = sent
                for match in capped:
                    to_mark_seen.append((match.job, match.score, sent > 0, match.matched_track))
            database.mark_jobs_seen_batch(to_mark_seen)

        return summary
    finally:
        if owns_db:
            database.close()
