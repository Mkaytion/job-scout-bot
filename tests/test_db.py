"""Tests for SQLite storage layer: searches, filters, and job deduplication."""

from pathlib import Path

from job_scout.db import Database, SQLiteBackend
from job_scout.models import JobPosting


def test_db_searches_and_filters_crud(tmp_path: Path) -> None:
    db = Database(SQLiteBackend(tmp_path / "test.db"))
    try:
        seeded = db.seed_default_searches_if_empty()
        assert len(seeded) == 2

        custom = db.add_search(
            name="AppSec Thesis",
            track="cybersecurity",
            keywords=["appsec", "thesis"],
            locations=["helsinki"],
            levels=["thesis"],
            min_score=40,
        )
        assert len(db.list_searches()) == 3

        assert db.set_search_paused(custom.id, True) is True
        assert len(db.list_searches(include_paused=False)) == 2

        assert db.remove_search(custom.id) is True
        assert len(db.list_searches()) == 2

        filters = db.get_filters()
        assert filters.helsinki_english_only is True
        filters.allowed_levels = ["intern", "junior"]
        db.save_filters(filters)
        assert db.get_filters().allowed_levels == ["intern", "junior"]
    finally:
        db.close()


def test_db_deduplication(tmp_path: Path) -> None:
    db = Database(SQLiteBackend(tmp_path / "dedupe.db"))
    try:
        job = JobPosting(
            source="greenhouse:withsecure",
            title="Security Intern",
            company="WithSecure",
            location="Helsinki",
            url="https://boards.greenhouse.io/withsecure/jobs/123?gh_src=abc",
        )
        h = job.dedupe_hash()
        assert db.is_job_seen(h) is False
        db.mark_job_seen(job, score=82, notified=True, track="cybersecurity")
        assert db.is_job_seen(h) is True
        assert db.count_seen_jobs() == 1

        # Record 👍 then flip to 👎
        res_up = db.record_feedback(h, label=1)
        assert res_up["title"] == "Security Intern"
        assert res_up["stats"] == {"total": 1, "liked": 1, "disliked": 0, "skipped": 0}

        res_down = db.record_feedback(h, label=-1)
        assert res_down["stats"] == {"total": 1, "liked": 0, "disliked": 1, "skipped": 0}

        res_skip = db.record_feedback(h, label=0)
        assert res_skip["stats"] == {"total": 1, "liked": 0, "disliked": 0, "skipped": 1}

        rows = db.list_feedback()
        assert len(rows) == 1
        assert rows[0]["track"] == "cybersecurity"
        assert rows[0]["label"] == 0
    finally:
        db.close()
