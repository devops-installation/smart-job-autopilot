"""SJA-004B Migration: Extension Session Lifecycle & Single-Use Handoff Codes.

Additive and idempotent on top of existing ``extension_sessions`` table.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import sqlite3
from typing import Any

MIGRATION_VERSION = "sja_004b_v1"
MIGRATION_DESCRIPTION = "Extension session lifecycle columns and single-use handoff codes"


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _existing_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info([{table}])").fetchall()}


def apply_sja_004b_migration(conn: sqlite3.Connection) -> dict[str, Any]:
    conn.execute("PRAGMA foreign_keys = ON")
    cols = _existing_columns(conn, "extension_sessions")
    additions = {
        "connection_status": "TEXT NOT NULL DEFAULT 'CONNECTED'",
        "expires_at": "TEXT NOT NULL DEFAULT ''",
        "disconnected_at": "TEXT NOT NULL DEFAULT ''",
        "session_token_hash": "TEXT NOT NULL DEFAULT ''",
        "version": "INTEGER NOT NULL DEFAULT 1",
    }
    for col, col_def in additions.items():
        if col not in cols:
            conn.execute(f"ALTER TABLE extension_sessions ADD COLUMN [{col}] {col_def}")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS extension_handoff_codes (
            code_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            candidate_id TEXT NOT NULL,
            code_hash TEXT UNIQUE NOT NULL,
            expires_at TEXT NOT NULL,
            consumed_at TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE,
            FOREIGN KEY(candidate_id) REFERENCES candidate_profile(candidate_id) ON DELETE CASCADE
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ext_sessions_user ON extension_sessions(user_id, connection_status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ext_handoff_user ON extension_handoff_codes(user_id, expires_at)")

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
