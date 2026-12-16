"""Local Windows/desktop fallback runner (scheduled scout loop without Modal)."""

from __future__ import annotations

import asyncio
import logging

from job_scout.config import Settings, get_settings
from job_scout.pipeline import run_scout_cycle

logger = logging.getLogger(__name__)


async def run_local_scheduler(settings: Settings | None = None, dry_run: bool = False) -> None:
    cfg = settings or get_settings()
    interval_sec = max(60, cfg.scout_interval_minutes * 60)
    logger.info("Starting local fallback scheduler (every %d minutes)...", cfg.scout_interval_minutes)

    while True:
        try:
            summary = await run_scout_cycle(cfg, dry_run=dry_run)
            logger.info(
                "Scout run done: fetched=%d new=%d matched=%d notified=%d errors=%d",
                summary.total_fetched,
                summary.new_candidates,
                summary.matched,
                summary.notified,
                len(summary.errors),
            )
        except Exception as exc:
            logger.exception("Local scout cycle failed: %s", exc)
        await asyncio.sleep(interval_sec)
