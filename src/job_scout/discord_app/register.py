"""Discord slash command definitions and registration helper."""

from __future__ import annotations

from typing import Any

import httpx

from job_scout.config import Settings

SLASH_COMMANDS: list[dict[str, Any]] = [
    {
        "name": "add-search",
        "description": "Add a saved job search (Cybersecurity / Mechanical / Any)",
        "options": [
            {
                "name": "name",
                "description": "Short label for this search (e.g. 'SOC Intern Helsinki')",
                "type": 3,  # STRING
                "required": True,
            },
            {
                "name": "track",
                "description": "Target field",
                "type": 3,
                "required": True,
                "choices": [
                    {"name": "Cybersecurity", "value": "cybersecurity"},
                    {"name": "Mechanical Engineering", "value": "mechanical"},
                    {"name": "Any", "value": "any"},
                ],
            },
            {
                "name": "keywords",
                "description": "Comma-separated keywords (e.g. 'pentest,soc,tietoturva')",
                "type": 3,
                "required": True,
            },
            {
                "name": "locations",
                "description": "Comma-separated regions (default: helsinki,hcmc,hanoi)",
                "type": 3,
                "required": False,
            },
            {
                "name": "levels",
                "description": "Comma-separated levels (default: intern,thesis,student)",
                "type": 3,
                "required": False,
            },
            {
                "name": "min_score",
                "description": "Minimum fit score 0-100 (default: 35)",
                "type": 4,  # INTEGER
                "required": False,
            },
        ],
    },
    {
        "name": "list",
        "description": "List all saved searches and current global filters",
    },
    {
        "name": "remove",
        "description": "Remove a saved search by its ID",
        "options": [
            {
                "name": "search_id",
                "description": "ID shown by /list",
                "type": 3,
                "required": True,
            },
        ],
    },
    {
        "name": "pause",
        "description": "Pause or resume a specific search (or all scouting if no ID given)",
        "options": [
            {
                "name": "search_id",
                "description": "Optional search ID; omit to toggle global pause",
                "type": 3,
                "required": False,
            },
        ],
    },
    {
        "name": "set-level",
        "description": "Adjust allowed seniority levels (e.g. intern,thesis,student or intern,junior,fulltime)",
        "options": [
            {
                "name": "levels",
                "description": "Comma-separated levels from: intern, thesis, student, junior, fulltime, senior",
                "type": 3,
                "required": True,
            },
        ],
    },
    {
        "name": "filters",
        "description": "View or update global job filters",
        "options": [
            {
                "name": "helsinki_english_only",
                "description": "Filter out Finnish-required postings in Helsinki",
                "type": 5,  # BOOLEAN
                "required": False,
            },
            {
                "name": "max_intern_months",
                "description": "Max internship duration in months (e.g. 4 for summer break; 0 = no limit)",
                "type": 4,  # INTEGER
                "required": False,
            },
            {
                "name": "min_score",
                "description": "Global minimum fit score (0-100)",
                "type": 4,
                "required": False,
            },
            {
                "name": "add_exclude",
                "description": "Comma-separated keywords to exclude",
                "type": 3,
                "required": False,
            },
            {
                "name": "clear_excludes",
                "description": "Clear all custom excluded keywords",
                "type": 5,
                "required": False,
            },
        ],
    },
    {
        "name": "scout-now",
        "description": "Trigger an immediate job scout cycle right now",
    },
]


def register_slash_commands(settings: Settings) -> list[dict[str, Any]]:
    if not settings.discord_bot_token or not settings.discord_application_id:
        raise ValueError("DISCORD_BOT_TOKEN and DISCORD_APPLICATION_ID must be set.")

    base = f"https://discord.com/api/v10/applications/{settings.discord_application_id}"
    if settings.discord_guild_id:
        url = f"{base}/guilds/{settings.discord_guild_id}/commands"
    else:
        url = f"{base}/commands"

    headers = {
        "Authorization": f"Bot {settings.discord_bot_token}",
        "Content-Type": "application/json",
    }
    resp = httpx.put(url, headers=headers, json=SLASH_COMMANDS, timeout=20.0)
    resp.raise_for_status()
    return resp.json()
