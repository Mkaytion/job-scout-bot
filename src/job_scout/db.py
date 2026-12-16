"""Unified storage layer supporting both Turso (libSQL HTTP API) and local SQLite."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import httpx

from job_scout.config import Settings, get_settings
from job_scout.models import GlobalFilters, JobPosting, SearchConfig

SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS searches (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        track TEXT NOT NULL DEFAULT 'any',
        keywords_json TEXT NOT NULL DEFAULT '[]',
        locations_json TEXT NOT NULL DEFAULT '["helsinki","hcmc","hanoi"]',
        levels_json TEXT NOT NULL DEFAULT '["intern","thesis","student"]',
        min_score INTEGER NOT NULL DEFAULT 35,
        paused INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS kv_filters (
        key TEXT PRIMARY KEY,
        value_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS seen_jobs (
        job_hash TEXT PRIMARY KEY,
        source TEXT NOT NULL,
        url TEXT NOT NULL,
        title TEXT NOT NULL,
        company TEXT NOT NULL,
        location TEXT NOT NULL,
        track TEXT NOT NULL DEFAULT '',
        description_snippet TEXT NOT NULL DEFAULT '',
        score INTEGER NOT NULL DEFAULT 0,
        notified INTEGER NOT NULL DEFAULT 0,
        first_seen_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS job_feedback (
        job_hash TEXT PRIMARY KEY,
        label INTEGER NOT NULL,
        title TEXT NOT NULL DEFAULT '',
        company TEXT NOT NULL DEFAULT '',
        location TEXT NOT NULL DEFAULT '',
        track TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL DEFAULT '',
        description_snippet TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL
    )
    """,
]


class SQLBackend(Protocol):
    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]: ...
    def execute_batch(self, statements: list[tuple[str, tuple[Any, ...]]]) -> None: ...
    def close(self) -> None: ...


class SQLiteBackend:
    """Local SQLite backend using Python stdlib."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        cur = self._conn.execute(sql, params)
        self._conn.commit()
        if cur.description is None:
            return []
        return [dict(row) for row in cur.fetchall()]

    def execute_batch(self, statements: list[tuple[str, tuple[Any, ...]]]) -> None:
        if not statements:
            return
        for sql, params in statements:
            self._conn.execute(sql, params)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()


class TursoHTTPBackend:
    """Zero-native-dependency Turso backend using libSQL HTTP /v2/pipeline API."""

    def __init__(self, database_url: str, auth_token: str, timeout: float = 15.0) -> None:
        normalized = database_url.strip()
        if normalized.startswith("libsql://"):
            normalized = "https://" + normalized[len("libsql://") :]
        self.endpoint = normalized.rstrip("/") + "/v2/pipeline"
        self.auth_token = auth_token.strip()
        self._client = httpx.Client(
            timeout=timeout,
            headers={
                "Authorization": f"Bearer {self.auth_token}",
                "Content-Type": "application/json",
            },
        )

    @staticmethod
    def _encode_arg(value: Any) -> dict[str, Any]:
        if value is None:
            return {"type": "null"}
        if isinstance(value, bool):
            return {"type": "integer", "value": "1" if value else "0"}
        if isinstance(value, int):
            return {"type": "integer", "value": str(value)}
        if isinstance(value, float):
            return {"type": "float", "value": value}
        return {"type": "text", "value": str(value)}

    @staticmethod
    def _decode_cell(cell: dict[str, Any]) -> Any:
        kind = cell.get("type")
        if kind == "null":
            return None
        if kind == "integer":
            return int(cell["value"])
        if kind == "float":
            return float(cell["value"])
        return cell.get("value")

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        payload = {
            "requests": [
                {
                    "type": "execute",
                    "stmt": {
                        "sql": sql,
                        "args": [self._encode_arg(p) for p in params],
                    },
                },
                {"type": "close"},
            ]
        }
        resp = self._client.post(self.endpoint, json=payload)
        resp.raise_for_status()
        body = resp.json()
        first = body["results"][0]
        if first.get("type") == "error":
            raise RuntimeError(f"Turso query error: {first.get('error')}")
        result = first["response"]["result"]
        cols = [c["name"] for c in result.get("cols", [])]
        rows = []
        for raw_row in result.get("rows", []):
            rows.append({col: self._decode_cell(cell) for col, cell in zip(cols, raw_row, strict=False)})
        return rows

    def execute_batch(self, statements: list[tuple[str, tuple[Any, ...]]]) -> None:
        """Send up to 200 statements per Turso HTTP /v2/pipeline call to avoid per-row round-trips."""
        if not statements:
            return
        chunk_size = 200
        for idx in range(0, len(statements), chunk_size):
            chunk = statements[idx : idx + chunk_size]
            requests = [
                {
                    "type": "execute",
                    "stmt": {
                        "sql": sql,
                        "args": [self._encode_arg(p) for p in params],
                    },
                }
                for sql, params in chunk
            ]
            requests.append({"type": "close"})
            resp = self._client.post(self.endpoint, json={"requests": requests})
            resp.raise_for_status()

    def close(self) -> None:
        self._client.close()


class Database:
    """High-level persistence API shared by Modal serverless functions and local fallback."""

    def __init__(self, backend: SQLBackend, run_init: bool = True) -> None:
        self.backend = backend
        if run_init:
            self.init_schema()

    @classmethod
    def from_settings(cls, settings: Settings | None = None, run_init: bool = True) -> Database:
        cfg = settings or get_settings()
        if cfg.uses_turso:
            return cls(TursoHTTPBackend(cfg.turso_database_url, cfg.turso_auth_token), run_init=run_init)
        return cls(SQLiteBackend(cfg.local_db_path), run_init=run_init)

    def init_schema(self) -> None:
        self.backend.execute_batch([(stmt, ()) for stmt in SCHEMA_STATEMENTS])
        # Lightweight forward-compatible migration for existing seen_jobs tables
        for alter_sql in (
            "ALTER TABLE seen_jobs ADD COLUMN track TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE seen_jobs ADD COLUMN description_snippet TEXT NOT NULL DEFAULT ''",
        ):
            try:
                self.backend.execute(alter_sql)
            except Exception:
                pass

    def close(self) -> None:
        self.backend.close()

    # --- Global Filters ---

    def get_filters(self) -> GlobalFilters:
        rows = self.backend.execute(
            "SELECT value_json FROM kv_filters WHERE key = ?",
            ("global_filters",),
        )
        if not rows:
            defaults = GlobalFilters()
            self.save_filters(defaults)
            return defaults
        data = json.loads(rows[0]["value_json"])
        return GlobalFilters.model_validate(data)

    def save_filters(self, filters: GlobalFilters) -> GlobalFilters:
        self.backend.execute(
            """
            INSERT INTO kv_filters (key, value_json)
            VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
            """,
            ("global_filters", filters.model_dump_json()),
        )
        return filters

    # --- Saved Searches ---

    def list_searches(self, include_paused: bool = True) -> list[SearchConfig]:
        sql = "SELECT * FROM searches ORDER BY created_at ASC"
        if not include_paused:
            sql = "SELECT * FROM searches WHERE paused = 0 ORDER BY created_at ASC"
        rows = self.backend.execute(sql)
        return [
            SearchConfig(
                id=r["id"],
                name=r["name"],
                track=r["track"],
                keywords=json.loads(r["keywords_json"]),
                locations=json.loads(r["locations_json"]),
                levels=json.loads(r["levels_json"]),
                min_score=int(r["min_score"]),
                paused=bool(r["paused"]),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def add_search(
        self,
        name: str,
        track: str = "any",
        keywords: list[str] | None = None,
        locations: list[str] | None = None,
        levels: list[str] | None = None,
        min_score: int = 35,
    ) -> SearchConfig:
        search = SearchConfig(
            id=uuid.uuid4().hex[:8],
            name=name.strip(),
            track=track if track in ("cybersecurity", "mechanical", "any") else "any",
            keywords=[k.strip() for k in (keywords or []) if k.strip()],
            locations=[loc.strip().lower() for loc in (locations or ["helsinki", "hcmc", "hanoi"]) if loc.strip()],
            levels=[lvl.strip().lower() for lvl in (levels or ["intern", "thesis", "student"]) if lvl.strip()],
            min_score=min_score,
            paused=False,
            created_at=datetime.now(UTC).isoformat(),
        )
        self.backend.execute(
            """
            INSERT INTO searches (id, name, track, keywords_json, locations_json, levels_json, min_score, paused, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                search.id,
                search.name,
                search.track,
                json.dumps(search.keywords),
                json.dumps(search.locations),
                json.dumps(search.levels),
                search.min_score,
                int(search.paused),
                search.created_at,
            ),
        )
        return search

    def remove_search(self, search_id: str) -> bool:
        existing = self.backend.execute("SELECT id FROM searches WHERE id = ?", (search_id,))
        if not existing:
            return False
        self.backend.execute("DELETE FROM searches WHERE id = ?", (search_id,))
        return True

    def set_search_paused(self, search_id: str, paused: bool) -> bool:
        existing = self.backend.execute("SELECT id FROM searches WHERE id = ?", (search_id,))
        if not existing:
            return False
        self.backend.execute(
            "UPDATE searches SET paused = ? WHERE id = ?",
            (int(paused), search_id),
        )
        return True

    def seed_default_searches_if_empty(self) -> list[SearchConfig]:
        existing = self.list_searches(include_paused=True)
        if existing:
            return existing
        return [
            self.add_search(
                name="Cybersecurity Intern (Helsinki & VN)",
                track="cybersecurity",
                keywords=["cybersecurity", "security", "soc", "pentest", "tietoturva", "an ninh mạng"],
                locations=["helsinki", "hcmc", "hanoi"],
                levels=["intern", "thesis", "student"],
                min_score=35,
            ),
            self.add_search(
                name="Mechanical Eng Intern (Helsinki & VN)",
                track="mechanical",
                keywords=["mechanical", "cad", "solidworks", "mechatronics", "mekaniikka", "kỹ sư cơ khí"],
                locations=["helsinki", "hcmc", "hanoi"],
                levels=["intern", "thesis", "student"],
                min_score=35,
            ),
        ]

    # --- Seen Jobs Deduplication ---

    def is_job_seen(self, job_hash: str) -> bool:
        rows = self.backend.execute(
            "SELECT job_hash FROM seen_jobs WHERE job_hash = ?",
            (job_hash,),
        )
        return bool(rows)

    def get_all_seen_hashes(self) -> set[str]:
        """Fetch all seen job hashes in a single query for fast in-memory deduplication."""
        rows = self.backend.execute("SELECT job_hash FROM seen_jobs")
        return {str(r["job_hash"]) for r in rows}

    def get_recent_seen_signatures(self, limit: int = 500) -> list[tuple[str, str]]:
        """Fetch recent (title, company) pairs for fuzzy cross-source deduplication."""
        rows = self.backend.execute(
            "SELECT title, company FROM seen_jobs ORDER BY first_seen_at DESC LIMIT ?",
            (limit,),
        )
        return [(str(r["title"]), str(r["company"])) for r in rows]

    def mark_jobs_seen_batch(self, records: list[tuple[JobPosting, int, bool, str]]) -> None:
        """Batch-insert seen jobs into SQLite/Turso in minimal round-trips."""
        if not records:
            return
        now = datetime.now(UTC).isoformat()
        sql = """
            INSERT INTO seen_jobs (
                job_hash, source, url, title, company, location,
                track, description_snippet, score, notified, first_seen_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(job_hash) DO NOTHING
        """
        statements = [
            (
                sql,
                (
                    job.dedupe_hash(),
                    job.source,
                    job.url,
                    job.title,
                    job.company,
                    job.location,
                    track,
                    job.description[:500],
                    score,
                    int(notified),
                    now,
                ),
            )
            for job, score, notified, track in records
        ]
        self.backend.execute_batch(statements)

    def mark_job_seen(
        self,
        job: JobPosting,
        score: int,
        notified: bool,
        track: str = "",
    ) -> str:
        job_hash = job.dedupe_hash()
        snippet = job.description[:500]
        self.backend.execute(
            """
            INSERT INTO seen_jobs (
                job_hash, source, url, title, company, location,
                track, description_snippet, score, notified, first_seen_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(job_hash) DO NOTHING
            """,
            (
                job_hash,
                job.source,
                job.url,
                job.title,
                job.company,
                job.location,
                track,
                snippet,
                score,
                int(notified),
                datetime.now(UTC).isoformat(),
            ),
        )
        return job_hash

    def count_seen_jobs(self) -> int:
        rows = self.backend.execute("SELECT COUNT(*) AS cnt FROM seen_jobs")
        return int(rows[0]["cnt"]) if rows else 0

    # --- User Preference Feedback (for future lightweight ML scoring) ---

    def record_feedback(self, job_hash: str, label: int) -> dict[str, Any]:
        """Store 👍 (+1), 👎 (-1), or ⏱️ timing/logistics skip (0) for a job hash."""
        normalized_label = 1 if label > 0 else (-1 if label < 0 else 0)
        rows = self.backend.execute(
            "SELECT title, company, location, track, source, description_snippet FROM seen_jobs WHERE job_hash = ?",
            (job_hash,),
        )
        meta = rows[0] if rows else {}
        now = datetime.now(UTC).isoformat()
        self.backend.execute(
            """
            INSERT INTO job_feedback (
                job_hash, label, title, company, location, track, source, description_snippet, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(job_hash) DO UPDATE SET
                label = excluded.label,
                updated_at = excluded.updated_at
            """,
            (
                job_hash,
                normalized_label,
                str(meta.get("title") or ""),
                str(meta.get("company") or ""),
                str(meta.get("location") or ""),
                str(meta.get("track") or ""),
                str(meta.get("source") or ""),
                str(meta.get("description_snippet") or ""),
                now,
            ),
        )
        stats = self.get_feedback_stats()
        return {
            "job_hash": job_hash,
            "label": normalized_label,
            "title": str(meta.get("title") or ""),
            "stats": stats,
        }

    def get_feedback_stats(self) -> dict[str, int]:
        rows = self.backend.execute(
            """
            SELECT
                COUNT(*) AS total,
                COALESCE(SUM(CASE WHEN label > 0 THEN 1 ELSE 0 END), 0) AS liked,
                COALESCE(SUM(CASE WHEN label < 0 THEN 1 ELSE 0 END), 0) AS disliked,
                COALESCE(SUM(CASE WHEN label = 0 THEN 1 ELSE 0 END), 0) AS skipped
            FROM job_feedback
            """
        )
        if not rows:
            return {"total": 0, "liked": 0, "disliked": 0, "skipped": 0}
        return {
            "total": int(rows[0]["total"] or 0),
            "liked": int(rows[0]["liked"] or 0),
            "disliked": int(rows[0]["disliked"] or 0),
            "skipped": int(rows[0]["skipped"] or 0),
        }

    def list_feedback(self) -> list[dict[str, Any]]:
        return self.backend.execute(
            "SELECT * FROM job_feedback ORDER BY updated_at DESC"
        )
