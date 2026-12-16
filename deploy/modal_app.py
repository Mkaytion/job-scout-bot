"""Modal serverless deployment:
1. CPU-only cron scout (`scheduled_scout`) running on an interval.
2. Scale-to-zero FastAPI ASGI endpoint (`discord_endpoint`) handling Discord slash commands.

Deploy with:
    modal secret create job-scout-secrets DISCORD_BOT_TOKEN=... DISCORD_PUBLIC_KEY=... ...
    modal deploy deploy/modal_app.py
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import modal

APP_NAME = "job-scout-bot"
REPO_ROOT = Path(__file__).resolve().parents[1]

image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install(
        "beautifulsoup4>=4.12.3",
        "fastapi>=0.115.0",
        "httpx>=0.27.2",
        "pydantic>=2.9.0",
        "pydantic-settings>=2.5.0",
        "PyNaCl>=1.5.0",
        "PyYAML>=6.0.2",
        "typer>=0.12.5",
    )
    .add_local_dir(str(REPO_ROOT / "src" / "job_scout"), remote_path="/root/job_scout")
    .add_local_dir(str(REPO_ROOT / "config"), remote_path="/root/config")
)

app = modal.App(APP_NAME, image=image)
secrets = [modal.Secret.from_name("job-scout-secrets")]


@app.function(
    secrets=secrets,
    schedule=modal.Period(hours=2),
    timeout=180,
)
def scheduled_scout(interaction_token: str | None = None) -> dict[str, int]:
    """Periodic job scout (public boards + Gmail IMAP alerts -> Discord embeds)."""
    import os

    import httpx

    os.environ.setdefault("CONFIG_DIR", "/root/config")

    from job_scout.config import Settings
    from job_scout.pipeline import run_scout_cycle

    settings = Settings()
    summary = asyncio.run(run_scout_cycle(settings))

    # If manually triggered via /scout-now, update the caller's ephemeral message with a completion summary
    if interaction_token and settings.discord_application_id:
        if summary.skipped_paused:
            status_msg = "⏸️ Scout skipped — scouting is currently paused (run `/pause` to resume)."
        else:
            status_msg = (
                f"✅ **Scout complete** — fetched `{summary.total_fetched}` | "
                f"new checked: `{summary.new_candidates}` | "
                f"matched: `{summary.matched}` | posted: `{summary.notified}`"
            )
            if summary.errors:
                status_msg += f" | warnings: `{len(summary.errors)}`"
        followup_url = (
            f"https://discord.com/api/v10/webhooks/"
            f"{settings.discord_application_id}/{interaction_token}/messages/@original"
        )
        try:
            httpx.patch(followup_url, json={"content": status_msg}, timeout=10.0)
        except Exception:
            pass

    return {
        "fetched": summary.total_fetched,
        "new_candidates": summary.new_candidates,
        "matched": summary.matched,
        "notified": summary.notified,
        "errors": len(summary.errors),
    }


@app.cls(
    secrets=secrets,
    cpu=0.25,
    memory=256,
    scaledown_window=300,
    timeout=30,
    enable_memory_snapshot=True,
)
class DiscordBotEndpoint:
    """Serverless Discord Interactions HTTP endpoint with Modal memory snapshotting for fast cold starts."""

    @modal.enter(snap=True)
    def preload(self) -> None:
        """Pre-import heavy modules into the memory snapshot before any request arrives."""
        import os

        os.environ.setdefault("CONFIG_DIR", "/root/config")

        import fastapi  # noqa: F401
        import httpx  # noqa: F401
        import nacl.signing  # noqa: F401
        import pydantic  # noqa: F401

        from job_scout.config import Settings
        from job_scout.discord_app.interactions import create_interactions_app

        self._settings_cls = Settings
        self._create_app = create_interactions_app

    @modal.asgi_app(label="job-scout-bot-discord-endpoint")
    def discord_endpoint(self):
        settings = self._settings_cls()

        async def trigger_scout_async(interaction_token: str | None = None) -> None:
            await scheduled_scout.spawn.aio(interaction_token=interaction_token)

        return self._create_app(settings=settings, on_scout_now=trigger_scout_async)
