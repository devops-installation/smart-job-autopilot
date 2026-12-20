"""SJA-004C2 Migration: Additive Unified 9-Section Candidate Profile Expansion.

Reuses existing candidate tables — adds only missing columns and ``candidate_references``.
Idempotent and PostgreSQL-ready.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import sqlite3
from typing import Any

MIGRATION_VERSION = "sja_004c_v1"
MIGRATION_DESCRIPTION = "Additive 9-section profile columns and candidate_references table"


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _existing_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info([{table}])").fetchall()}


def _ensure_columns(conn: sqlite3.Connection, table: str, additions: dict[str, str]) -> list[str]:
    added: list[str] = []
    cols = _existing_columns(conn, table)
    for col, col_def in additions.items():
        if col not in cols:
            conn.execute(f"ALTER TABLE [{table}] ADD COLUMN [{col}] {col_def}")
            added.append(f"{table}.{col}")
    return added


def apply_sja_004c_migration(conn: sqlite3.Connection) -> dict[str, Any]:
    conn.execute("PRAGMA foreign_keys = ON")
    added: list[str] = []

    added.extend(
        _ensure_columns(
            conn,
            "candidate_profile",
            {
                "timezone": "TEXT NOT NULL DEFAULT ''",
                "profile_photo_ref": "TEXT NOT NULL DEFAULT ''",
                "include_photo_in_applications": "INTEGER NOT NULL DEFAULT 0",
                "headline": "TEXT NOT NULL DEFAULT ''",
                "about_you": "TEXT NOT NULL DEFAULT ''",
                "send_cover_letter": "INTEGER NOT NULL DEFAULT 0",
                "cover_letter_template": "TEXT NOT NULL DEFAULT ''",
            },
        )
    )
    added.extend(
        _ensure_columns(
            conn,
            "education_records",
            {
                "display_order": "INTEGER NOT NULL DEFAULT 0",
                "start_month": "TEXT NOT NULL DEFAULT ''",
                "start_year": "TEXT NOT NULL DEFAULT ''",
                "end_month": "TEXT NOT NULL DEFAULT ''",
                "end_year": "TEXT NOT NULL DEFAULT ''",
            },
        )
    )
    added.extend(
        _ensure_columns(
            conn,
            "employment_records",
            {
                "display_order": "INTEGER NOT NULL DEFAULT 0",
                "start_month": "TEXT NOT NULL DEFAULT ''",
                "start_year": "TEXT NOT NULL DEFAULT ''",
                "end_month": "TEXT NOT NULL DEFAULT ''",
                "end_year": "TEXT NOT NULL DEFAULT ''",
            },
        )
    )
    added.extend(
        _ensure_columns(
            conn,
            "employment_projects",
            {
                "project_url": "TEXT NOT NULL DEFAULT ''",
            },
        )
    )
    added.extend(
        _ensure_columns(
            conn,
            "candidate_contacts",
            {
                "link_label": "TEXT NOT NULL DEFAULT ''",
            },
        )
    )
    added.extend(
        _ensure_columns(
            conn,
            "candidate_availability",
            {
                "security_clearance": "TEXT NOT NULL DEFAULT ''",
                "willing_to_relocate": "TEXT NOT NULL DEFAULT ''",
                "willing_to_travel": "TEXT NOT NULL DEFAULT ''",
                "drivers_license": "TEXT NOT NULL DEFAULT ''",
                "background_check_consent": "TEXT NOT NULL DEFAULT ''",
                "drug_test_consent": "TEXT NOT NULL DEFAULT ''",
                "no_work_authorization": "INTEGER NOT NULL DEFAULT 0",
            },
        )
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS candidate_references (
            reference_id TEXT PRIMARY KEY,
            candidate_id TEXT NOT NULL,
            reference_type TEXT NOT NULL DEFAULT 'professional',
            name TEXT NOT NULL,
            designation TEXT NOT NULL DEFAULT '',
            company TEXT NOT NULL DEFAULT '',
            relationship TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL DEFAULT '',
            phone_country_code TEXT NOT NULL DEFAULT '',
            phone_number TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(candidate_id) REFERENCES candidate_profile(candidate_id) ON DELETE CASCADE
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_candidate_refs_cand ON candidate_references(candidate_id)")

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
    return {"version": MIGRATION_VERSION, "applied_at": now, "columns_added": added}
