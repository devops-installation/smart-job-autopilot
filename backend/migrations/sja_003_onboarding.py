"""SJA-003 Migration: Additive Candidate Onboarding State Persistence.

Connects 1:1 to ``candidate_profile(candidate_id)`` — NEVER creates a second candidate profile.
Idempotent and safe to run repeatedly.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import sqlite3
from typing import Any

MIGRATION_VERSION = "sja_003_v1"
MIGRATION_DESCRIPTION = "Candidate onboarding progress, confirmation, and optional EEO declarations"
IST = timezone(timedelta(hours=5, minutes=30))


def _now_iso() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")


def apply_sja_003_migration(conn: sqlite3.Connection) -> dict[str, Any]:
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS candidate_onboarding_state (
            candidate_id TEXT PRIMARY KEY,
            current_step INTEGER NOT NULL DEFAULT 1,
            completed_steps_json TEXT NOT NULL DEFAULT '[]',
            optional_steps_json TEXT NOT NULL DEFAULT '[]',
            onboarding_status TEXT NOT NULL DEFAULT 'IN_PROGRESS',
            confirmed_at TEXT NOT NULL DEFAULT '',
            eeo_declarations_json TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL,
            FOREIGN KEY(candidate_id) REFERENCES candidate_profile(candidate_id) ON DELETE CASCADE
        )
        """
    )
    now = _now_iso()
    checksum = hashlib.sha256(f"{MIGRATION_VERSION}:{MIGRATION_DESCRIPTION}".encode("utf-8")).hexdigest()[:16]
    conn.execute(
        """
        INSERT INTO schema_migrations (version, description, applied_at, checksum)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(version) DO NOTHING
        """,
        (MIGRATION_VERSION, MIGRATION_DESCRIPTION, now, checksum),
    )
    return {"version": MIGRATION_VERSION, "applied_at": now}
