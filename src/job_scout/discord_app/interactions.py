"""Serverless Discord HTTP Interactions endpoint (Ed25519 verified, scales to zero on Modal)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

from job_scout.config import Settings, get_settings
from job_scout.db import Database
from job_scout.discord_app.embeds import build_feedback_components

VALID_LEVELS = {"intern", "thesis", "student", "junior", "fulltime", "senior"}


def verify_discord_signature(
    public_key_hex: str,
    signature_hex: str,
    timestamp: str,
    raw_body: bytes,
) -> bool:
    if not public_key_hex or not signature_hex or not timestamp:
        return False
    try:
        verify_key = VerifyKey(bytes.fromhex(public_key_hex))
        verify_key.verify(timestamp.encode("utf-8") + raw_body, bytes.fromhex(signature_hex))
        return True
    except (BadSignatureError, ValueError):
        return False


def _options_to_dict(command_data: dict[str, Any]) -> dict[str, Any]:
    return {opt["name"]: opt["value"] for opt in command_data.get("options", []) if "name" in opt and "value" in opt}


def _split_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def handle_command(
    command_data: dict[str, Any],
    db: Database,
    on_scout_now: Callable[[], None] | None = None,
) -> str:
    """Pure command router used by both serverless Modal FastAPI and local Discord fallback."""
    name = command_data.get("name", "")
    opts = _options_to_dict(command_data)

    if name == "add-search":
        search = db.add_search(
            name=str(opts["name"]),
            track=str(opts.get("track", "any")),
            keywords=_split_csv(opts.get("keywords")),
            locations=_split_csv(opts.get("locations")) or ["helsinki", "hcmc", "hanoi"],
            levels=_split_csv(opts.get("levels")) or db.get_filters().allowed_levels,
            min_score=int(opts.get("min_score", db.get_filters().min_score)),
        )
        return (
            f"Added search `{search.id}`: **{search.name}**\n"
            f"- Track: `{search.track}` | Locations: `{', '.join(search.locations)}`\n"
            f"- Levels: `{', '.join(search.levels)}` | Min score: `{search.min_score}`\n"
            f"- Keywords: `{', '.join(search.keywords)}`"
        )

    if name == "list":
        searches = db.list_searches(include_paused=True)
        filters = db.get_filters()
        seen_count = db.count_seen_jobs()
        fb_stats = db.get_feedback_stats()
        lines = [
            f"**Global Filters** ({'PAUSED' if filters.paused else 'ACTIVE'})",
            f"- Allowed levels: `{', '.join(filters.allowed_levels)}`",
            f"- Helsinki English-only: `{filters.helsinki_english_only}` | Max intern months: `{filters.max_intern_months or 'any'}` | Min score: `{filters.min_score}`",
            f"- Excluded keywords: `{', '.join(filters.excluded_keywords) or 'none'}`",
            f"- Seen jobs: `{seen_count}` | Feedback: `{fb_stats['total']}` ({fb_stats['liked']} 👍 / {fb_stats['disliked']} 👎 / {fb_stats.get('skipped', 0)} ⏱️)",
            "",
            "**Saved Searches**",
        ]
        if not searches:
            lines.append("_No saved searches yet. Use `/add-search` to create one._")
        else:
            for s in searches:
                status = "PAUSED" if s.paused else "ON"
                lines.append(
                    f"- `{s.id}` [{status}] **{s.name}** (`{s.track}`) | "
                    f"locs: `{','.join(s.locations)}` | kw: `{','.join(s.keywords[:5])}`"
                )
        return "\n".join(lines)[:1950]

    if name == "remove":
        search_id = str(opts["search_id"]).strip()
        if db.remove_search(search_id):
            return f"Removed search `{search_id}`."
        return f"Search `{search_id}` not found. Run `/list` to see active IDs."

    if name == "pause":
        search_id = opts.get("search_id")
        if search_id:
            sid = str(search_id).strip()
            existing = next((s for s in db.list_searches(include_paused=True) if s.id == sid), None)
            if not existing:
                return f"Search `{sid}` not found."
            new_state = not existing.paused
            db.set_search_paused(sid, new_state)
            return f"Search `{sid}` (**{existing.name}**) is now **{'PAUSED' if new_state else 'ACTIVE'}**."
        filters = db.get_filters()
        filters.paused = not filters.paused
        db.save_filters(filters)
        return f"Global scouting is now **{'PAUSED' if filters.paused else 'ACTIVE'}**."

    if name == "set-level":
        raw_levels = [lvl.lower() for lvl in _split_csv(opts.get("levels"))]
        valid = [lvl for lvl in raw_levels if lvl in VALID_LEVELS]
        if not valid:
            return f"No valid levels provided. Choose from: `{', '.join(sorted(VALID_LEVELS))}`"
        filters = db.get_filters()
        filters.allowed_levels = list(dict.fromkeys(valid))
        db.save_filters(filters)
        return f"Updated allowed seniority levels to: `{', '.join(filters.allowed_levels)}`"

    if name == "filters":
        filters = db.get_filters()
        if "helsinki_english_only" in opts:
            filters.helsinki_english_only = bool(opts["helsinki_english_only"])
        if "max_intern_months" in opts:
            val = int(opts["max_intern_months"])
            filters.max_intern_months = None if val <= 0 else val
        if "min_score" in opts:
            filters.min_score = max(0, min(100, int(opts["min_score"])))
        if opts.get("clear_excludes"):
            filters.excluded_keywords = []
        if "add_exclude" in opts:
            additions = [k.lower() for k in _split_csv(str(opts["add_exclude"]))]
            filters.excluded_keywords = list(dict.fromkeys(filters.excluded_keywords + additions))
        db.save_filters(filters)
        return (
            "**Updated Global Filters**\n"
            f"- Allowed levels: `{', '.join(filters.allowed_levels)}`\n"
            f"- Helsinki English-only: `{filters.helsinki_english_only}`\n"
            f"- Max intern months: `{filters.max_intern_months or 'any'}`\n"
            f"- Min score: `{filters.min_score}`\n"
            f"- Excluded keywords: `{', '.join(filters.excluded_keywords) or 'none'}`"
        )

    if name == "scout-now":
        if on_scout_now is not None:
            on_scout_now()
            return "Scout cycle triggered! Any new matches will be posted to this channel shortly."
        return "Scout trigger is not wired in this runtime. Run `job-scout run` or deploy on Modal."

    return f"Unknown command: `{name}`"


def _extract_link_url(payload: dict[str, Any]) -> str:
    message = payload.get("message") or {}
    for row in message.get("components", []):
        for btn in row.get("components", []):
            if btn.get("style") == 5 and btn.get("url"):
                return str(btn["url"])
    for embed in message.get("embeds", []):
        if embed.get("url"):
            return str(embed["url"])
    return ""


def handle_component_interaction(payload: dict[str, Any], db: Database) -> dict[str, Any]:
    """Handle 👍 Relevant / 👎 Wrong Role / ⏱️ Timing button clicks in place."""
    custom_id = str((payload.get("data") or {}).get("custom_id") or "")
    parts = custom_id.split(":", 2)
    if len(parts) == 3 and parts[0] == "fb" and parts[1] in ("up", "down", "skip"):
        direction, job_hash = parts[1], parts[2]
        label = 1 if direction == "up" else (-1 if direction == "down" else 0)
        db.record_feedback(job_hash, label=label)
        job_url = _extract_link_url(payload)
        return {
            "type": 7,  # UPDATE_MESSAGE — keeps embed intact and updates button state in place
            "data": {
                "components": build_feedback_components(job_hash, job_url=job_url, selected=direction),
            },
        }
    return {"type": 4, "data": {"content": "Unknown button interaction.", "flags": 64}}


def create_interactions_app(
    settings: Settings | None = None,
    db_factory: Callable[[], Database] | None = None,
    on_scout_now: Callable[[str | None], Any | Awaitable[Any]] | None = None,
) -> FastAPI:
    """Create the FastAPI app mounted as a Modal ASGI web endpoint."""
    cfg = settings or get_settings()
    app = FastAPI(title="Job Scout Discord Interactions")
    schema_ready = {"done": False}

    def open_db() -> Database:
        if db_factory is not None:
            return db_factory()
        run_init = not schema_ready["done"]
        db = Database.from_settings(cfg, run_init=run_init)
        schema_ready["done"] = True
        return db

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/interactions")
    async def interactions(request: Request, background_tasks: BackgroundTasks) -> JSONResponse:
        raw_body = await request.body()
        sig = request.headers.get("X-Signature-Ed25519", "")
        ts = request.headers.get("X-Signature-Timestamp", "")
        if not verify_discord_signature(cfg.discord_public_key, sig, ts, raw_body):
            raise HTTPException(status_code=401, detail="Invalid Discord request signature")

        payload = await request.json()
        interaction_type = payload.get("type")

        # Type 1: Discord endpoint verification PING
        if interaction_type == 1:
            return JSONResponse({"type": 1})

        # Type 2: Slash Command
        if interaction_type == 2:
            cmd_data = payload.get("data", {})
            # Fast-path /scout-now without opening DB so Discord always gets a reply in <300ms
            if cmd_data.get("name") == "scout-now":
                if on_scout_now is not None:
                    interaction_token = str(payload.get("token") or "") or None
                    background_tasks.add_task(on_scout_now, interaction_token)
                    msg = "⏳ Scout cycle running... I'll update this message once it finishes."
                else:
                    msg = "Scout trigger is not wired in this runtime. Run `job-scout run` or deploy on Modal."
                return JSONResponse({"type": 4, "data": {"content": msg, "flags": 64}})

            db = open_db()
            try:
                content = handle_command(cmd_data, db, on_scout_now=None)
            finally:
                db.close()
            # Type 4: CHANNEL_MESSAGE_WITH_SOURCE (flags=64 makes control replies ephemeral to you)
            return JSONResponse({"type": 4, "data": {"content": content, "flags": 64}})

        # Type 3: Message Component (👍 / 👎 Feedback Buttons)
        if interaction_type == 3:
            db = open_db()
            try:
                response_body = handle_component_interaction(payload, db)
            finally:
                db.close()
            return JSONResponse(response_body)

        return JSONResponse({"type": 4, "data": {"content": "Unsupported interaction type.", "flags": 64}})

    return app
