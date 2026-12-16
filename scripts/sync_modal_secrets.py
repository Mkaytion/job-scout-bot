r"""Sync non-empty secrets from local .env into the Modal secret 'job-scout-secrets'.

Usage:
    .\.venv\Scripts\python.exe scripts\sync_modal_secrets.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from dotenv import dotenv_values

SECRET_NAME = "job-scout-secrets"
ALLOWED_KEYS = [
    "DISCORD_BOT_TOKEN",
    "DISCORD_APPLICATION_ID",
    "DISCORD_PUBLIC_KEY",
    "DISCORD_CHANNEL_ID",
    "DISCORD_GUILD_ID",
    "TURSO_DATABASE_URL",
    "TURSO_AUTH_TOKEN",
    "IMAP_HOST",
    "IMAP_PORT",
    "IMAP_USER",
    "IMAP_PASSWORD",
    "IMAP_FOLDER",
    "IMAP_SEARCH_CRITERIA",
    "SCOUT_MIN_SCORE",
    "SCOUT_MAX_ALERTS_PER_RUN",
]


def main() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    env_path = repo_root / ".env"
    if not env_path.exists():
        raise SystemExit(f".env not found at {env_path}")

    values = dotenv_values(env_path)
    pairs = [f"{k}={values[k]}" for k in ALLOWED_KEYS if values.get(k)]
    if not pairs:
        raise SystemExit("No secrets populated in .env yet.")

    modal_exe = Path(sys.executable).parent / ("modal.exe" if sys.platform == "win32" else "modal")
    cmd = [str(modal_exe), "secret", "create", SECRET_NAME, "--force", *pairs]
    print(f"Uploading {len(pairs)} secret key(s) to Modal secret '{SECRET_NAME}'...")
    proc = subprocess.run(cmd, check=False)
    raise SystemExit(proc.returncode)


if __name__ == "__main__":
    main()
