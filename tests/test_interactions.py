"""Tests for serverless Discord HTTP Interactions (Ed25519 signature + slash commands)."""

from pathlib import Path

from fastapi.testclient import TestClient
from nacl.signing import SigningKey

from job_scout.config import Settings
from job_scout.db import Database, SQLiteBackend
from job_scout.discord_app.interactions import create_interactions_app


def _signed_headers(signing_key: SigningKey, timestamp: str, body: bytes) -> dict[str, str]:
    sig = signing_key.sign(timestamp.encode("utf-8") + body).signature.hex()
    return {
        "X-Signature-Ed25519": sig,
        "X-Signature-Timestamp": timestamp,
        "Content-Type": "application/json",
    }


def test_interactions_ping_and_signature_validation(tmp_path: Path) -> None:
    sk = SigningKey.generate()
    pub_hex = sk.verify_key.encode().hex()

    settings = Settings(discord_public_key=pub_hex, local_db_path=str(tmp_path / "bot.db"))
    app = create_interactions_app(settings=settings)
    client = TestClient(app)

    # Invalid signature rejected with 401
    bad_resp = client.post("/interactions", content=b'{"type": 1}', headers={"X-Signature-Ed25519": "00", "X-Signature-Timestamp": "123"})
    assert bad_resp.status_code == 401

    # Valid PING returns type 1
    raw = b'{"type": 1}'
    good_resp = client.post("/interactions", content=raw, headers=_signed_headers(sk, "1700000000", raw))
    assert good_resp.status_code == 200
    assert good_resp.json() == {"type": 1}


def test_slash_commands_flow(tmp_path: Path) -> None:
    sk = SigningKey.generate()
    pub_hex = sk.verify_key.encode().hex()
    db_file = tmp_path / "cmd.db"
    triggered = {"count": 0}

    settings = Settings(discord_public_key=pub_hex, local_db_path=str(db_file))
    app = create_interactions_app(
        settings=settings,
        db_factory=lambda: Database(SQLiteBackend(db_file)),
        on_scout_now=lambda _token=None: triggered.__setitem__("count", triggered["count"] + 1),
    )
    client = TestClient(app)

    def send_cmd(data: dict) -> dict:
        import json

        raw = json.dumps({"type": 2, "data": data}).encode("utf-8")
        resp = client.post("/interactions", content=raw, headers=_signed_headers(sk, "1700000001", raw))
        assert resp.status_code == 200
        return resp.json()

    # /add-search
    r1 = send_cmd(
        {
            "name": "add-search",
            "options": [
                {"name": "name", "value": "Pentest Intern"},
                {"name": "track", "value": "cybersecurity"},
                {"name": "keywords", "value": "pentest,soc"},
                {"name": "locations", "value": "helsinki,hanoi"},
            ],
        }
    )
    assert "Pentest Intern" in r1["data"]["content"]

    # /set-level
    r2 = send_cmd({"name": "set-level", "options": [{"name": "levels", "value": "intern,junior,fulltime"}]})
    assert "junior" in r2["data"]["content"]

    # /filters
    r3 = send_cmd({"name": "filters", "options": [{"name": "min_score", "value": 45}, {"name": "add_exclude", "value": "unpaid"}]})
    assert "45" in r3["data"]["content"]
    assert "unpaid" in r3["data"]["content"]

    # /list
    r4 = send_cmd({"name": "list"})
    assert "Pentest Intern" in r4["data"]["content"]

    # /scout-now
    r5 = send_cmd({"name": "scout-now"})
    assert triggered["count"] == 1
    assert "running" in r5["data"]["content"].lower()


def test_feedback_button_component_interaction(tmp_path: Path) -> None:
    import json

    from job_scout.models import JobPosting

    sk = SigningKey.generate()
    pub_hex = sk.verify_key.encode().hex()
    db_file = tmp_path / "fb.db"

    seed_db = Database(SQLiteBackend(db_file))
    job = JobPosting(
        source="email:jobteaser",
        title="Mechanical Design Intern",
        company="KONE",
        location="Espoo, Finland",
        url="https://aalto.jobteaser.com/en/job-offers/777",
        description="SolidWorks and CAD prototyping intern in Espoo.",
    )
    job_hash = seed_db.mark_job_seen(job, score=78, notified=True, track="mechanical")
    seed_db.close()

    settings = Settings(discord_public_key=pub_hex, local_db_path=str(db_file))
    app = create_interactions_app(
        settings=settings,
        db_factory=lambda: Database(SQLiteBackend(db_file)),
    )
    client = TestClient(app)

    def click_button(custom_id: str) -> dict:
        payload = {
            "type": 3,
            "data": {"custom_id": custom_id, "component_type": 2},
            "message": {
                "embeds": [{"title": job.title, "url": job.url}],
                "components": [
                    {
                        "type": 1,
                        "components": [
                            {"type": 2, "style": 5, "label": "Open Posting", "url": job.url}
                        ],
                    }
                ],
            },
        }
        raw = json.dumps(payload).encode("utf-8")
        resp = client.post("/interactions", content=raw, headers=_signed_headers(sk, "1700000002", raw))
        assert resp.status_code == 200
        return resp.json()

    # Click 👍 Relevant
    r_up = click_button(f"fb:up:{job_hash}")
    assert r_up["type"] == 7
    buttons = r_up["data"]["components"][0]["components"]
    assert buttons[0]["label"] == "✓ Relevant"
    assert buttons[0]["disabled"] is True
    assert buttons[1]["disabled"] is False
    assert buttons[3]["url"] == job.url

    # Flip to 👎 Wrong Role
    r_down = click_button(f"fb:down:{job_hash}")
    assert r_down["type"] == 7
    buttons_down = r_down["data"]["components"][0]["components"]
    assert buttons_down[0]["disabled"] is False
    assert buttons_down[1]["label"] == "✓ Wrong Role"
    assert buttons_down[1]["disabled"] is True

    # Flip to ⏱️ Timing / Length (neutral for ML)
    r_skip = click_button(f"fb:skip:{job_hash}")
    assert r_skip["type"] == 7
    buttons_skip = r_skip["data"]["components"][0]["components"]
    assert buttons_skip[2]["label"] == "✓ Bad Timing"
    assert buttons_skip[2]["disabled"] is True

    # Verify DB recorded the timing skip cleanly
    check_db = Database(SQLiteBackend(db_file))
    try:
        assert check_db.get_feedback_stats() == {"total": 1, "liked": 0, "disliked": 0, "skipped": 1}
    finally:
        check_db.close()
