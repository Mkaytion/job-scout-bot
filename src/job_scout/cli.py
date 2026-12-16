"""Command-line entrypoint for running scouts locally, registering Discord commands, and checking status."""

from __future__ import annotations

import asyncio
import imaplib
import logging

import httpx
import typer

from job_scout.config import get_settings
from job_scout.db import Database
from job_scout.discord_app.local_bot import run_local_scheduler
from job_scout.discord_app.register import register_slash_commands
from job_scout.pipeline import run_scout_cycle

app = typer.Typer(help="Zero-LLM multilingual job scout & serverless Discord bot.")


@app.command("run")
def cmd_run(
    dry_run: bool = typer.Option(False, help="Fetch & score without writing seen jobs or sending Discord alerts."),
    no_email: bool = typer.Option(False, help="Skip Gmail IMAP email-alert ingestion."),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Run one complete scout cycle right now."""
    logging.basicConfig(level=logging.INFO if verbose else logging.WARNING)
    settings = get_settings()
    summary = asyncio.run(run_scout_cycle(settings, dry_run=dry_run, include_email=not no_email))

    if summary.skipped_paused:
        typer.echo("Scouting is currently paused (or no active searches).")
        return

    typer.echo(
        f"Fetched: {summary.total_fetched} | New: {summary.new_candidates} | "
        f"Matched: {summary.matched} | Notified: {summary.notified}"
    )
    if summary.errors:
        typer.echo(f"Errors ({len(summary.errors)}):")
        for err in summary.errors:
            typer.echo(f"  - {err}")
    for m in summary.matches:
        typer.echo(
            f"  [{m.score:3d}] ({m.matched_track}/{m.matched_location}) "
            f"{m.job.title} @ {m.job.company} [{m.job.source}] -> {m.job.url}"
        )


@app.command("register-commands")
def cmd_register() -> None:
    """Register Discord slash commands (/add-search, /filters, /set-level, /list, /remove, /pause, /scout-now)."""
    settings = get_settings()
    registered = register_slash_commands(settings)
    scope = f"guild {settings.discord_guild_id}" if settings.discord_guild_id else "global"
    typer.echo(f"Registered {len(registered)} slash commands ({scope}):")
    for cmd in registered:
        typer.echo(f"  /{cmd['name']} - {cmd['description']}")


@app.command("status")
def cmd_status() -> None:
    """Show current DB backend, saved searches, and global filters."""
    settings = get_settings()
    db = Database.from_settings(settings)
    try:
        searches = db.seed_default_searches_if_empty()
        filters = db.get_filters()
        typer.echo(f"Database: {'Turso HTTP' if settings.uses_turso else settings.local_db_path}")
        typer.echo(f"IMAP configured: {settings.imap_configured}")
        typer.echo(f"Global paused: {filters.paused} | Levels: {filters.allowed_levels}")
        typer.echo(f"Helsinki English-only: {filters.helsinki_english_only} | Min score: {filters.min_score}")
        fb = db.get_feedback_stats()
        typer.echo(
            f"Seen jobs: {db.count_seen_jobs()} | Saved searches: {len(searches)} | "
            f"Feedback: {fb['total']} ({fb['liked']} liked, {fb['disliked']} disliked)"
        )
        for s in searches:
            typer.echo(f"  - {s.id} [{s.track}] {s.name} (paused={s.paused})")
    finally:
        db.close()


@app.command("doctor")
def cmd_doctor() -> None:
    """Verify Discord, Turso/SQLite, and Gmail IMAP connectivity without printing secrets."""
    settings = get_settings()

    def mark(ok: bool) -> str:
        return "OK" if ok else "MISSING/FAIL"

    typer.echo("=== Configuration Check ===")
    typer.echo(f"  DISCORD_BOT_TOKEN:      {mark(bool(settings.discord_bot_token))}")
    typer.echo(f"  DISCORD_APPLICATION_ID: {mark(bool(settings.discord_application_id))}")
    typer.echo(f"  DISCORD_PUBLIC_KEY:     {mark(bool(settings.discord_public_key))}")
    typer.echo(f"  DISCORD_CHANNEL_ID:     {mark(bool(settings.discord_channel_id))}")
    typer.echo(f"  TURSO (shared DB):      {'CONFIGURED' if settings.uses_turso else 'Not set (using local SQLite)'}")
    typer.echo(f"  GMAIL IMAP:             {'CONFIGURED' if settings.imap_configured else 'Not set (skipping email alerts)'}")

    typer.echo("\n=== Live Connectivity ===")
    # 1. Database check
    try:
        db = Database.from_settings(settings)
        db.seed_default_searches_if_empty()
        seen = db.count_seen_jobs()
        db.close()
        backend_label = "Turso HTTP" if settings.uses_turso else settings.local_db_path
        typer.echo(f"  [OK] Database ({backend_label}) reachable ({seen} seen jobs)")
    except Exception as exc:
        typer.echo(f"  [FAIL] Database error: {exc}")

    # 2. Discord Bot API check
    if settings.discord_bot_token:
        try:
            headers = {"Authorization": f"Bot {settings.discord_bot_token}"}
            me = httpx.get("https://discord.com/api/v10/users/@me", headers=headers, timeout=10.0)
            me.raise_for_status()
            bot_user = me.json().get("username", "unknown")
            typer.echo(f"  [OK] Discord Bot authenticated as '{bot_user}'")
            if settings.discord_channel_id:
                ch = httpx.get(
                    f"https://discord.com/api/v10/channels/{settings.discord_channel_id}",
                    headers=headers,
                    timeout=10.0,
                )
                ch.raise_for_status()
                ch_name = ch.json().get("name", settings.discord_channel_id)
                typer.echo(f"  [OK] Discord channel '#{ch_name}' accessible")
        except Exception as exc:
            typer.echo(f"  [FAIL] Discord check failed: {exc}")
    else:
        typer.echo("  [SKIP] Discord check (set DISCORD_BOT_TOKEN in .env)")

    # 3. Gmail IMAP check (read-only select, does not modify messages)
    if settings.imap_configured:
        mail = None
        try:
            mail = imaplib.IMAP4_SSL(settings.imap_host, settings.imap_port)
            mail.login(settings.imap_user, settings.imap_password)
            status, count_data = mail.select(settings.imap_folder, readonly=True)
            if status == "OK":
                msg_count = count_data[0].decode("utf-8", errors="replace") if count_data else "?"
                typer.echo(f"  [OK] Gmail IMAP logged in ({settings.imap_folder}: {msg_count} messages)")
            else:
                typer.echo(f"  [FAIL] Gmail IMAP could not select folder '{settings.imap_folder}'")
        except Exception as exc:
            typer.echo(f"  [FAIL] Gmail IMAP check failed: {exc}")
        finally:
            if mail is not None:
                try:
                    mail.logout()
                except Exception:
                    pass
    else:
        typer.echo("  [SKIP] Gmail IMAP check (set IMAP_USER & IMAP_PASSWORD in .env)")


@app.command("local")
def cmd_local(
    dry_run: bool = typer.Option(False, help="Run loop in dry-run mode without posting to Discord."),
) -> None:
    """Run the local fallback polling scheduler on this machine."""
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_local_scheduler(get_settings(), dry_run=dry_run))


if __name__ == "__main__":
    app()
