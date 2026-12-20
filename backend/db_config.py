"""Environment-based database, security, and AI provider configuration."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SQLITE_PATH = BACKEND_DIR / "naukri_applier.db"


def get_database_config() -> dict[str, Any]:
    db_url = os.getenv("DATABASE_URL", "").strip()
    if db_url.startswith("postgresql://") or db_url.startswith("postgres://"):
        return {
            "engine": "postgresql",
            "url": db_url,
            "sqlite_path": DEFAULT_SQLITE_PATH,
            "ssl_mode": os.getenv("PG_SSLMODE", "require"),
        }
    sqlite_path = Path(os.getenv("SQLITE_DB_PATH", str(DEFAULT_SQLITE_PATH)))
    return {
        "engine": "sqlite",
        "url": db_url or f"sqlite:///{sqlite_path}",
        "sqlite_path": sqlite_path,
        "ssl_mode": "disable",
    }


def get_security_config() -> dict[str, Any]:
    dev_fallback = "sja-dev-secret-change-in-production-32bytes"
    env = (os.getenv("SJA_ENV") or os.getenv("ENVIRONMENT") or os.getenv("APP_ENV") or "development").strip().lower()
    secret = os.getenv("SJA_SECRET_KEY", "").strip()
    if env in ("production", "prod", "staging"):
        if not secret or len(secret) < 32 or secret == dev_fallback:
            raise RuntimeError("SJA_SECRET_KEY must be explicitly configured (>= 32 chars, non-default) in production/staging")
    return {
        "secret_key": secret or dev_fallback,
        "access_token_expire_minutes": int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "30")),
        "refresh_token_expire_days": int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "14")),
        "max_failed_logins": int(os.getenv("MAX_FAILED_LOGINS", "5")),
        "lockout_minutes": int(os.getenv("LOGIN_LOCKOUT_MINUTES", "10")),
    }


def get_ai_config() -> dict[str, Any]:
    return {
        "provider": os.getenv("AI_PROVIDER", "auto").strip().lower(),
        "openai_api_key": os.getenv("OPENAI_API_KEY", "").strip(),
        "openai_model": os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip(),
        "gemini_api_key": os.getenv("GEMINI_API_KEY", "").strip(),
        "gemini_model": os.getenv("GEMINI_MODEL", "gemini-2.0-flash").strip(),
        "timeout_sec": int(os.getenv("AI_TIMEOUT_SEC", "25")),
    }
