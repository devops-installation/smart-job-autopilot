"""SJA-002 Migration: Unified Candidate Data Foundation, Identity & Canonical Profile Model.

Design guarantees:
- Additive and non-destructive: NEVER drops or recreates existing tables or deletes data.
- Idempotent: safe to run repeatedly (tracks version in ``schema_migrations``).
- Transactional: runs schema & backfill changes cleanly inside SQLite transactions.
- Foreign-key safe: enables ``PRAGMA foreign_keys = ON`` and validates integrity.
- PostgreSQL-ready: standard relational types, explicit FKs, indexes, and uniqueness constraints.
- Honest backfill: links existing candidate records ONLY when ownership is unambiguous;
  NEVER fabricates missing emails, passwords, users, work authorizations, or dates.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import shutil
import sqlite3
from typing import Any

MIGRATION_VERSION = "sja_002_v1"
MIGRATION_DESCRIPTION = "Unified Candidate Data Foundation, Identity, Provenance, Aliases, Verification, Conflicts"
IST = timezone(timedelta(hours=5, minutes=30))


def _now_iso() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")


def _existing_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info([{table}])").fetchall()}


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    ).fetchone()
    return row is not None


def _ensure_columns(
    conn: sqlite3.Connection,
    table: str,
    columns: dict[str, str],
    report: dict[str, Any],
) -> None:
    if not _table_exists(conn, table):
        report["skipped"].append({"table": table, "reason": "table_missing"})
        return
    existing = _existing_columns(conn, table)
    for col_name, col_def in columns.items():
        if col_name not in existing:
            conn.execute(f"ALTER TABLE [{table}] ADD COLUMN [{col_name}] {col_def}")
            report["columns_added"].append(f"{table}.{col_name}")


def _ensure_table(
    conn: sqlite3.Connection,
    table_name: str,
    ddl: str,
    report: dict[str, Any],
) -> None:
    existed = _table_exists(conn, table_name)
    conn.execute(ddl)
    if not existed:
        report["tables_created"].append(table_name)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def create_verified_backup(db_path: Path, backup_dir: Path | None = None) -> dict[str, Any]:
    """Create a timestamped SHA-256-verified copy of the SQLite database prior to migration."""
    src = Path(db_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Database not found: {src}")
    bdir = Path(backup_dir) if backup_dir else (src.parent / "backups")
    bdir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(IST).strftime("%Y%m%d_%H%M%S")
    dst = bdir / f"{src.stem}_pre_{MIGRATION_VERSION}_{stamp}.db"
    shutil.copy2(src, dst)
    src_hash = sha256_file(src)
    dst_hash = sha256_file(dst)
    if src_hash != dst_hash:
        dst.unlink(missing_ok=True)
        raise RuntimeError("Backup verification failed: SHA-256 mismatch")
    return {"backup_path": str(dst), "sha256": dst_hash, "bytes": dst.stat().st_size}


def apply_sja_002_migration(conn: sqlite3.Connection) -> dict[str, Any]:
    """Apply SJA-002 schema & non-destructive backfill on an open SQLite connection."""
    conn.execute("PRAGMA foreign_keys = ON")
    report: dict[str, Any] = {
        "version": MIGRATION_VERSION,
        "applied_at": _now_iso(),
        "tables_created": [],
        "columns_added": [],
        "indexes_created": [],
        "migrated": {},
        "skipped": [],
        "conflicting": [],
        "invalid": [],
    }

    # 1. Versioned migration tracking table
    _ensure_table(
        conn,
        "schema_migrations",
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            description TEXT NOT NULL,
            applied_at TEXT NOT NULL,
            checksum TEXT DEFAULT ''
        )
        """,
        report,
    )

    # 2. Safe additive columns on existing tables (preserving all existing columns & data)
    _ensure_columns(
        conn,
        "users",
        {
            "mobile_number": "TEXT DEFAULT ''",
            "account_status": "TEXT NOT NULL DEFAULT 'ACTIVE'",
        },
        report,
    )
    _ensure_columns(
        conn,
        "candidate_profile",
        {
            "display_name": "TEXT DEFAULT ''",
            "profile_status": "TEXT NOT NULL DEFAULT 'INCOMPLETE'",
            "created_at": "TEXT DEFAULT ''",
        },
        report,
    )
    _ensure_columns(
        conn,
        "candidate_addresses",
        {
            "address_line_2": "TEXT DEFAULT ''",
            "is_current": "INTEGER DEFAULT 1",
            "verification_status": "TEXT NOT NULL DEFAULT 'UNVERIFIED'",
            "provenance_id": "TEXT DEFAULT ''",
        },
        report,
    )
    _ensure_columns(
        conn,
        "education_records",
        {
            "candidate_id": "TEXT DEFAULT ''",
            "qualification": "TEXT DEFAULT ''",
            "degree": "TEXT DEFAULT ''",
            "specialization": "TEXT DEFAULT ''",
            "country": "TEXT DEFAULT ''",
            "completion_status": "TEXT DEFAULT ''",
            "grade_type": "TEXT DEFAULT ''",
            "grade_value": "TEXT DEFAULT ''",
            "verification_status": "TEXT NOT NULL DEFAULT 'UNVERIFIED'",
            "provenance_id": "TEXT DEFAULT ''",
        },
        report,
    )
    _ensure_columns(
        conn,
        "employment_records",
        {
            "candidate_id": "TEXT DEFAULT ''",
            "verification_status": "TEXT NOT NULL DEFAULT 'UNVERIFIED'",
            "provenance_id": "TEXT DEFAULT ''",
        },
        report,
    )
    _ensure_columns(
        conn,
        "candidate_skill_evidence",
        {
            "candidate_id": "TEXT DEFAULT ''",
            "user_id": "TEXT DEFAULT 'user_owner'",
            "proficiency_level": "TEXT DEFAULT ''",
            "verification_status": "TEXT NOT NULL DEFAULT 'UNVERIFIED'",
            "provenance_id": "TEXT DEFAULT ''",
        },
        report,
    )
    _ensure_columns(
        conn,
        "certifications",
        {
            "verification_status": "TEXT NOT NULL DEFAULT 'UNVERIFIED'",
            "provenance_id": "TEXT DEFAULT ''",
        },
        report,
    )
    _ensure_columns(
        conn,
        "languages",
        {
            "verification_status": "TEXT NOT NULL DEFAULT 'UNVERIFIED'",
            "provenance_id": "TEXT DEFAULT ''",
        },
        report,
    )
    _ensure_columns(
        conn,
        "document_references",
        {
            "candidate_id": "TEXT DEFAULT ''",
            "original_filename": "TEXT DEFAULT ''",
            "storage_backend": "TEXT DEFAULT 'local_private'",
            "secure_storage_ref": "TEXT DEFAULT ''",
            "sha256_hash": "TEXT DEFAULT ''",
            "is_primary": "INTEGER DEFAULT 0",
            "verification_status": "TEXT NOT NULL DEFAULT 'UNVERIFIED'",
            "provenance_id": "TEXT DEFAULT ''",
            "created_at": "TEXT DEFAULT ''",
        },
        report,
    )
    _ensure_columns(
        conn,
        "candidate_facts",
        {
            "candidate_id": "TEXT DEFAULT ''",
            "canonical_key": "TEXT DEFAULT ''",
            "original_value": "TEXT DEFAULT ''",
            "source_entity_type": "TEXT DEFAULT ''",
            "source_entity_id": "TEXT DEFAULT ''",
            "verification_status": "TEXT NOT NULL DEFAULT 'UNVERIFIED'",
            "provenance_id": "TEXT DEFAULT ''",
            "created_at": "TEXT DEFAULT ''",
        },
        report,
    )
    _ensure_columns(
        conn,
        "fact_representations",
        {
            "candidate_id": "TEXT DEFAULT ''",
            "fact_id": "TEXT DEFAULT ''",
            "representation_type": "TEXT DEFAULT ''",
            "formatting_context": "TEXT DEFAULT ''",
        },
        report,
    )

    # 3. New normalized candidate domain tables (PostgreSQL-friendly relational design)
    _ensure_table(
        conn,
        "candidate_contacts",
        """
        CREATE TABLE IF NOT EXISTS candidate_contacts (
            contact_id TEXT PRIMARY KEY,
            candidate_id TEXT NOT NULL,
            contact_type TEXT NOT NULL,
            contact_value TEXT NOT NULL,
            original_value TEXT DEFAULT '',
            is_primary INTEGER NOT NULL DEFAULT 0,
            verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
            provenance_id TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(candidate_id) REFERENCES candidate_profile(candidate_id) ON DELETE CASCADE,
            UNIQUE(candidate_id, contact_type, contact_value)
        )
        """,
        report,
    )
    _ensure_table(
        conn,
        "employment_projects",
        """
        CREATE TABLE IF NOT EXISTS employment_projects (
            project_id TEXT PRIMARY KEY,
            candidate_id TEXT NOT NULL,
            employment_id TEXT,
            project_name TEXT NOT NULL,
            client_name TEXT DEFAULT '',
            project_role TEXT DEFAULT '',
            project_description TEXT DEFAULT '',
            technologies_json TEXT NOT NULL DEFAULT '[]',
            start_date TEXT DEFAULT '',
            end_date TEXT DEFAULT '',
            verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
            provenance_id TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(candidate_id) REFERENCES candidate_profile(candidate_id) ON DELETE CASCADE,
            FOREIGN KEY(employment_id) REFERENCES employment_records(record_id) ON DELETE SET NULL
        )
        """,
        report,
    )
    _ensure_table(
        conn,
        "candidate_passports",
        """
        CREATE TABLE IF NOT EXISTS candidate_passports (
            passport_id TEXT PRIMARY KEY,
            candidate_id TEXT NOT NULL,
            has_passport INTEGER NOT NULL DEFAULT 0,
            holder_name TEXT DEFAULT '',
            passport_number_masked TEXT DEFAULT '',
            passport_number_encrypted TEXT DEFAULT '',
            issuing_country TEXT DEFAULT '',
            issue_date TEXT DEFAULT '',
            expiry_date TEXT DEFAULT '',
            verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
            provenance_id TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(candidate_id) REFERENCES candidate_profile(candidate_id) ON DELETE CASCADE
        )
        """,
        report,
    )
    _ensure_table(
        conn,
        "candidate_visas",
        """
        CREATE TABLE IF NOT EXISTS candidate_visas (
            visa_id TEXT PRIMARY KEY,
            candidate_id TEXT NOT NULL,
            has_visa INTEGER NOT NULL DEFAULT 0,
            visa_country TEXT DEFAULT '',
            visa_type TEXT DEFAULT '',
            visa_status TEXT DEFAULT '',
            issue_date TEXT DEFAULT '',
            expiry_date TEXT DEFAULT '',
            verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
            provenance_id TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(candidate_id) REFERENCES candidate_profile(candidate_id) ON DELETE CASCADE
        )
        """,
        report,
    )
    _ensure_table(
        conn,
        "candidate_work_authorizations",
        """
        CREATE TABLE IF NOT EXISTS candidate_work_authorizations (
            auth_id TEXT PRIMARY KEY,
            candidate_id TEXT NOT NULL,
            country TEXT NOT NULL,
            authorization_status TEXT NOT NULL,
            requires_sponsorship INTEGER,
            valid_from TEXT DEFAULT '',
            valid_until TEXT DEFAULT '',
            evidence_note TEXT DEFAULT '',
            verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
            provenance_id TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(candidate_id) REFERENCES candidate_profile(candidate_id) ON DELETE CASCADE,
            UNIQUE(candidate_id, country)
        )
        """,
        report,
    )
    _ensure_table(
        conn,
        "candidate_availability",
        """
        CREATE TABLE IF NOT EXISTS candidate_availability (
            availability_id TEXT PRIMARY KEY,
            candidate_id TEXT NOT NULL UNIQUE,
            notice_period_value INTEGER,
            notice_period_unit TEXT DEFAULT '',
            available_from TEXT DEFAULT '',
            employment_status TEXT DEFAULT '',
            verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
            provenance_id TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(candidate_id) REFERENCES candidate_profile(candidate_id) ON DELETE CASCADE
        )
        """,
        report,
    )
    _ensure_table(
        conn,
        "candidate_compensation",
        """
        CREATE TABLE IF NOT EXISTS candidate_compensation (
            compensation_id TEXT PRIMARY KEY,
            candidate_id TEXT NOT NULL UNIQUE,
            current_amount REAL,
            expected_amount REAL,
            currency TEXT NOT NULL,
            period TEXT NOT NULL,
            is_negotiable INTEGER,
            verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
            provenance_id TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(candidate_id) REFERENCES candidate_profile(candidate_id) ON DELETE CASCADE
        )
        """,
        report,
    )
    _ensure_table(
        conn,
        "candidate_preference_items",
        """
        CREATE TABLE IF NOT EXISTS candidate_preference_items (
            pref_item_id TEXT PRIMARY KEY,
            candidate_id TEXT NOT NULL,
            pref_domain TEXT NOT NULL,
            pref_value TEXT NOT NULL,
            normalized_value TEXT NOT NULL,
            priority INTEGER NOT NULL DEFAULT 1,
            verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
            provenance_id TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(candidate_id) REFERENCES candidate_profile(candidate_id) ON DELETE CASCADE,
            UNIQUE(candidate_id, pref_domain, normalized_value)
        )
        """,
        report,
    )

    # 4. Canonical fact intelligence, provenance, verification, and conflict tables
    _ensure_table(
        conn,
        "fact_provenance",
        """
        CREATE TABLE IF NOT EXISTS fact_provenance (
            provenance_id TEXT PRIMARY KEY,
            candidate_id TEXT NOT NULL,
            source_type TEXT NOT NULL,
            source_reference TEXT DEFAULT '',
            extraction_method TEXT DEFAULT 'direct_entry',
            captured_at TEXT NOT NULL,
            reviewed_at TEXT DEFAULT '',
            FOREIGN KEY(candidate_id) REFERENCES candidate_profile(candidate_id) ON DELETE CASCADE
        )
        """,
        report,
    )
    _ensure_table(
        conn,
        "fact_aliases",
        """
        CREATE TABLE IF NOT EXISTS fact_aliases (
            alias_id TEXT PRIMARY KEY,
            fact_id TEXT NOT NULL,
            candidate_id TEXT NOT NULL,
            alias TEXT NOT NULL,
            normalized_alias TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(fact_id) REFERENCES candidate_facts(fact_id) ON DELETE CASCADE,
            FOREIGN KEY(candidate_id) REFERENCES candidate_profile(candidate_id) ON DELETE CASCADE,
            UNIQUE(candidate_id, normalized_alias)
        )
        """,
        report,
    )
    _ensure_table(
        conn,
        "verification_history",
        """
        CREATE TABLE IF NOT EXISTS verification_history (
            history_id TEXT PRIMARY KEY,
            candidate_id TEXT NOT NULL,
            fact_id TEXT DEFAULT '',
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            previous_status TEXT DEFAULT '',
            new_status TEXT NOT NULL,
            verification_method TEXT DEFAULT '',
            reason TEXT DEFAULT '',
            changed_by TEXT DEFAULT '',
            changed_at TEXT NOT NULL,
            FOREIGN KEY(candidate_id) REFERENCES candidate_profile(candidate_id) ON DELETE CASCADE
        )
        """,
        report,
    )
    _ensure_table(
        conn,
        "fact_conflicts",
        """
        CREATE TABLE IF NOT EXISTS fact_conflicts (
            conflict_id TEXT PRIMARY KEY,
            candidate_id TEXT NOT NULL,
            fact_key TEXT NOT NULL,
            existing_value TEXT DEFAULT '',
            incoming_value TEXT DEFAULT '',
            existing_source TEXT DEFAULT '',
            incoming_source TEXT DEFAULT '',
            resolution_status TEXT NOT NULL DEFAULT 'OPEN',
            resolved_value TEXT DEFAULT '',
            resolution_note TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            resolved_at TEXT DEFAULT '',
            FOREIGN KEY(candidate_id) REFERENCES candidate_profile(candidate_id) ON DELETE CASCADE
        )
        """,
        report,
    )

    # 5. Indexes for multi-user scale & fast candidate-scoped lookups
    index_ddls = [
        ("idx_candidate_profile_user_unique", "CREATE UNIQUE INDEX IF NOT EXISTS idx_candidate_profile_user_unique ON candidate_profile(user_id) WHERE user_id IS NOT NULL AND user_id != ''"),
        ("idx_candidate_contacts_cand", "CREATE INDEX IF NOT EXISTS idx_candidate_contacts_cand ON candidate_contacts(candidate_id)"),
        ("idx_employment_projects_cand", "CREATE INDEX IF NOT EXISTS idx_employment_projects_cand ON employment_projects(candidate_id, employment_id)"),
        ("idx_education_cand", "CREATE INDEX IF NOT EXISTS idx_education_cand ON education_records(candidate_id)"),
        ("idx_employment_cand", "CREATE INDEX IF NOT EXISTS idx_employment_cand ON employment_records(candidate_id)"),
        ("idx_skills_cand", "CREATE INDEX IF NOT EXISTS idx_skills_cand ON candidate_skill_evidence(candidate_id)"),
        ("idx_passports_cand", "CREATE INDEX IF NOT EXISTS idx_passports_cand ON candidate_passports(candidate_id)"),
        ("idx_visas_cand", "CREATE INDEX IF NOT EXISTS idx_visas_cand ON candidate_visas(candidate_id)"),
        ("idx_work_auth_cand", "CREATE INDEX IF NOT EXISTS idx_work_auth_cand ON candidate_work_authorizations(candidate_id)"),
        ("idx_pref_items_cand", "CREATE INDEX IF NOT EXISTS idx_pref_items_cand ON candidate_preference_items(candidate_id, pref_domain)"),
        ("idx_facts_cand_canonical", "CREATE INDEX IF NOT EXISTS idx_facts_cand_canonical ON candidate_facts(candidate_id, canonical_key)"),
        ("idx_fact_aliases_fact", "CREATE INDEX IF NOT EXISTS idx_fact_aliases_fact ON fact_aliases(fact_id)"),
        ("idx_fact_prov_cand", "CREATE INDEX IF NOT EXISTS idx_fact_prov_cand ON fact_provenance(candidate_id)"),
        ("idx_verif_hist_cand", "CREATE INDEX IF NOT EXISTS idx_verif_hist_cand ON verification_history(candidate_id, entity_type, entity_id)"),
        ("idx_fact_conflicts_cand", "CREATE INDEX IF NOT EXISTS idx_fact_conflicts_cand ON fact_conflicts(candidate_id, resolution_status)"),
        ("idx_doc_refs_cand", "CREATE INDEX IF NOT EXISTS idx_doc_refs_cand ON document_references(candidate_id)"),
    ]
    for idx_name, ddl in index_ddls:
        try:
            conn.execute(ddl)
            report["indexes_created"].append(idx_name)
        except sqlite3.IntegrityError as exc:
            report["conflicting"].append({"index": idx_name, "error": str(exc)})

    # 6. Safe, non-destructive backfill for unambiguous existing records
    now = _now_iso()
    profiles = []
    if _table_exists(conn, "candidate_profile"):
        profiles = conn.execute("SELECT candidate_id, user_id, full_name, display_name, created_at FROM candidate_profile").fetchall()
        for cid, uid, full_name, disp_name, created_at in profiles:
            updates = {}
            if not (disp_name or "").strip() and (full_name or "").strip():
                updates["display_name"] = full_name.strip()
            if not (created_at or "").strip():
                updates["created_at"] = now
            if updates:
                sets = ", ".join(f"{k} = ?" for k in updates)
                conn.execute(f"UPDATE candidate_profile SET {sets} WHERE candidate_id = ?", (*updates.values(), cid))
        report["migrated"]["candidate_profiles_checked"] = len(profiles)

    # Link legacy records only when a single unambiguous owner profile exists
    if len(profiles) == 1:
        sole_cid, sole_uid = profiles[0][0], profiles[0][1] or "user_owner"
        if not profiles[0][1]:
            conn.execute("UPDATE candidate_profile SET user_id = ? WHERE candidate_id = ?", (sole_uid, sole_cid))
        for tbl in ("education_records", "employment_records", "candidate_facts", "candidate_skill_evidence", "certifications", "languages", "document_references"):
            if _table_exists(conn, tbl):
                cols = _existing_columns(conn, tbl)
                if "candidate_id" in cols:
                    cur = conn.execute(
                        f"UPDATE [{tbl}] SET candidate_id = ? WHERE candidate_id IS NULL OR candidate_id = ''",
                        (sole_cid,),
                    )
                    report["migrated"][f"{tbl}_linked_candidate_id"] = cur.rowcount
    elif len(profiles) > 1:
        # Multi-profile DB: link only where user_id matches exactly
        for tbl in ("education_records", "employment_records", "candidate_facts", "certifications", "languages", "document_references"):
            if _table_exists(conn, tbl):
                cols = _existing_columns(conn, tbl)
                if "candidate_id" in cols and "user_id" in cols:
                    cur = conn.execute(
                        f"""
                        UPDATE [{tbl}]
                        SET candidate_id = (
                            SELECT p.candidate_id FROM candidate_profile p
                            WHERE p.user_id = [{tbl}].user_id
                            LIMIT 1
                        )
                        WHERE (candidate_id IS NULL OR candidate_id = '')
                          AND user_id IS NOT NULL AND user_id != ''
                          AND EXISTS (SELECT 1 FROM candidate_profile p WHERE p.user_id = [{tbl}].user_id)
                        """
                    )
                    report["migrated"][f"{tbl}_linked_by_user_id"] = cur.rowcount

    # Normalize canonical_key, original_value, created_at, and verification_status on existing candidate_facts
    if _table_exists(conn, "candidate_facts"):
        rows = conn.execute(
            "SELECT fact_id, fact_key, fact_value, verified, conflict_status, canonical_key, original_value, verification_status, created_at FROM candidate_facts"
        ).fetchall()
        updated_facts = 0
        for fid, fkey, fval, verified, cstat, ckey, orig_val, vstat, c_at in rows:
            new_ckey = ckey or (fkey.split(":", 1)[-1] if ":" in (fkey or "") else (fkey or ""))
            new_orig = orig_val if orig_val else (fval or "")
            if str(cstat or "").strip():
                new_vstat = "CONFLICTED"
            elif vstat in ("VERIFIED", "UNVERIFIED", "NEEDS_REVIEW", "MISSING", "CONFLICTED") and vstat != "UNVERIFIED":
                new_vstat = vstat
            else:
                new_vstat = "VERIFIED" if int(verified or 0) == 1 else "UNVERIFIED"
            new_cat = c_at or now
            if (new_ckey, new_orig, new_vstat, new_cat) != (ckey, orig_val, vstat, c_at):
                conn.execute(
                    """
                    UPDATE candidate_facts
                    SET canonical_key = ?, original_value = ?, verification_status = ?, created_at = ?
                    WHERE fact_id = ?
                    """,
                    (new_ckey, new_orig, new_vstat, new_cat, fid),
                )
                updated_facts += 1
        report["migrated"]["candidate_facts_normalized"] = updated_facts

    # Populate separated education columns without erasing legacy course/branch/gpa
    if _table_exists(conn, "education_records"):
        rows = conn.execute(
            "SELECT record_id, course, branch, degree_level, gpa, verified, conflict_status, qualification, degree, specialization, grade_value, verification_status FROM education_records"
        ).fetchall()
        updated_edu = 0
        for rid, course, branch, deg_lvl, gpa, verified, cstat, qual, deg, spec, gval, vstat in rows:
            new_qual = qual or (deg_lvl or course or "")
            new_deg = deg or (course or "")
            new_spec = spec or (branch or "")
            new_gval = gval or (gpa or "")
            if str(cstat or "").strip():
                new_vstat = "CONFLICTED"
            else:
                new_vstat = "VERIFIED" if int(verified or 0) == 1 else (vstat or "UNVERIFIED")
            if (new_qual, new_deg, new_spec, new_gval, new_vstat) != (qual, deg, spec, gval, vstat):
                conn.execute(
                    """
                    UPDATE education_records
                    SET qualification = ?, degree = ?, specialization = ?, grade_value = ?, verification_status = ?
                    WHERE record_id = ?
                    """,
                    (new_qual, new_deg, new_spec, new_gval, new_vstat, rid),
                )
                updated_edu += 1
        report["migrated"]["education_records_normalized"] = updated_edu

    # Record verification_status on existing employment_records
    if _table_exists(conn, "employment_records"):
        cur = conn.execute(
            """
            UPDATE employment_records
            SET verification_status = CASE
                WHEN TRIM(COALESCE(conflict_status, '')) != '' THEN 'CONFLICTED'
                WHEN COALESCE(verified, 0) = 1 THEN 'VERIFIED'
                ELSE 'UNVERIFIED'
            END
            WHERE verification_status = 'UNVERIFIED' AND (COALESCE(verified, 0) = 1 OR TRIM(COALESCE(conflict_status, '')) != '')
            """
        )
        report["migrated"]["employment_records_status_synced"] = cur.rowcount

    # Record migration checksum
    checksum = hashlib.sha256(f"{MIGRATION_VERSION}:{MIGRATION_DESCRIPTION}".encode("utf-8")).hexdigest()[:16]
    conn.execute(
        """
        INSERT INTO schema_migrations (version, description, applied_at, checksum)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(version) DO NOTHING
        """,
        (MIGRATION_VERSION, MIGRATION_DESCRIPTION, now, checksum),
    )

    # Foreign-key integrity check
    fk_issues = conn.execute("PRAGMA foreign_key_check").fetchall()
    if fk_issues:
        report["invalid"].append({"foreign_key_check": [list(r) for r in fk_issues]})

    return report


def run_migration_on_file(db_path: Path, *, create_backup: bool = True, backup_dir: Path | None = None) -> dict[str, Any]:
    """Run SJA-002 migration safely against a SQLite file path."""
    target = Path(db_path).resolve()
    backup_info = create_verified_backup(target, backup_dir=backup_dir) if create_backup else None
    with closing(sqlite3.connect(target)) as conn:
        try:
            conn.execute("BEGIN")
            report = apply_sja_002_migration(conn)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    if backup_info:
        report["backup"] = backup_info
    return report


if __name__ == "__main__":
    import json
    import sys

    default_db = Path(__file__).resolve().parent.parent / "naukri_applier.db"
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else default_db
    result = run_migration_on_file(target, create_backup=True)
    print(json.dumps(result, indent=2))
