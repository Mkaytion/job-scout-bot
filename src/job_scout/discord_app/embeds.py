"""Rich Discord embed builders and Bot REST API delivery."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from job_scout.config import Settings
from job_scout.models import MatchResult

logger = logging.getLogger(__name__)

TRACK_COLORS = {
    "cybersecurity": 0x00B4D8,  # Cyan
    "mechanical": 0xF77F00,     # Engineering Amber
    "other": 0x5865F2,          # Discord Blurple
}

LOCATION_LABELS = {
    "helsinki": "Helsinki / FI",
    "hcmc": "Ho Chi Minh City / VN",
    "hanoi": "Hanoi / VN",
    "other": "Other / Remote",
}


def build_job_embed(match: MatchResult) -> dict[str, Any]:
    job = match.job
    color = TRACK_COLORS.get(match.matched_track, TRACK_COLORS["other"])
    loc_badge = LOCATION_LABELS.get(match.matched_location, job.location or "Unknown")

    lang_tag = match.language.language.upper()
    if match.language.finnish_required:
        lang_tag += " (FI req)"
    elif match.matched_location == "helsinki":
        lang_tag += " (EN-friendly)"

    score_label = f"**{match.score}/100**"
    if match.feedback_delta > 0:
        score_label += f" (+{match.feedback_delta} 👍)"
    elif match.feedback_delta < 0:
        score_label += f" ({match.feedback_delta} 👎)"

    fields: list[dict[str, Any]] = [
        {"name": "Company", "value": job.company[:120] or "Unknown", "inline": True},
        {"name": "Location", "value": (job.location or loc_badge)[:120], "inline": True},
        {"name": "Fit Score", "value": score_label, "inline": True},
        {"name": "Track", "value": match.matched_track.title(), "inline": True},
        {"name": "Level", "value": ", ".join(match.detected_levels) or "unknown", "inline": True},
        {"name": "Language", "value": lang_tag, "inline": True},
    ]

    if match.duration_label:
        fields.append({"name": "Duration", "value": match.duration_label, "inline": True})

    if job.salary:
        fields.append({"name": "Salary", "value": job.salary[:100], "inline": True})

    if match.matched_skills:
        skills_str = ", ".join(f"`{s}`" for s in match.matched_skills[:8])
        fields.append({"name": "Matched Skills", "value": skills_str, "inline": False})

    snippet = job.description.strip()
    if len(snippet) > 260:
        snippet = snippet[:257].rstrip() + "..."

    embed: dict[str, Any] = {
        "title": job.title[:250],
        "url": job.url,
        "color": color,
        "fields": fields,
        "footer": {
            "text": f"Source: {job.source} | Region: {loc_badge}",
        },
    }
    if snippet:
        embed["description"] = snippet
    return embed


def build_feedback_components(
    job_hash: str,
    job_url: str = "",
    selected: str | None = None,
) -> list[dict[str, Any]]:
    """Build an interactive Discord button row (👍 Relevant / 👎 Wrong Role / ⏱️ Timing / Open Posting)."""
    up_selected = selected == "up"
    down_selected = selected == "down"
    skip_selected = selected == "skip"

    buttons: list[dict[str, Any]] = [
        {
            "type": 2,  # BUTTON
            "style": 3 if up_selected else 2,  # Green if selected
            "label": "✓ Relevant" if up_selected else "Relevant",
            "emoji": {"name": "👍"},
            "custom_id": f"fb:up:{job_hash}",
            "disabled": up_selected,
        },
        {
            "type": 2,  # BUTTON
            "style": 4 if down_selected else 2,  # Red if selected
            "label": "✓ Wrong Role" if down_selected else "Wrong Role",
            "emoji": {"name": "👎"},
            "custom_id": f"fb:down:{job_hash}",
            "disabled": down_selected,
        },
        {
            "type": 2,  # BUTTON
            "style": 1 if skip_selected else 2,  # Blurple if selected (neutral for ML)
            "label": "✓ Bad Timing" if skip_selected else "Timing / Length",
            "emoji": {"name": "⏱️"},
            "custom_id": f"fb:skip:{job_hash}",
            "disabled": skip_selected,
        },
    ]

    if job_url:
        buttons.append(
            {
                "type": 2,  # BUTTON
                "style": 5,  # LINK
                "label": "Open Posting",
                "url": job_url,
            }
        )

    return [{"type": 1, "components": buttons}]


async def post_matches_to_discord(
    matches: list[MatchResult],
    settings: Settings,
    client: httpx.AsyncClient | None = None,
) -> int:
    """Send each matched job as its own embed + 👍/👎 feedback buttons. Returns count sent."""
    if not matches:
        return 0
    if not settings.discord_bot_token or not settings.discord_channel_id:
        logger.warning("Discord bot token or channel ID missing; skipping %d notifications.", len(matches))
        return 0

    url = f"https://discord.com/api/v10/channels/{settings.discord_channel_id}/messages"
    headers = {
        "Authorization": f"Bot {settings.discord_bot_token}",
        "Content-Type": "application/json",
    }

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=20.0)
    sent = 0
    try:
        # Send 1 embed per message so each job has its own 👍/👎 feedback button row
        for idx, match in enumerate(matches):
            job_hash = match.job.dedupe_hash()
            payload = {
                "embeds": [build_job_embed(match)],
                "components": build_feedback_components(job_hash, job_url=match.job.url),
            }
            resp = await http.post(url, headers=headers, json=payload)
            if resp.status_code >= 400:
                logger.error("Discord API error %s: %s", resp.status_code, resp.text[:300])
                continue
            sent += 1
            if idx + 1 < len(matches):
                await asyncio.sleep(0.35)
    finally:
        if owns_client:
            await http.aclose()
    return sent
