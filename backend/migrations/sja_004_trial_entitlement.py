"""SJA-004A Migration: Backend-Managed 7-Day Trial Entitlement.

Additive, idempotent, and linked 1:1 to ``candidate_profile(candidate_id)`` and ``users(user_id)``.
PostgreSQL migration note: uses standard relational columns, UNIQUE constraints, and ON DELETE CASCADE.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import sqlite3
from typing import Any

MIGRATION_VERSION = "sja_004a_v1"
MIGRATION_DESCRIPTION = "7-day UTC trial entitlement table linked 1:1 to candidate_profile"


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def apply_sja_004a_migration(conn: sqlite3.Connection) -> dict[str, Any]:
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS candidate_trials (
            trial_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL UNIQUE,
            candidate_id TEXT NOT NULL UNIQUE,
            trial_status TEXT NOT NULL DEFAULT 'NOT_STARTED',
            duration_days INTEGER NOT NULL DEFAULT 7,
            activated_at TEXT NOT NULL DEFAULT '',
            expires_at TEXT NOT NULL DEFAULT '',
            cancelled_at TEXT NOT NULL DEFAULT '',
            version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE,
            FOREIGN KEY(candidate_id) REFERENCES candidate_profile(candidate_id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_candidate_trials_status ON candidate_trials(trial_status, expires_at)"
    )
    now = _now_utc_iso()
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
