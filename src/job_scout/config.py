"""Application settings and YAML configuration loaders."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Discord
    discord_bot_token: str = ""
    discord_application_id: str = ""
    discord_public_key: str = ""
    discord_channel_id: str = ""
    discord_guild_id: str = ""

    # Shared DB (Turso libSQL HTTP API or local SQLite)
    turso_database_url: str = ""
    turso_auth_token: str = ""
    local_db_path: str = "./data/job_scout.db"

    # Gmail IMAP for JobTeaser / LinkedIn / Indeed alerts
    imap_host: str = "imap.gmail.com"
    imap_port: int = 993
    imap_user: str = ""
    imap_password: str = ""
    imap_folder: str = "INBOX"
    imap_search_criteria: str = "UNSEEN"

    # Runtime tuning
    scout_min_score: int = 35
    scout_max_alerts_per_run: int = 15
    scout_interval_minutes: int = 120
    config_dir: str = "./config"

    @property
    def uses_turso(self) -> bool:
        return bool(self.turso_database_url.strip() and self.turso_auth_token.strip())

    @property
    def imap_configured(self) -> bool:
        return bool(self.imap_user.strip() and self.imap_password.strip())

    def resolve_config_dir(self) -> Path:
        configured = Path(self.config_dir)
        if configured.exists():
            return configured
        # Fallback relative to repository root (two levels above src/job_scout)
        repo_fallback = Path(__file__).resolve().parents[2] / "config"
        if repo_fallback.exists():
            return repo_fallback
        return configured


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data if isinstance(data, dict) else {}


def load_profile_config(config_dir: Path | None = None) -> dict[str, Any]:
    base = config_dir or get_settings().resolve_config_dir()
    return _load_yaml(base / "profile.yaml")


def load_keywords_config(config_dir: Path | None = None) -> dict[str, Any]:
    base = config_dir or get_settings().resolve_config_dir()
    return _load_yaml(base / "keywords.yaml")


def load_ats_targets(config_dir: Path | None = None) -> dict[str, Any]:
    base = config_dir or get_settings().resolve_config_dir()
    return _load_yaml(base / "ats_targets.yaml")
