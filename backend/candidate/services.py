"""Reusable domain services for Unified Candidate Data Foundation (SJA-002).

Core guarantees:
- ONE account (user_id) -> ONE authoritative candidate_profile (candidate_id).
- Strict ownership enforcement on EVERY read, update, and delete.
- Never trust client-supplied candidate_id or candidate name as identity.
- Preserve original input, provenance, verification status, and conflicts.
- Never fabricate missing facts or infer work authorization from passport/visa.
- Separate canonical facts from aliases and derived answer representations.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any
import uuid

from .constants import (
    ADDRESS_TYPES,
    CONTACT_TYPES,
    CONFLICT_RESOLUTION_STATUSES,
    DOCUMENT_TYPES,
    EMPLOYMENT_STATUSES,
    PREF_DOMAINS,
    PROFILE_STATUSES,
    PROVENANCE_SOURCE_TYPES,
    VALUE_TYPES,
    VERIFICATION_STATUS_SET,
)
from .normalization import (
    calculate_non_overlapping_experience,
    encrypt_sensitive,
    mask_sensitive,
    normalize_alias,
    normalize_compensation_period,
    normalize_country,
    normalize_currency,
    normalize_date,
    normalize_email,
    normalize_key,
    normalize_notice_period_unit,
    normalize_phone,
    normalize_skill_name,
    normalize_text,
    normalize_verification_status,
    validate_date_range,
    validate_grade,
)
from .repository import CandidateRepository, now_iso


class CandidateError(Exception):
    """Base domain error for candidate foundation services."""

    status_code = 400


class CandidateValidationError(CandidateError):
    status_code = 400


class CandidateOwnershipError(CandidateError):
    status_code = 403


class CandidateNotFoundError(CandidateError):
    status_code = 404


class CandidateConflictError(CandidateError):
    status_code = 409


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _require_user_id(user_id: str | None) -> str:
    uid = (user_id or "").strip()
    if not uid:
        raise CandidateOwnershipError("Authenticated user_id is required")
    return uid


def _record_provenance(
    conn: sqlite3.Connection,
    *,
    candidate_id: str,
    source_type: str = "candidate_input",
    source_reference: str = "",
    extraction_method: str = "direct_entry",
) -> str:
    st = source_type if source_type in PROVENANCE_SOURCE_TYPES else "candidate_input"
    prov_id = _new_id("prov")
    now = now_iso()
    conn.execute(
        """
        INSERT INTO fact_provenance (provenance_id, candidate_id, source_type, source_reference, extraction_method, captured_at, reviewed_at)
        VALUES (?, ?, ?, ?, ?, ?, '')
        """,
        (prov_id, candidate_id, st, source_reference, extraction_method, now),
    )
    return prov_id


def _log_verification(
    conn: sqlite3.Connection,
    *,
    candidate_id: str,
    entity_type: str,
    entity_id: str,
    previous_status: str,
    new_status: str,
    verification_method: str = "direct",
    reason: str = "",
    changed_by: str = "",
    fact_id: str = "",
) -> str:
    hid = _new_id("vh")
    conn.execute(
        """
        INSERT INTO verification_history (
            history_id, candidate_id, fact_id, entity_type, entity_id,
            previous_status, new_status, verification_method, reason, changed_by, changed_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            hid, candidate_id, fact_id, entity_type, entity_id,
            previous_status, new_status, verification_method, reason, changed_by, now_iso(),
        ),
    )
    return hid


def _invalidate_representations(conn: sqlite3.Connection, *, candidate_id: str, fact_id: str, reason_source: str) -> int:
    cur = conn.execute(
        """
        UPDATE fact_representations
        SET verified = 0, source = ?, updated_at = ?
        WHERE candidate_id = ? AND fact_id = ?
        """,
        (reason_source, now_iso(), candidate_id, fact_id),
    )
    return cur.rowcount


def _invalidate_facts_for_source(
    conn: sqlite3.Connection,
    *,
    candidate_id: str,
    user_id: str,
    source_entity_type: str,
    source_entity_id: str,
    reason: str,
) -> list[str]:
    """Invalidate canonical facts tied to a deleted/deactivated source record.

    Preserves ``fact_id``, provenance, and ``verification_history`` for auditability while
    marking ``fact_value=''``, ``verified=0``, ``verification_status='MISSING'``, and marking
    all derived representations ``verified=0`` so no silently usable orphan facts remain.
    """
    rows = conn.execute(
        """
        SELECT fact_id, verification_status, fact_value
        FROM candidate_facts
        WHERE candidate_id = ? AND source_entity_type = ? AND source_entity_id = ?
        """,
        (candidate_id, source_entity_type, source_entity_id),
    ).fetchall()
    invalidated: list[str] = []
    now = now_iso()
    for row in rows:
        fid = str(row["fact_id"])
        prev = str(row["verification_status"] or "UNVERIFIED")
        conn.execute(
            """
            UPDATE candidate_facts
            SET fact_value = '', verified = 0, verification_status = 'MISSING',
                conflict_status = '', conflict_note = ?, updated_at = ?
            WHERE fact_id = ? AND candidate_id = ?
            """,
            (reason, now, fid, candidate_id),
        )
        _invalidate_representations(conn, candidate_id=candidate_id, fact_id=fid, reason_source="stale_source_deleted")
        _log_verification(
            conn,
            candidate_id=candidate_id,
            fact_id=fid,
            entity_type="candidate_fact",
            entity_id=fid,
            previous_status=prev,
            new_status="MISSING",
            verification_method="source_deleted",
            reason=reason,
            changed_by=user_id,
        )
        invalidated.append(fid)
    return invalidated


class CandidateIdentityService:
    """Resolves authenticated user_id <-> immutable unified candidate_id (1:1)."""

    def __init__(self, repo: CandidateRepository | None = None) -> None:
        self.repo = repo or CandidateRepository()

    def get_or_create_profile(self, user_id: str, *, defaults: dict[str, Any] | None = None) -> dict[str, Any]:
        uid = _require_user_id(user_id)
        with self.repo.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM candidate_profile WHERE user_id = ?",
                (uid,),
            ).fetchone()
            if row:
                return dict(row)

            d = defaults or {}
            first = normalize_text(d.get("first_name"))
            middle = normalize_text(d.get("middle_name"))
            last = normalize_text(d.get("last_name"))
            full = normalize_text(d.get("full_name")) or normalize_text(" ".join(p for p in (first, middle, last) if p))
            display = normalize_text(d.get("display_name")) or full
            now = now_iso()
            cid = _new_id("cand")
            conn.execute(
                """
                INSERT INTO candidate_profile (
                    candidate_id, user_id, first_name, middle_name, last_name, full_name,
                    display_name, profile_status, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'INCOMPLETE', ?, ?)
                """,
                (cid, uid, first, middle, last, full, display, now, now),
            )
            created = conn.execute("SELECT * FROM candidate_profile WHERE candidate_id = ?", (cid,)).fetchone()
            return dict(created)

    def get_candidate_id(self, user_id: str, *, auto_create: bool = False) -> str | None:
        uid = _require_user_id(user_id)
        row = self.repo.fetch_one("SELECT candidate_id FROM candidate_profile WHERE user_id = ?", (uid,))
        if row:
            return str(row["candidate_id"])
        if auto_create:
            return str(self.get_or_create_profile(uid)["candidate_id"])
        return None

    def require_candidate_id(self, user_id: str) -> str:
        cid = self.get_candidate_id(user_id, auto_create=False)
        if not cid:
            raise CandidateNotFoundError("Candidate profile not found for authenticated user")
        return cid

    def assert_record_ownership(self, conn: sqlite3.Connection, table: str, id_col: str, record_id: str, candidate_id: str) -> dict[str, Any]:
        row = conn.execute(f"SELECT * FROM [{table}] WHERE [{id_col}] = ?", (record_id,)).fetchone()
        if not row:
            raise CandidateNotFoundError(f"{table} record not found")
        owner_cid = row["candidate_id"]
        if owner_cid != candidate_id:
            raise CandidateOwnershipError(f"Access denied to {table} record owned by another candidate")
        return dict(row)


class CandidateVerificationService:
    """Controlled provenance & verification status transitions."""

    def __init__(self, repo: CandidateRepository | None = None, identity: CandidateIdentityService | None = None) -> None:
        self.repo = repo or CandidateRepository()
        self.identity = identity or CandidateIdentityService(self.repo)

    def record_provenance(
        self,
        user_id: str,
        *,
        source_type: str,
        source_reference: str = "",
        extraction_method: str = "direct_entry",
    ) -> dict[str, Any]:
        cid = self.identity.require_candidate_id(user_id)
        with self.repo.transaction() as conn:
            prov_id = _record_provenance(
                conn,
                candidate_id=cid,
                source_type=source_type,
                source_reference=source_reference,
                extraction_method=extraction_method,
            )
            row = conn.execute("SELECT * FROM fact_provenance WHERE provenance_id = ?", (prov_id,)).fetchone()
            return dict(row)

    def transition_fact_status(
        self,
        user_id: str,
        *,
        fact_id: str,
        new_status: str,
        verification_method: str = "candidate_confirmation",
        reason: str = "",
    ) -> dict[str, Any]:
        uid = _require_user_id(user_id)
        cid = self.identity.require_candidate_id(uid)
        status = new_status.strip().upper()
        if status not in VERIFICATION_STATUS_SET:
            raise CandidateValidationError(f"Invalid verification_status: '{new_status}'")
        with self.repo.transaction() as conn:
            row = self.identity.assert_record_ownership(conn, "candidate_facts", "fact_id", fact_id, cid)
            prev = row.get("verification_status") or "UNVERIFIED"
            verified_flag = 1 if status == "VERIFIED" else 0
            conflict_flag = "open" if status == "CONFLICTED" else ""
            now = now_iso()
            conn.execute(
                """
                UPDATE candidate_facts
                SET verification_status = ?, verified = ?, conflict_status = ?, updated_at = ?
                WHERE fact_id = ? AND candidate_id = ?
                """,
                (status, verified_flag, conflict_flag, now, fact_id, cid),
            )
            _log_verification(
                conn,
                candidate_id=cid,
                fact_id=fact_id,
                entity_type="candidate_fact",
                entity_id=fact_id,
                previous_status=prev,
                new_status=status,
                verification_method=verification_method,
                reason=reason,
                changed_by=uid,
            )
            updated = conn.execute("SELECT * FROM candidate_facts WHERE fact_id = ?", (fact_id,)).fetchone()
            return dict(updated)

    def list_history(self, user_id: str, *, entity_type: str = "", entity_id: str = "") -> list[dict[str, Any]]:
        cid = self.identity.require_candidate_id(user_id)
        if entity_type and entity_id:
            return self.repo.fetch_all(
                "SELECT * FROM verification_history WHERE candidate_id = ? AND entity_type = ? AND entity_id = ? ORDER BY changed_at DESC",
                (cid, entity_type, entity_id),
            )
        return self.repo.fetch_all(
            "SELECT * FROM verification_history WHERE candidate_id = ? ORDER BY changed_at DESC",
            (cid,),
        )


class CandidateProfileService:
    """Unified profile, contacts, addresses, passport, visa, and explicit work authorization."""

    def __init__(self, repo: CandidateRepository | None = None, identity: CandidateIdentityService | None = None) -> None:
        self.repo = repo or CandidateRepository()
        self.identity = identity or CandidateIdentityService(self.repo)

    def get_unified_profile(self, user_id: str) -> dict[str, Any]:
        uid = _require_user_id(user_id)
        profile = self.identity.get_or_create_profile(uid)
        cid = profile["candidate_id"]
        contacts = self.repo.fetch_all("SELECT * FROM candidate_contacts WHERE candidate_id = ? ORDER BY is_primary DESC, contact_type", (cid,))
        addresses = self.repo.fetch_all("SELECT * FROM candidate_addresses WHERE candidate_id = ? ORDER BY is_primary DESC, address_type", (cid,))
        # Never return encrypted passport ciphertext in profile summary
        passports = self.repo.fetch_all(
            "SELECT passport_id, candidate_id, has_passport, holder_name, passport_number_masked, issuing_country, issue_date, expiry_date, verification_status, provenance_id, created_at, updated_at FROM candidate_passports WHERE candidate_id = ?",
            (cid,),
        )
        visas = self.repo.fetch_all("SELECT * FROM candidate_visas WHERE candidate_id = ?", (cid,))
        work_auths = self.repo.fetch_all("SELECT * FROM candidate_work_authorizations WHERE candidate_id = ? ORDER BY country", (cid,))
        return {
            "profile": profile,
            "contacts": contacts,
            "addresses": addresses,
            "passports": passports,
            "visas": visas,
            "work_authorizations": work_auths,
        }

    def update_profile(self, user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        uid = _require_user_id(user_id)
        profile = self.identity.get_or_create_profile(uid)
        cid = profile["candidate_id"]

        allowed = {}
        for k in ("first_name", "middle_name", "last_name", "full_name", "display_name", "preferred_name", "father_name", "primary_nationality"):
            if k in payload and payload[k] is not None:
                allowed[k] = normalize_text(str(payload[k]))

        if "date_of_birth" in payload and payload["date_of_birth"] is not None:
            dres = normalize_date(str(payload["date_of_birth"]), allow_partial=False)
            if not dres.valid:
                raise CandidateValidationError(dres.error)
            allowed["date_of_birth"] = dres.normalized_value or ""

        if "profile_status" in payload and payload["profile_status"] is not None:
            ps = str(payload["profile_status"]).strip().upper()
            if ps not in PROFILE_STATUSES:
                raise CandidateValidationError(f"Invalid profile_status: '{ps}'")
            allowed["profile_status"] = ps

        if "email" in payload and payload["email"] is not None and str(payload["email"]).strip():
            eres = normalize_email(str(payload["email"]))
            if not eres.valid:
                raise CandidateValidationError(eres.error)
            allowed["email"] = eres.normalized_value

        if "phone_number" in payload and payload["phone_number"] is not None and str(payload["phone_number"]).strip():
            pres = normalize_phone(str(payload["phone_number"]), default_country_code=str(payload.get("phone_country_code") or ""))
            if not pres.valid:
                raise CandidateValidationError(pres.error)
            allowed["phone_number"] = pres.normalized_value
            if "phone_country_code" in payload:
                allowed["phone_country_code"] = normalize_text(str(payload.get("phone_country_code") or ""))

        if not allowed:
            return profile

        if "first_name" in allowed or "last_name" in allowed or "middle_name" in allowed:
            f = allowed.get("first_name", profile.get("first_name") or "")
            m = allowed.get("middle_name", profile.get("middle_name") or "")
            l = allowed.get("last_name", profile.get("last_name") or "")
            if "full_name" not in allowed:
                allowed["full_name"] = normalize_text(" ".join(p for p in (f, m, l) if p))
            if "display_name" not in allowed and not profile.get("display_name"):
                allowed["display_name"] = allowed["full_name"]

        allowed["updated_at"] = now_iso()
        sets = ", ".join(f"{k} = ?" for k in allowed)
        with self.repo.transaction() as conn:
            conn.execute(f"UPDATE candidate_profile SET {sets} WHERE candidate_id = ? AND user_id = ?", (*allowed.values(), cid, uid))
            row = conn.execute("SELECT * FROM candidate_profile WHERE candidate_id = ?", (cid,)).fetchone()
            return dict(row)

    def add_contact(
        self,
        user_id: str,
        *,
        contact_type: str,
        contact_value: str,
        is_primary: bool = False,
        country_code: str = "",
        source_type: str = "candidate_input",
    ) -> dict[str, Any]:
        cid = self.identity.get_or_create_profile(user_id)["candidate_id"]
        ctype = (contact_type or "").strip().lower()
        if ctype not in CONTACT_TYPES:
            raise CandidateValidationError(f"Invalid contact_type: '{contact_type}'")
        original = (contact_value or "").strip()
        if ctype in ("email", "alt_email"):
            res = normalize_email(original)
            if not res.valid:
                raise CandidateValidationError(res.error)
            val = res.normalized_value or ""
        elif ctype in ("phone", "alt_phone"):
            res = normalize_phone(original, default_country_code=country_code)
            if not res.valid:
                raise CandidateValidationError(res.error)
            val = res.normalized_value or ""
        else:
            if not original:
                raise CandidateValidationError("contact_value is required")
            val = original

        now = now_iso()
        contact_id = _new_id("cnt")
        with self.repo.transaction() as conn:
            if is_primary:
                conn.execute("UPDATE candidate_contacts SET is_primary = 0 WHERE candidate_id = ? AND contact_type = ?", (cid, ctype))
            prov_id = _record_provenance(conn, candidate_id=cid, source_type=source_type)
            conn.execute(
                """
                INSERT INTO candidate_contacts (
                    contact_id, candidate_id, contact_type, contact_value, original_value,
                    is_primary, verification_status, provenance_id, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 'UNVERIFIED', ?, ?, ?)
                ON CONFLICT(candidate_id, contact_type, contact_value) DO UPDATE SET
                    is_primary = excluded.is_primary,
                    updated_at = excluded.updated_at
                """,
                (contact_id, cid, ctype, val, original, 1 if is_primary else 0, prov_id, now, now),
            )
            row = conn.execute(
                "SELECT * FROM candidate_contacts WHERE candidate_id = ? AND contact_type = ? AND contact_value = ?",
                (cid, ctype, val),
            ).fetchone()
            return dict(row)

    def list_contacts(self, user_id: str) -> list[dict[str, Any]]:
        cid = self.identity.require_candidate_id(user_id)
        return self.repo.fetch_all("SELECT * FROM candidate_contacts WHERE candidate_id = ? ORDER BY is_primary DESC, contact_type", (cid,))

    def add_address(
        self,
        user_id: str,
        *,
        address_type: str = "current",
        address_line_1: str = "",
        address_line_2: str = "",
        city: str = "",
        state: str = "",
        postal_code: str = "",
        country: str = "",
        is_current: bool = True,
        is_primary: bool = False,
        source_type: str = "candidate_input",
    ) -> dict[str, Any]:
        cid = self.identity.get_or_create_profile(user_id)["candidate_id"]
        atype = (address_type or "current").strip().lower()
        if atype not in ADDRESS_TYPES:
            raise CandidateValidationError(f"Invalid address_type: '{address_type}'")
        c_norm = ""
        if country.strip():
            cres = normalize_country(country)
            c_norm = cres.normalized_value or country.strip()
        aid = _new_id("addr")
        now = now_iso()
        with self.repo.transaction() as conn:
            if is_primary:
                conn.execute("UPDATE candidate_addresses SET is_primary = 0 WHERE candidate_id = ?", (cid,))
            prov_id = _record_provenance(conn, candidate_id=cid, source_type=source_type)
            conn.execute(
                """
                INSERT INTO candidate_addresses (
                    address_id, candidate_id, address_type, address_line_1, address_line_2,
                    city, state, country, postal_code, is_primary, is_current,
                    verification_status, provenance_id, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'UNVERIFIED', ?, ?)
                """,
                (
                    aid, cid, atype, normalize_text(address_line_1), normalize_text(address_line_2),
                    normalize_text(city), normalize_text(state), c_norm, normalize_text(postal_code),
                    1 if is_primary else 0, 1 if is_current else 0, prov_id, now,
                ),
            )
            return dict(conn.execute("SELECT * FROM candidate_addresses WHERE address_id = ?", (aid,)).fetchone())

    def list_addresses(self, user_id: str) -> list[dict[str, Any]]:
        cid = self.identity.require_candidate_id(user_id)
        return self.repo.fetch_all("SELECT * FROM candidate_addresses WHERE candidate_id = ? ORDER BY is_primary DESC, address_type", (cid,))

    def upsert_primary_address(
        self,
        user_id: str,
        *,
        address_type: str = "current",
        address_line_1: str = "",
        address_line_2: str = "",
        city: str = "",
        state: str = "",
        postal_code: str = "",
        country: str = "",
        is_current: bool = True,
        source_type: str = "candidate_input",
    ) -> dict[str, Any]:
        cid = self.identity.get_or_create_profile(user_id)["candidate_id"]
        atype = (address_type or "current").strip().lower()
        if atype not in ADDRESS_TYPES:
            raise CandidateValidationError(f"Invalid address_type: '{address_type}'")
        c_norm = ""
        if country.strip():
            cres = normalize_country(country)
            c_norm = cres.normalized_value or country.strip()
        now = now_iso()
        with self.repo.transaction() as conn:
            existing = conn.execute(
                "SELECT address_id FROM candidate_addresses WHERE candidate_id = ? AND is_primary = 1 ORDER BY updated_at DESC LIMIT 1",
                (cid,),
            ).fetchone()
            if existing:
                aid = existing["address_id"]
                conn.execute(
                    """
                    UPDATE candidate_addresses
                    SET address_type = ?, address_line_1 = ?, address_line_2 = ?,
                        city = ?, state = ?, country = ?, postal_code = ?,
                        is_primary = 1, is_current = ?, updated_at = ?
                    WHERE address_id = ? AND candidate_id = ?
                    """,
                    (
                        atype, normalize_text(address_line_1), normalize_text(address_line_2),
                        normalize_text(city), normalize_text(state), c_norm, normalize_text(postal_code),
                        1 if is_current else 0, now, aid, cid,
                    ),
                )
                return dict(conn.execute("SELECT * FROM candidate_addresses WHERE address_id = ?", (aid,)).fetchone())
        return self.add_address(
            user_id,
            address_type=atype,
            address_line_1=address_line_1,
            address_line_2=address_line_2,
            city=city,
            state=state,
            postal_code=postal_code,
            country=country,
            is_current=is_current,
            is_primary=True,
            source_type=source_type,
        )

    def upsert_passport(
        self,
        user_id: str,
        *,
        has_passport: bool,
        holder_name: str = "",
        passport_number: str = "",
        issuing_country: str = "",
        issue_date: str = "",
        expiry_date: str = "",
        source_type: str = "candidate_input",
    ) -> dict[str, Any]:
        cid = self.identity.get_or_create_profile(user_id)["candidate_id"]
        i_res, e_res, err = validate_date_range(issue_date, expiry_date)
        if err:
            raise CandidateValidationError(err)
        c_norm = normalize_country(issuing_country).normalized_value if issuing_country.strip() else ""
        masked = mask_sensitive(passport_number, visible_tail=4) if passport_number else ""
        encrypted = encrypt_sensitive(passport_number) if passport_number else ""
        pid = _new_id("pass")
        now = now_iso()
        with self.repo.transaction() as conn:
            prov_id = _record_provenance(conn, candidate_id=cid, source_type=source_type)
            conn.execute(
                """
                INSERT INTO candidate_passports (
                    passport_id, candidate_id, has_passport, holder_name, passport_number_masked,
                    passport_number_encrypted, issuing_country, issue_date, expiry_date,
                    verification_status, provenance_id, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'UNVERIFIED', ?, ?, ?)
                """,
                (
                    pid, cid, 1 if has_passport else 0, normalize_text(holder_name),
                    masked, encrypted, c_norm or "", i_res.normalized_value or "", e_res.normalized_value or "",
                    prov_id, now, now,
                ),
            )
            row = conn.execute(
                "SELECT passport_id, candidate_id, has_passport, holder_name, passport_number_masked, issuing_country, issue_date, expiry_date, verification_status, provenance_id, created_at, updated_at FROM candidate_passports WHERE passport_id = ?",
                (pid,),
            ).fetchone()
            return dict(row)

    def add_visa(
        self,
        user_id: str,
        *,
        has_visa: bool,
        visa_country: str = "",
        visa_type: str = "",
        visa_status: str = "",
        issue_date: str = "",
        expiry_date: str = "",
        source_type: str = "candidate_input",
    ) -> dict[str, Any]:
        cid = self.identity.get_or_create_profile(user_id)["candidate_id"]
        i_res, e_res, err = validate_date_range(issue_date, expiry_date)
        if err:
            raise CandidateValidationError(err)
        c_norm = normalize_country(visa_country).normalized_value if visa_country.strip() else ""
        vid = _new_id("visa")
        now = now_iso()
        with self.repo.transaction() as conn:
            prov_id = _record_provenance(conn, candidate_id=cid, source_type=source_type)
            conn.execute(
                """
                INSERT INTO candidate_visas (
                    visa_id, candidate_id, has_visa, visa_country, visa_type, visa_status,
                    issue_date, expiry_date, verification_status, provenance_id, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'UNVERIFIED', ?, ?, ?)
                """,
                (
                    vid, cid, 1 if has_visa else 0, c_norm or "", normalize_text(visa_type),
                    normalize_text(visa_status), i_res.normalized_value or "", e_res.normalized_value or "",
                    prov_id, now, now,
                ),
            )
            return dict(conn.execute("SELECT * FROM candidate_visas WHERE visa_id = ?", (vid,)).fetchone())

    def list_passports(self, user_id: str) -> list[dict[str, Any]]:
        cid = self.identity.require_candidate_id(user_id)
        return self.repo.fetch_all(
            "SELECT passport_id, candidate_id, has_passport, holder_name, passport_number_masked, issuing_country, issue_date, expiry_date, verification_status, provenance_id, created_at, updated_at FROM candidate_passports WHERE candidate_id = ?",
            (cid,),
        )

    def get_passport(self, user_id: str, passport_id: str) -> dict[str, Any]:
        cid = self.identity.require_candidate_id(user_id)
        with self.repo.transaction() as conn:
            row = self.identity.assert_record_ownership(conn, "candidate_passports", "passport_id", passport_id, cid)
            row.pop("passport_number_encrypted", None)
            return row

    def delete_passport(self, user_id: str, passport_id: str) -> bool:
        cid = self.identity.require_candidate_id(user_id)
        with self.repo.transaction() as conn:
            self.identity.assert_record_ownership(conn, "candidate_passports", "passport_id", passport_id, cid)
            conn.execute("DELETE FROM candidate_passports WHERE passport_id = ? AND candidate_id = ?", (passport_id, cid))
            return True

    def list_visas(self, user_id: str) -> list[dict[str, Any]]:
        cid = self.identity.require_candidate_id(user_id)
        return self.repo.fetch_all("SELECT * FROM candidate_visas WHERE candidate_id = ?", (cid,))

    def get_visa(self, user_id: str, visa_id: str) -> dict[str, Any]:
        cid = self.identity.require_candidate_id(user_id)
        with self.repo.transaction() as conn:
            return self.identity.assert_record_ownership(conn, "candidate_visas", "visa_id", visa_id, cid)

    def delete_visa(self, user_id: str, visa_id: str) -> bool:
        cid = self.identity.require_candidate_id(user_id)
        with self.repo.transaction() as conn:
            self.identity.assert_record_ownership(conn, "candidate_visas", "visa_id", visa_id, cid)
            conn.execute("DELETE FROM candidate_visas WHERE visa_id = ? AND candidate_id = ?", (visa_id, cid))
            return True

    def upsert_work_authorization(
        self,
        user_id: str,
        *,
        country: str,
        authorization_status: str,
        requires_sponsorship: bool | None = None,
        valid_from: str = "",
        valid_until: str = "",
        evidence_note: str = "",
        source_type: str = "candidate_input",
    ) -> dict[str, Any]:
        """Explicitly store country work authorization. NEVER inferred from nationality, passport, or visa."""
        cid = self.identity.get_or_create_profile(user_id)["candidate_id"]
        cres = normalize_country(country)
        if not cres.valid or not cres.normalized_value:
            raise CandidateValidationError("Valid country is required for work authorization")
        status = normalize_text(authorization_status)
        if not status:
            raise CandidateValidationError("authorization_status is required")
        vf_res, vu_res, err = validate_date_range(valid_from, valid_until)
        if err:
            raise CandidateValidationError(err)
        aid = _new_id("wauth")
        now = now_iso()
        spon = None if requires_sponsorship is None else (1 if requires_sponsorship else 0)
        with self.repo.transaction() as conn:
            prov_id = _record_provenance(conn, candidate_id=cid, source_type=source_type)
            conn.execute(
                """
                INSERT INTO candidate_work_authorizations (
                    auth_id, candidate_id, country, authorization_status, requires_sponsorship,
                    valid_from, valid_until, evidence_note, verification_status, provenance_id, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'UNVERIFIED', ?, ?, ?)
                ON CONFLICT(candidate_id, country) DO UPDATE SET
                    authorization_status = excluded.authorization_status,
                    requires_sponsorship = excluded.requires_sponsorship,
                    valid_from = excluded.valid_from,
                    valid_until = excluded.valid_until,
                    evidence_note = excluded.evidence_note,
                    updated_at = excluded.updated_at
                """,
                (
                    aid, cid, cres.normalized_value, status, spon,
                    vf_res.normalized_value or "", vu_res.normalized_value or "",
                    normalize_text(evidence_note), prov_id, now, now,
                ),
            )
            return dict(
                conn.execute(
                    "SELECT * FROM candidate_work_authorizations WHERE candidate_id = ? AND country = ?",
                    (cid, cres.normalized_value),
                ).fetchone()
            )

    def get_work_authorization_for_country(self, user_id: str, country: str) -> dict[str, Any]:
        """Return explicit authorization or MISSING — never infers from nationality/passport/visa."""
        cid = self.identity.require_candidate_id(user_id)
        cres = normalize_country(country)
        target = cres.normalized_value or country
        row = self.repo.fetch_one(
            "SELECT * FROM candidate_work_authorizations WHERE candidate_id = ? AND country = ?",
            (cid, target),
        )
        if not row:
            return {
                "country": target,
                "authorization_status": None,
                "requires_sponsorship": None,
                "verification_status": "MISSING",
                "inferred": False,
            }
        return row


class CandidateEducationService:
    """Education CRUD keeping qualification, degree, specialization, and institution separate."""

    def __init__(self, repo: CandidateRepository | None = None, identity: CandidateIdentityService | None = None) -> None:
        self.repo = repo or CandidateRepository()
        self.identity = identity or CandidateIdentityService(self.repo)

    def add_education(
        self,
        user_id: str,
        *,
        qualification: str = "",
        degree: str = "",
        specialization: str = "",
        institution: str = "",
        country: str = "",
        start_date: str = "",
        end_date: str = "",
        completion_status: str = "",
        grade_type: str = "",
        grade_value: str = "",
        source_type: str = "candidate_input",
    ) -> dict[str, Any]:
        uid = _require_user_id(user_id)
        cid = self.identity.get_or_create_profile(uid)["candidate_id"]
        if not normalize_text(degree) and not normalize_text(qualification):
            raise CandidateValidationError("At least qualification or degree is required")
        if not normalize_text(institution):
            raise CandidateValidationError("institution is required")
        s_res, e_res, err = validate_date_range(start_date, end_date)
        if err:
            raise CandidateValidationError(err)
        g_res = validate_grade(grade_type, grade_value)
        if not g_res.valid:
            raise CandidateValidationError(g_res.error)
        c_norm = normalize_country(country).normalized_value if country.strip() else ""
        rid = _new_id("edu")
        now = now_iso()
        qual_t = normalize_text(qualification)
        deg_t = normalize_text(degree) or qual_t
        spec_t = normalize_text(specialization)
        inst_t = normalize_text(institution)
        with self.repo.transaction() as conn:
            prov_id = _record_provenance(conn, candidate_id=cid, source_type=source_type)
            conn.execute(
                """
                INSERT INTO education_records (
                    record_id, user_id, candidate_id,
                    course, branch, university, college, degree_level, gpa,
                    qualification, degree, specialization, country, start_date, end_date,
                    completion_status, grade_type, grade_value,
                    verified, source, verification_status, provenance_id, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, 'UNVERIFIED', ?, ?)
                """,
                (
                    rid, uid, cid,
                    deg_t, spec_t, inst_t, inst_t, qual_t, g_res.original_value,
                    qual_t, deg_t, spec_t, c_norm or "", s_res.normalized_value or "", e_res.normalized_value or "",
                    normalize_text(completion_status), g_res.metadata.get("grade_type", ""), g_res.normalized_value or "",
                    source_type, prov_id, now,
                ),
            )
            return dict(conn.execute("SELECT * FROM education_records WHERE record_id = ?", (rid,)).fetchone())

    def list_education(self, user_id: str) -> list[dict[str, Any]]:
        cid = self.identity.require_candidate_id(user_id)
        return self.repo.fetch_all("SELECT * FROM education_records WHERE candidate_id = ? ORDER BY end_date DESC, id DESC", (cid,))

    def get_education(self, user_id: str, record_id: str) -> dict[str, Any]:
        cid = self.identity.require_candidate_id(user_id)
        with self.repo.transaction() as conn:
            return self.identity.assert_record_ownership(conn, "education_records", "record_id", record_id, cid)

    def update_education(self, user_id: str, record_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Update an education record and refresh any synced canonical facts (invalidating stale representations)."""
        uid = _require_user_id(user_id)
        cid = self.identity.require_candidate_id(uid)
        with self.repo.transaction() as conn:
            existing = self.identity.assert_record_ownership(conn, "education_records", "record_id", record_id, cid)
            qual = normalize_text(payload["qualification"]) if "qualification" in payload and payload["qualification"] is not None else (existing.get("qualification") or "")
            deg = normalize_text(payload["degree"]) if "degree" in payload and payload["degree"] is not None else (existing.get("degree") or "")
            spec = normalize_text(payload["specialization"]) if "specialization" in payload and payload["specialization"] is not None else (existing.get("specialization") or "")
            inst = normalize_text(payload["institution"]) if "institution" in payload and payload["institution"] is not None else (existing.get("university") or "")
            if not deg and not qual:
                raise CandidateValidationError("At least qualification or degree is required")
            if not inst:
                raise CandidateValidationError("institution is required")
            start_raw = payload.get("start_date", existing.get("start_date") or "")
            end_raw = payload.get("end_date", existing.get("end_date") or "")
            s_res, e_res, err = validate_date_range(start_raw, end_raw)
            if err:
                raise CandidateValidationError(err)
            gt = payload.get("grade_type", existing.get("grade_type") or "")
            gv = payload.get("grade_value", existing.get("grade_value") or "")
            g_res = validate_grade(gt, gv)
            if not g_res.valid:
                raise CandidateValidationError(g_res.error)
            country_raw = payload.get("country", existing.get("country") or "")
            c_norm = normalize_country(country_raw).normalized_value if str(country_raw).strip() else ""
            comp = normalize_text(payload["completion_status"]) if "completion_status" in payload and payload["completion_status"] is not None else (existing.get("completion_status") or "")
            prov_id = _record_provenance(conn, candidate_id=cid, source_type="candidate_input", source_reference=record_id, extraction_method="record_update")
            conn.execute(
                """
                UPDATE education_records
                SET course = ?, branch = ?, university = ?, college = ?, degree_level = ?, gpa = ?,
                    qualification = ?, degree = ?, specialization = ?, country = ?, start_date = ?, end_date = ?,
                    completion_status = ?, grade_type = ?, grade_value = ?, provenance_id = ?, updated_at = ?
                WHERE record_id = ? AND candidate_id = ?
                """,
                (
                    deg, spec, inst, inst, qual, g_res.original_value,
                    qual, deg, spec, c_norm or "", s_res.normalized_value or "", e_res.normalized_value or "",
                    comp, g_res.metadata.get("grade_type", ""), g_res.normalized_value or "",
                    prov_id, now_iso(), record_id, cid,
                ),
            )
            has_synced = conn.execute(
                "SELECT 1 FROM candidate_facts WHERE candidate_id = ? AND source_entity_type = 'education' AND source_entity_id = ?",
                (cid, record_id),
            ).fetchone() is not None
            updated = dict(conn.execute("SELECT * FROM education_records WHERE record_id = ?", (record_id,)).fetchone())
        if has_synced:
            CandidateFactService(self.repo, self.identity).sync_education_facts(uid, record_id)
        return updated

    def delete_education(self, user_id: str, record_id: str) -> bool:
        uid = _require_user_id(user_id)
        cid = self.identity.require_candidate_id(uid)
        with self.repo.transaction() as conn:
            self.identity.assert_record_ownership(conn, "education_records", "record_id", record_id, cid)
            _invalidate_facts_for_source(
                conn,
                candidate_id=cid,
                user_id=uid,
                source_entity_type="education",
                source_entity_id=record_id,
                reason=f"Source education record {record_id} deleted",
            )
            conn.execute("DELETE FROM education_records WHERE record_id = ? AND candidate_id = ?", (record_id, cid))
            return True


class CandidateEmploymentService:
    """Employment & linked project records with overlap-safe experience calculation."""

    def __init__(self, repo: CandidateRepository | None = None, identity: CandidateIdentityService | None = None) -> None:
        self.repo = repo or CandidateRepository()
        self.identity = identity or CandidateIdentityService(self.repo)

    def add_employment(
        self,
        user_id: str,
        *,
        employer_name: str,
        job_title: str,
        employment_type: str = "",
        start_date: str = "",
        end_date: str = "",
        is_current: bool = False,
        location: str = "",
        description: str = "",
        source_type: str = "candidate_input",
    ) -> dict[str, Any]:
        uid = _require_user_id(user_id)
        cid = self.identity.get_or_create_profile(uid)["candidate_id"]
        emp_name = normalize_text(employer_name)
        title = normalize_text(job_title)
        if not emp_name or not title:
            raise CandidateValidationError("employer_name and job_title are required")
        s_res, e_res, err = validate_date_range(start_date, end_date, is_current=is_current)
        if err:
            raise CandidateValidationError(err)
        rid = _new_id("emp")
        now = now_iso()
        with self.repo.transaction() as conn:
            prov_id = _record_provenance(conn, candidate_id=cid, source_type=source_type)
            conn.execute(
                """
                INSERT INTO employment_records (
                    record_id, user_id, candidate_id, company, job_title, designation,
                    employment_type, currently_working, start_date, end_date,
                    location, role_description, verified, source, verification_status, provenance_id, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, 'UNVERIFIED', ?, ?)
                """,
                (
                    rid, uid, cid, emp_name, title, title,
                    normalize_text(employment_type), 1 if is_current else 0,
                    s_res.normalized_value or "", "" if is_current else (e_res.normalized_value or ""),
                    normalize_text(location), normalize_text(description),
                    source_type, prov_id, now,
                ),
            )
            return dict(conn.execute("SELECT * FROM employment_records WHERE record_id = ?", (rid,)).fetchone())

    def list_employment(self, user_id: str) -> list[dict[str, Any]]:
        cid = self.identity.require_candidate_id(user_id)
        records = self.repo.fetch_all("SELECT * FROM employment_records WHERE candidate_id = ? ORDER BY currently_working DESC, start_date DESC", (cid,))
        projects = self.repo.fetch_all("SELECT * FROM employment_projects WHERE candidate_id = ? ORDER BY start_date DESC", (cid,))
        by_emp: dict[str, list[dict[str, Any]]] = {}
        for p in projects:
            eid = p.get("employment_id") or ""
            p_out = dict(p)
            try:
                p_out["technologies"] = json.loads(p.get("technologies_json") or "[]")
            except Exception:
                p_out["technologies"] = []
            by_emp.setdefault(eid, []).append(p_out)
        for rec in records:
            rec["projects"] = by_emp.get(rec["record_id"], [])
        return records

    def add_project(
        self,
        user_id: str,
        *,
        project_name: str,
        employment_id: str | None = None,
        client_name: str = "",
        project_role: str = "",
        project_description: str = "",
        technologies: list[str] | None = None,
        start_date: str = "",
        end_date: str = "",
        source_type: str = "candidate_input",
    ) -> dict[str, Any]:
        cid = self.identity.require_candidate_id(user_id)
        pname = normalize_text(project_name)
        if not pname:
            raise CandidateValidationError("project_name is required")
        s_res, e_res, err = validate_date_range(start_date, end_date)
        if err:
            raise CandidateValidationError(err)
        pid = _new_id("prj")
        now = now_iso()
        tech_list = [normalize_text(t) for t in (technologies or []) if normalize_text(t)]
        with self.repo.transaction() as conn:
            if employment_id:
                self.identity.assert_record_ownership(conn, "employment_records", "record_id", employment_id, cid)
            prov_id = _record_provenance(conn, candidate_id=cid, source_type=source_type)
            conn.execute(
                """
                INSERT INTO employment_projects (
                    project_id, candidate_id, employment_id, project_name, client_name,
                    project_role, project_description, technologies_json,
                    start_date, end_date, verification_status, provenance_id, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'UNVERIFIED', ?, ?, ?)
                """,
                (
                    pid, cid, employment_id, pname, normalize_text(client_name),
                    normalize_text(project_role), normalize_text(project_description),
                    json.dumps(tech_list), s_res.normalized_value or "", e_res.normalized_value or "",
                    prov_id, now, now,
                ),
            )
            row = dict(conn.execute("SELECT * FROM employment_projects WHERE project_id = ?", (pid,)).fetchone())
            row["technologies"] = tech_list
            return row

    def list_projects(self, user_id: str, *, employment_id: str | None = None) -> list[dict[str, Any]]:
        cid = self.identity.require_candidate_id(user_id)
        if employment_id:
            with self.repo.transaction() as conn:
                self.identity.assert_record_ownership(conn, "employment_records", "record_id", employment_id, cid)
            rows = self.repo.fetch_all(
                "SELECT * FROM employment_projects WHERE candidate_id = ? AND employment_id = ? ORDER BY start_date DESC",
                (cid, employment_id),
            )
        else:
            rows = self.repo.fetch_all("SELECT * FROM employment_projects WHERE candidate_id = ? ORDER BY start_date DESC", (cid,))
        for r in rows:
            try:
                r["technologies"] = json.loads(r.get("technologies_json") or "[]")
            except Exception:
                r["technologies"] = []
        return rows

    def update_employment(self, user_id: str, record_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Update an employment record and refresh any synced canonical facts (invalidating stale representations)."""
        uid = _require_user_id(user_id)
        cid = self.identity.require_candidate_id(uid)
        with self.repo.transaction() as conn:
            existing = self.identity.assert_record_ownership(conn, "employment_records", "record_id", record_id, cid)
            emp_name = normalize_text(payload["employer_name"]) if "employer_name" in payload and payload["employer_name"] is not None else (existing.get("company") or "")
            title = normalize_text(payload["job_title"]) if "job_title" in payload and payload["job_title"] is not None else (existing.get("job_title") or "")
            if not emp_name or not title:
                raise CandidateValidationError("employer_name and job_title are required")
            is_curr = bool(payload["is_current"]) if "is_current" in payload and payload["is_current"] is not None else bool(existing.get("currently_working"))
            start_raw = payload.get("start_date", existing.get("start_date") or "")
            end_raw = "" if is_curr else payload.get("end_date", existing.get("end_date") or "")
            s_res, e_res, err = validate_date_range(start_raw, end_raw, is_current=is_curr)
            if err:
                raise CandidateValidationError(err)
            emp_type = normalize_text(payload["employment_type"]) if "employment_type" in payload and payload["employment_type"] is not None else (existing.get("employment_type") or "")
            loc = normalize_text(payload["location"]) if "location" in payload and payload["location"] is not None else (existing.get("location") or "")
            desc = normalize_text(payload["description"]) if "description" in payload and payload["description"] is not None else (existing.get("role_description") or "")
            prov_id = _record_provenance(conn, candidate_id=cid, source_type="candidate_input", source_reference=record_id, extraction_method="record_update")
            conn.execute(
                """
                UPDATE employment_records
                SET company = ?, job_title = ?, designation = ?, employment_type = ?,
                    currently_working = ?, start_date = ?, end_date = ?,
                    location = ?, role_description = ?, provenance_id = ?, updated_at = ?
                WHERE record_id = ? AND candidate_id = ?
                """,
                (
                    emp_name, title, title, emp_type,
                    1 if is_curr else 0, s_res.normalized_value or "", "" if is_curr else (e_res.normalized_value or ""),
                    loc, desc, prov_id, now_iso(), record_id, cid,
                ),
            )
            has_synced = conn.execute(
                "SELECT 1 FROM candidate_facts WHERE candidate_id = ? AND source_entity_type = 'employment' AND source_entity_id = ?",
                (cid, record_id),
            ).fetchone() is not None
            updated = dict(conn.execute("SELECT * FROM employment_records WHERE record_id = ?", (record_id,)).fetchone())
        if has_synced:
            CandidateFactService(self.repo, self.identity).sync_employment_facts(uid, record_id)
        return updated

    def delete_employment(self, user_id: str, record_id: str) -> bool:
        """Delete employment record; invalidate linked canonical facts & stale reps; keep projects (ON DELETE SET NULL)."""
        uid = _require_user_id(user_id)
        cid = self.identity.require_candidate_id(uid)
        with self.repo.transaction() as conn:
            self.identity.assert_record_ownership(conn, "employment_records", "record_id", record_id, cid)
            _invalidate_facts_for_source(
                conn,
                candidate_id=cid,
                user_id=uid,
                source_entity_type="employment",
                source_entity_id=record_id,
                reason=f"Source employment record {record_id} deleted",
            )
            conn.execute("DELETE FROM employment_records WHERE record_id = ? AND candidate_id = ?", (record_id, cid))
            return True

    def get_experience_summary(self, user_id: str, *, reference_date=None) -> dict[str, Any]:
        cid = self.identity.require_candidate_id(user_id)
        rows = self.repo.fetch_all("SELECT record_id, start_date, end_date, currently_working FROM employment_records WHERE candidate_id = ?", (cid,))
        summary = calculate_non_overlapping_experience(rows, reference_date=reference_date)
        summary["employment_record_count"] = len(rows)
        return summary


class CandidateSkillsService:
    """Skills and certifications (strictly distinct from academic qualifications)."""

    def __init__(self, repo: CandidateRepository | None = None, identity: CandidateIdentityService | None = None) -> None:
        self.repo = repo or CandidateRepository()
        self.identity = identity or CandidateIdentityService(self.repo)

    def add_skill(
        self,
        user_id: str,
        *,
        skill_name: str,
        experience_years: float | None = None,
        experience_months: int | None = None,
        proficiency_level: str = "",
        experience_level: str = "production",
        source_type: str = "candidate_input",
    ) -> dict[str, Any]:
        uid = _require_user_id(user_id)
        cid = self.identity.get_or_create_profile(uid)["candidate_id"]
        s_res = normalize_skill_name(skill_name)
        if not s_res.valid or not s_res.normalized_value:
            raise CandidateValidationError(s_res.error)
        if experience_years is not None and experience_years < 0:
            raise CandidateValidationError("experience_years cannot be negative")
        if experience_months is not None and experience_months < 0:
            raise CandidateValidationError("experience_months cannot be negative")

        # Keep existing unique constraint on evidence_id & normalized_skill compatible across candidates
        norm_token = s_res.normalized_value
        eid = _new_id("skl")
        now = now_iso()
        with self.repo.transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM candidate_skill_evidence WHERE candidate_id = ? AND normalized_skill = ?",
                (cid, norm_token),
            ).fetchone()
            prov_id = _record_provenance(conn, candidate_id=cid, source_type=source_type)
            if existing:
                conn.execute(
                    """
                    UPDATE candidate_skill_evidence
                    SET skill = ?, experience_years = ?, experience_months = ?,
                        proficiency_level = ?, experience_level = ?, provenance_id = ?, updated_at = ?
                    WHERE evidence_id = ? AND candidate_id = ?
                    """,
                    (
                        s_res.original_value, experience_years, experience_months,
                        normalize_text(proficiency_level), normalize_text(experience_level) or "production",
                        prov_id, now, existing["evidence_id"], cid,
                    ),
                )
                return dict(conn.execute("SELECT * FROM candidate_skill_evidence WHERE evidence_id = ?", (existing["evidence_id"],)).fetchone())
            conn.execute(
                """
                INSERT INTO candidate_skill_evidence (
                    evidence_id, user_id, candidate_id, skill, normalized_skill,
                    experience_level, experience_years, experience_months, proficiency_level,
                    evidence_status, verification_status, provenance_id, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'unverified', 'UNVERIFIED', ?, ?)
                """,
                (
                    eid, uid, cid, s_res.original_value, norm_token,
                    normalize_text(experience_level) or "production", experience_years, experience_months,
                    normalize_text(proficiency_level), prov_id, now,
                ),
            )
            return dict(conn.execute("SELECT * FROM candidate_skill_evidence WHERE evidence_id = ?", (eid,)).fetchone())

    def list_skills(self, user_id: str) -> list[dict[str, Any]]:
        cid = self.identity.require_candidate_id(user_id)
        return self.repo.fetch_all("SELECT * FROM candidate_skill_evidence WHERE candidate_id = ? ORDER BY skill", (cid,))

    def delete_skill(self, user_id: str, evidence_id: str) -> bool:
        uid = _require_user_id(user_id)
        cid = self.identity.require_candidate_id(uid)
        with self.repo.transaction() as conn:
            self.identity.assert_record_ownership(conn, "candidate_skill_evidence", "evidence_id", evidence_id, cid)
            _invalidate_facts_for_source(
                conn,
                candidate_id=cid,
                user_id=uid,
                source_entity_type="skill",
                source_entity_id=evidence_id,
                reason=f"Source skill record {evidence_id} deleted",
            )
            conn.execute("DELETE FROM candidate_skill_evidence WHERE evidence_id = ? AND candidate_id = ?", (evidence_id, cid))
            return True

    def add_certification(
        self,
        user_id: str,
        *,
        certification_name: str,
        issuing_organization: str = "",
        credential_id: str = "",
        issue_date: str = "",
        expiry_date: str = "",
        source_type: str = "candidate_input",
    ) -> dict[str, Any]:
        uid = _require_user_id(user_id)
        cid = self.identity.get_or_create_profile(uid)["candidate_id"]
        cname = normalize_text(certification_name)
        if not cname:
            raise CandidateValidationError("certification_name is required")
        i_res, e_res, err = validate_date_range(issue_date, expiry_date)
        if err:
            raise CandidateValidationError(err)
        cert_id = _new_id("cert")
        now = now_iso()
        with self.repo.transaction() as conn:
            prov_id = _record_provenance(conn, candidate_id=cid, source_type=source_type)
            conn.execute(
                """
                INSERT INTO certifications (
                    certification_id, user_id, candidate_id, name, issuer,
                    credential_id, issue_date, expiry_date, verified,
                    verification_status, provenance_id, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 'UNVERIFIED', ?, ?)
                """,
                (
                    cert_id, uid, cid, cname, normalize_text(issuing_organization),
                    normalize_text(credential_id), i_res.normalized_value or "", e_res.normalized_value or "",
                    prov_id, now,
                ),
            )
            return dict(conn.execute("SELECT * FROM certifications WHERE certification_id = ?", (cert_id,)).fetchone())

    def list_certifications(self, user_id: str) -> list[dict[str, Any]]:
        cid = self.identity.require_candidate_id(user_id)
        return self.repo.fetch_all("SELECT * FROM certifications WHERE candidate_id = ? ORDER BY issue_date DESC, name", (cid,))

    def delete_certification(self, user_id: str, certification_id: str) -> bool:
        uid = _require_user_id(user_id)
        cid = self.identity.require_candidate_id(uid)
        with self.repo.transaction() as conn:
            self.identity.assert_record_ownership(conn, "certifications", "certification_id", certification_id, cid)
            _invalidate_facts_for_source(
                conn,
                candidate_id=cid,
                user_id=uid,
                source_entity_type="certification",
                source_entity_id=certification_id,
                reason=f"Source certification record {certification_id} deleted",
            )
            conn.execute("DELETE FROM certifications WHERE certification_id = ? AND candidate_id = ?", (certification_id, cid))
            return True


class CandidatePreferencesService:
    """Normalized multi-value preferences, availability, and explicit-currency compensation."""

    def __init__(self, repo: CandidateRepository | None = None, identity: CandidateIdentityService | None = None) -> None:
        self.repo = repo or CandidateRepository()
        self.identity = identity or CandidateIdentityService(self.repo)

    def set_preference_items(
        self,
        user_id: str,
        *,
        pref_domain: str,
        values: list[str],
        source_type: str = "candidate_input",
    ) -> list[dict[str, Any]]:
        cid = self.identity.get_or_create_profile(user_id)["candidate_id"]
        domain = (pref_domain or "").strip().lower()
        if domain not in PREF_DOMAINS:
            raise CandidateValidationError(f"Invalid pref_domain: '{pref_domain}'")
        cleaned = [normalize_text(v) for v in values if normalize_text(v)]
        now = now_iso()
        with self.repo.transaction() as conn:
            prov_id = _record_provenance(conn, candidate_id=cid, source_type=source_type)
            conn.execute("DELETE FROM candidate_preference_items WHERE candidate_id = ? AND pref_domain = ?", (cid, domain))
            for idx, val in enumerate(cleaned, start=1):
                norm = normalize_alias(val)
                conn.execute(
                    """
                    INSERT INTO candidate_preference_items (
                        pref_item_id, candidate_id, pref_domain, pref_value, normalized_value,
                        priority, verification_status, provenance_id, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 'UNVERIFIED', ?, ?, ?)
                    ON CONFLICT(candidate_id, pref_domain, normalized_value) DO UPDATE SET
                        pref_value = excluded.pref_value,
                        priority = excluded.priority,
                        updated_at = excluded.updated_at
                    """,
                    (_new_id("pref"), cid, domain, val, norm, idx, prov_id, now, now),
                )
            rows = conn.execute(
                "SELECT * FROM candidate_preference_items WHERE candidate_id = ? AND pref_domain = ? ORDER BY priority",
                (cid, domain),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_preferences(self, user_id: str) -> dict[str, Any]:
        cid = self.identity.require_candidate_id(user_id)
        rows = self.repo.fetch_all("SELECT * FROM candidate_preference_items WHERE candidate_id = ? ORDER BY pref_domain, priority", (cid,))
        grouped: dict[str, list[dict[str, Any]]] = {d: [] for d in PREF_DOMAINS}
        for r in rows:
            grouped.setdefault(r["pref_domain"], []).append(r)
        availability = self.repo.fetch_one("SELECT * FROM candidate_availability WHERE candidate_id = ?", (cid,))
        compensation = self.repo.fetch_one("SELECT * FROM candidate_compensation WHERE candidate_id = ?", (cid,))
        return {
            "preferences": grouped,
            "availability": availability,
            "compensation": compensation,
        }

    def upsert_availability(
        self,
        user_id: str,
        *,
        notice_period_value: int | None = None,
        notice_period_unit: str = "",
        available_from: str = "",
        employment_status: str = "",
        source_type: str = "candidate_input",
    ) -> dict[str, Any]:
        cid = self.identity.get_or_create_profile(user_id)["candidate_id"]
        if notice_period_value is not None and notice_period_value < 0:
            raise CandidateValidationError("notice_period_value cannot be negative")
        unit_norm = ""
        if notice_period_unit.strip():
            ures = normalize_notice_period_unit(notice_period_unit)
            if not ures.valid:
                raise CandidateValidationError(ures.error)
            unit_norm = ures.normalized_value or ""
        dres = normalize_date(available_from)
        if not dres.valid:
            raise CandidateValidationError(dres.error)
        estat = employment_status.strip().lower()
        if estat and estat not in EMPLOYMENT_STATUSES:
            raise CandidateValidationError(f"Invalid employment_status: '{employment_status}'")
        now = now_iso()
        with self.repo.transaction() as conn:
            prov_id = _record_provenance(conn, candidate_id=cid, source_type=source_type)
            conn.execute(
                """
                INSERT INTO candidate_availability (
                    availability_id, candidate_id, notice_period_value, notice_period_unit,
                    available_from, employment_status, verification_status, provenance_id, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 'UNVERIFIED', ?, ?, ?)
                ON CONFLICT(candidate_id) DO UPDATE SET
                    notice_period_value = excluded.notice_period_value,
                    notice_period_unit = excluded.notice_period_unit,
                    available_from = excluded.available_from,
                    employment_status = excluded.employment_status,
                    updated_at = excluded.updated_at
                """,
                (_new_id("avail"), cid, notice_period_value, unit_norm, dres.normalized_value or "", estat, prov_id, now, now),
            )
            return dict(conn.execute("SELECT * FROM candidate_availability WHERE candidate_id = ?", (cid,)).fetchone())

    def upsert_compensation(
        self,
        user_id: str,
        *,
        current_amount: float | None = None,
        expected_amount: float | None = None,
        currency: str,
        period: str,
        is_negotiable: bool | None = None,
        source_type: str = "candidate_input",
    ) -> dict[str, Any]:
        """Store compensation with mandatory explicit currency & period (never assumes annual INR)."""
        cid = self.identity.get_or_create_profile(user_id)["candidate_id"]
        cres = normalize_currency(currency)
        if not cres.valid or not cres.normalized_value:
            raise CandidateValidationError(cres.error)
        pres = normalize_compensation_period(period)
        if not pres.valid or not pres.normalized_value:
            raise CandidateValidationError(pres.error)
        if (current_amount is not None and current_amount < 0) or (expected_amount is not None and expected_amount < 0):
            raise CandidateValidationError("Compensation amount cannot be negative")
        neg = None if is_negotiable is None else (1 if is_negotiable else 0)
        now = now_iso()
        with self.repo.transaction() as conn:
            prov_id = _record_provenance(conn, candidate_id=cid, source_type=source_type)
            conn.execute(
                """
                INSERT INTO candidate_compensation (
                    compensation_id, candidate_id, current_amount, expected_amount,
                    currency, period, is_negotiable, verification_status, provenance_id, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'UNVERIFIED', ?, ?, ?)
                ON CONFLICT(candidate_id) DO UPDATE SET
                    current_amount = excluded.current_amount,
                    expected_amount = excluded.expected_amount,
                    currency = excluded.currency,
                    period = excluded.period,
                    is_negotiable = excluded.is_negotiable,
                    updated_at = excluded.updated_at
                """,
                (_new_id("comp"), cid, current_amount, expected_amount, cres.normalized_value, pres.normalized_value, neg, prov_id, now, now),
            )
            return dict(conn.execute("SELECT * FROM candidate_compensation WHERE candidate_id = ?", (cid,)).fetchone())


class CandidateDocumentService:
    """Private document reference metadata separated from physical storage backend."""

    def __init__(self, repo: CandidateRepository | None = None, identity: CandidateIdentityService | None = None) -> None:
        self.repo = repo or CandidateRepository()
        self.identity = identity or CandidateIdentityService(self.repo)

    def register_document(
        self,
        user_id: str,
        *,
        document_type: str,
        original_filename: str,
        secure_storage_ref: str,
        content_type: str = "application/pdf",
        storage_backend: str = "private_object_store",
        role_track: str = "",
        sha256_hash: str = "",
        is_primary: bool = False,
        source_type: str = "candidate_input",
    ) -> dict[str, Any]:
        uid = _require_user_id(user_id)
        cid = self.identity.get_or_create_profile(uid)["candidate_id"]
        dtype = (document_type or "").strip().lower()
        if dtype not in DOCUMENT_TYPES:
            raise CandidateValidationError(f"Invalid document_type: '{document_type}'")
        fname = normalize_text(original_filename)
        ref = (secure_storage_ref or "").strip()
        if not fname or not ref:
            raise CandidateValidationError("original_filename and secure_storage_ref are required")
        # Refuse public unauthenticated URLs for private candidate documents
        if ref.lower().startswith("http://") or ref.lower().startswith("https://"):
            raise CandidateValidationError("secure_storage_ref must be a private storage reference, not a public URL")
        doc_id = _new_id("doc")
        now = now_iso()
        with self.repo.transaction() as conn:
            if is_primary:
                conn.execute("UPDATE document_references SET is_primary = 0 WHERE candidate_id = ? AND doc_type = ?", (cid, dtype))
            prov_id = _record_provenance(conn, candidate_id=cid, source_type=source_type, source_reference=ref)
            conn.execute(
                """
                INSERT INTO document_references (
                    doc_id, user_id, candidate_id, doc_type, role_track, filename, original_filename,
                    file_path, storage_backend, secure_storage_ref, mime_type, sha256_hash,
                    is_primary, verified, verification_status, provenance_id, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'UNVERIFIED', ?, ?, ?)
                """,
                (
                    doc_id, uid, cid, dtype, normalize_text(role_track), fname, fname,
                    "", storage_backend, ref, content_type, sha256_hash,
                    1 if is_primary else 0, prov_id, now, now,
                ),
            )
            return dict(conn.execute("SELECT * FROM document_references WHERE doc_id = ?", (doc_id,)).fetchone())

    def list_documents(self, user_id: str, *, document_type: str = "") -> list[dict[str, Any]]:
        cid = self.identity.require_candidate_id(user_id)
        if document_type:
            return self.repo.fetch_all(
                "SELECT * FROM document_references WHERE candidate_id = ? AND doc_type = ? ORDER BY is_primary DESC, updated_at DESC",
                (cid, document_type.strip().lower()),
            )
        return self.repo.fetch_all(
            "SELECT * FROM document_references WHERE candidate_id = ? ORDER BY is_primary DESC, updated_at DESC",
            (cid,),
        )

    def delete_document(self, user_id: str, doc_id: str) -> bool:
        cid = self.identity.require_candidate_id(user_id)
        with self.repo.transaction() as conn:
            self.identity.assert_record_ownership(conn, "document_references", "doc_id", doc_id, cid)
            conn.execute("DELETE FROM document_references WHERE doc_id = ? AND candidate_id = ?", (doc_id, cid))
            return True


class CandidateFactService:
    """Canonical facts, aliases, derived representations, conflict detection, and data quality."""

    def __init__(self, repo: CandidateRepository | None = None, identity: CandidateIdentityService | None = None) -> None:
        self.repo = repo or CandidateRepository()
        self.identity = identity or CandidateIdentityService(self.repo)

    def upsert_fact(
        self,
        user_id: str,
        *,
        canonical_key: str,
        value: str | None,
        value_type: str = "text",
        unit: str = "",
        category: str = "general",
        source_entity_type: str = "",
        source_entity_id: str = "",
        source_type: str = "candidate_input",
        source_reference: str = "",
        verification_status: str = "UNVERIFIED",
        flag_conflict: bool = True,
    ) -> dict[str, Any]:
        """Store or update one canonical fact per (candidate_id, canonical_key).

        When an incoming non-empty value disagrees with an existing value from a different
        source and ``flag_conflict=True``, preserves the existing fact value, logs a
        ``fact_conflicts`` entry, and flags the fact as ``CONFLICTED`` rather than silently overwriting.
        """
        uid = _require_user_id(user_id)
        cid = self.identity.get_or_create_profile(uid)["candidate_id"]
        ckey = normalize_key(canonical_key)
        if not ckey:
            raise CandidateValidationError("canonical_key is required")
        vtype = (value_type or "text").strip().lower()
        if vtype not in VALUE_TYPES:
            raise CandidateValidationError(f"Invalid value_type: '{value_type}'")
        vstat = normalize_verification_status(verification_status)
        if value is None or (isinstance(value, str) and not value.strip()):
            vstat = "MISSING"
            clean_val = ""
            orig_val = ""
        else:
            orig_val = str(value).strip()
            clean_val = orig_val

        scoped_key = f"{cid}:{ckey}"
        now = now_iso()
        with self.repo.transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM candidate_facts WHERE candidate_id = ? AND canonical_key = ?",
                (cid, ckey),
            ).fetchone()
            prov_id = _record_provenance(conn, candidate_id=cid, source_type=source_type, source_reference=source_reference)

            if existing:
                old_val = str(existing["fact_value"] or "").strip()
                old_src = str(existing["source"] or "")
                old_status = str(existing["verification_status"] or "UNVERIFIED")
                if flag_conflict and old_val and clean_val and old_val != clean_val and old_status in ("VERIFIED", "UNVERIFIED") and source_type != old_src:
                    conflict_id = _new_id("conf")
                    conn.execute(
                        """
                        INSERT INTO fact_conflicts (
                            conflict_id, candidate_id, fact_key, existing_value, incoming_value,
                            existing_source, incoming_source, resolution_status, created_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, 'OPEN', ?)
                        """,
                        (conflict_id, cid, ckey, old_val, clean_val, old_src, source_type, now),
                    )
                    conn.execute(
                        """
                        UPDATE candidate_facts
                        SET verification_status = 'CONFLICTED', conflict_status = 'open',
                            conflict_note = ?, updated_at = ?
                        WHERE fact_id = ? AND candidate_id = ?
                        """,
                        (f"Conflict {conflict_id}: existing '{old_val}' ({old_src}) vs incoming '{clean_val}' ({source_type})", now, existing["fact_id"], cid),
                    )
                    _log_verification(
                        conn,
                        candidate_id=cid,
                        fact_id=existing["fact_id"],
                        entity_type="candidate_fact",
                        entity_id=existing["fact_id"],
                        previous_status=old_status,
                        new_status="CONFLICTED",
                        verification_method="conflict_detection",
                        reason=f"Conflict {conflict_id}",
                        changed_by=uid,
                    )
                    out = dict(conn.execute("SELECT * FROM candidate_facts WHERE fact_id = ?", (existing["fact_id"],)).fetchone())
                    out["conflict_id"] = conflict_id
                    return out

                conn.execute(
                    """
                    UPDATE candidate_facts
                    SET fact_value = ?, original_value = ?, data_type = ?, unit = ?, category = ?,
                        source_entity_type = ?, source_entity_id = ?, source = ?, provenance_id = ?,
                        verified = ?, verification_status = ?, conflict_status = '', conflict_note = '',
                        updated_at = ?
                    WHERE fact_id = ? AND candidate_id = ?
                    """,
                    (
                        clean_val, orig_val, vtype, unit, category,
                        source_entity_type or existing["source_entity_type"] or "",
                        source_entity_id or existing["source_entity_id"] or "",
                        source_type, prov_id,
                        1 if vstat == "VERIFIED" else 0, vstat,
                        now, existing["fact_id"], cid,
                    ),
                )
                if old_val != clean_val:
                    _invalidate_representations(
                        conn,
                        candidate_id=cid,
                        fact_id=existing["fact_id"],
                        reason_source="stale_after_source_update",
                    )
                if old_status != vstat:
                    _log_verification(
                        conn,
                        candidate_id=cid,
                        fact_id=existing["fact_id"],
                        entity_type="candidate_fact",
                        entity_id=existing["fact_id"],
                        previous_status=old_status,
                        new_status=vstat,
                        verification_method=source_type,
                        reason="Fact updated",
                        changed_by=uid,
                    )
                return dict(conn.execute("SELECT * FROM candidate_facts WHERE fact_id = ?", (existing["fact_id"],)).fetchone())

            fact_id = _new_id("fact")
            conn.execute(
                """
                INSERT INTO candidate_facts (
                    fact_id, user_id, candidate_id, fact_key, canonical_key,
                    fact_value, original_value, data_type, unit, category,
                    source_entity_type, source_entity_id, verified, source,
                    verification_status, provenance_id, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fact_id, uid, cid, scoped_key, ckey,
                    clean_val, orig_val, vtype, unit, category,
                    source_entity_type, source_entity_id, 1 if vstat == "VERIFIED" else 0, source_type,
                    vstat, prov_id, now, now,
                ),
            )
            _log_verification(
                conn,
                candidate_id=cid,
                fact_id=fact_id,
                entity_type="candidate_fact",
                entity_id=fact_id,
                previous_status="",
                new_status=vstat,
                verification_method=source_type,
                reason="Fact created",
                changed_by=uid,
            )
            return dict(conn.execute("SELECT * FROM candidate_facts WHERE fact_id = ?", (fact_id,)).fetchone())

    def sync_education_facts(self, user_id: str, education_record_id: str) -> list[dict[str, Any]]:
        """Project ONE structured education record into traceable canonical facts (never duplicated independent sources)."""
        cid = self.identity.require_candidate_id(user_id)
        with self.repo.transaction() as conn:
            edu = self.identity.assert_record_ownership(conn, "education_records", "record_id", education_record_id, cid)
        facts: list[dict[str, Any]] = []
        deg = normalize_text(edu.get("degree") or edu.get("course"))
        qual = normalize_text(edu.get("qualification") or edu.get("degree_level") or deg)
        spec = normalize_text(edu.get("specialization") or edu.get("branch"))
        completed = str(edu.get("completion_status") or "").lower() in ("completed", "graduated", "passed") or bool(edu.get("end_date"))
        facts.append(
            self.upsert_fact(
                user_id, canonical_key="degree_completed", value="Yes" if completed else "No",
                value_type="boolean", category="education",
                source_entity_type="education", source_entity_id=education_record_id,
                source_type="system_derived", verification_status=edu.get("verification_status") or "UNVERIFIED",
                flag_conflict=False,
            )
        )
        if qual:
            facts.append(
                self.upsert_fact(
                    user_id, canonical_key="highest_qualification", value=qual,
                    value_type="text", category="education",
                    source_entity_type="education", source_entity_id=education_record_id,
                    source_type="system_derived", verification_status=edu.get("verification_status") or "UNVERIFIED",
                    flag_conflict=False,
                )
            )
        if deg:
            facts.append(
                self.upsert_fact(
                    user_id, canonical_key="degree_name", value=deg,
                    value_type="text", category="education",
                    source_entity_type="education", source_entity_id=education_record_id,
                    source_type="system_derived", verification_status=edu.get("verification_status") or "UNVERIFIED",
                    flag_conflict=False,
                )
            )
        if spec:
            facts.append(
                self.upsert_fact(
                    user_id, canonical_key="specialization", value=spec,
                    value_type="text", category="education",
                    source_entity_type="education", source_entity_id=education_record_id,
                    source_type="system_derived", verification_status=edu.get("verification_status") or "UNVERIFIED",
                    flag_conflict=False,
                )
            )
        return facts

    def sync_employment_facts(self, user_id: str, employment_record_id: str) -> list[dict[str, Any]]:
        """Project an employment record into traceable canonical facts + refresh non-overlapping total experience."""
        cid = self.identity.require_candidate_id(user_id)
        with self.repo.transaction() as conn:
            emp = self.identity.assert_record_ownership(conn, "employment_records", "record_id", employment_record_id, cid)
        facts: list[dict[str, Any]] = []
        vstat = emp.get("verification_status") or "UNVERIFIED"
        employer = normalize_text(emp.get("company"))
        title = normalize_text(emp.get("job_title"))
        is_curr = bool(emp.get("currently_working"))
        if is_curr and employer:
            facts.append(
                self.upsert_fact(
                    user_id, canonical_key="current_employer", value=employer,
                    value_type="text", category="employment",
                    source_entity_type="employment", source_entity_id=employment_record_id,
                    source_type="system_derived", verification_status=vstat,
                    flag_conflict=False,
                )
            )
        if is_curr and title:
            facts.append(
                self.upsert_fact(
                    user_id, canonical_key="current_job_title", value=title,
                    value_type="text", category="employment",
                    source_entity_type="employment", source_entity_id=employment_record_id,
                    source_type="system_derived", verification_status=vstat,
                    flag_conflict=False,
                )
            )
        emp_summary = CandidateEmploymentService(self.repo, self.identity).get_experience_summary(user_id)
        facts.append(
            self.upsert_fact(
                user_id, canonical_key="total_experience_years", value=str(emp_summary["total_years"]),
                value_type="decimal", unit="years", category="employment",
                source_entity_type="employment", source_entity_id=employment_record_id,
                source_type="system_derived", verification_status=vstat,
                flag_conflict=False,
            )
        )
        return facts

    def add_alias(self, user_id: str, *, fact_id: str, alias: str) -> dict[str, Any]:
        """Link an alias to an existing canonical fact without duplicating the fact."""
        cid = self.identity.require_candidate_id(user_id)
        norm = normalize_alias(alias)
        if not norm:
            raise CandidateValidationError("alias is required")
        aid = _new_id("als")
        now = now_iso()
        with self.repo.transaction() as conn:
            self.identity.assert_record_ownership(conn, "candidate_facts", "fact_id", fact_id, cid)
            existing = conn.execute(
                "SELECT * FROM fact_aliases WHERE candidate_id = ? AND normalized_alias = ?",
                (cid, norm),
            ).fetchone()
            if existing:
                if existing["fact_id"] != fact_id:
                    raise CandidateConflictError(f"Alias '{alias}' is already linked to another fact")
                return dict(existing)
            conn.execute(
                "INSERT INTO fact_aliases (alias_id, fact_id, candidate_id, alias, normalized_alias, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (aid, fact_id, cid, normalize_text(alias), norm, now),
            )
            return dict(conn.execute("SELECT * FROM fact_aliases WHERE alias_id = ?", (aid,)).fetchone())

    def upsert_representation(
        self,
        user_id: str,
        *,
        fact_id: str,
        representation_type: str,
        representation_value: str,
        formatting_context: str = "",
        control_type: str = "TEXT_INPUT",
    ) -> dict[str, Any]:
        """Store a derived answer representation linked to a canonical fact without mutating the source fact."""
        uid = _require_user_id(user_id)
        cid = self.identity.require_candidate_id(uid)
        rtype = normalize_key(representation_type)
        if not rtype:
            raise CandidateValidationError("representation_type is required")
        now = now_iso()
        with self.repo.transaction() as conn:
            fact = self.identity.assert_record_ownership(conn, "candidate_facts", "fact_id", fact_id, cid)
            fkey = fact["fact_key"]
            conn.execute(
                """
                INSERT INTO fact_representations (
                    user_id, candidate_id, fact_id, fact_key, representation_key,
                    representation_type, control_type, formatted_value, formatting_context,
                    verified, source, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'canonical_projection', ?)
                ON CONFLICT(user_id, fact_key, representation_key) DO UPDATE SET
                    fact_id = excluded.fact_id,
                    candidate_id = excluded.candidate_id,
                    representation_type = excluded.representation_type,
                    control_type = excluded.control_type,
                    formatted_value = excluded.formatted_value,
                    formatting_context = excluded.formatting_context,
                    updated_at = excluded.updated_at
                """,
                (
                    uid, cid, fact_id, fkey, rtype,
                    rtype, control_type, str(representation_value), normalize_text(formatting_context),
                    int(fact.get("verified") or 0), now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM fact_representations WHERE user_id = ? AND fact_key = ? AND representation_key = ?",
                (uid, fkey, rtype),
            ).fetchone()
            return dict(row)

    def resolve_fact_by_alias_or_key(self, user_id: str, query: str) -> dict[str, Any] | None:
        cid = self.identity.require_candidate_id(user_id)
        ckey = normalize_key(query)
        row = self.repo.fetch_one(
            "SELECT * FROM candidate_facts WHERE candidate_id = ? AND canonical_key = ?",
            (cid, ckey),
        )
        if row:
            return row
        norm = normalize_alias(query)
        return self.repo.fetch_one(
            """
            SELECT f.* FROM fact_aliases a
            JOIN candidate_facts f ON f.fact_id = a.fact_id
            WHERE a.candidate_id = ? AND a.normalized_alias = ?
            """,
            (cid, norm),
        )

    def list_facts(self, user_id: str, *, category: str = "", verification_status: str = "") -> list[dict[str, Any]]:
        cid = self.identity.require_candidate_id(user_id)
        clauses = ["candidate_id = ?"]
        params: list[Any] = [cid]
        if category:
            clauses.append("category = ?")
            params.append(category.strip())
        if verification_status:
            clauses.append("verification_status = ?")
            params.append(verification_status.strip().upper())
        sql = f"SELECT * FROM candidate_facts WHERE {' AND '.join(clauses)} ORDER BY category, canonical_key"
        return self.repo.fetch_all(sql, tuple(params))

    def list_representations(self, user_id: str, fact_id: str) -> list[dict[str, Any]]:
        cid = self.identity.require_candidate_id(user_id)
        with self.repo.transaction() as conn:
            self.identity.assert_record_ownership(conn, "candidate_facts", "fact_id", fact_id, cid)
        return self.repo.fetch_all(
            "SELECT * FROM fact_representations WHERE candidate_id = ? AND fact_id = ? ORDER BY representation_key",
            (cid, fact_id),
        )

    def get_data_quality_report(self, user_id: str) -> dict[str, Any]:
        cid = self.identity.require_candidate_id(user_id)
        facts = self.repo.fetch_all("SELECT fact_id, canonical_key, verification_status, fact_value FROM candidate_facts WHERE candidate_id = ?", (cid,))
        conflicts = self.repo.fetch_all("SELECT * FROM fact_conflicts WHERE candidate_id = ? AND resolution_status = 'OPEN' ORDER BY created_at DESC", (cid,))
        buckets: dict[str, list[str]] = {
            "VERIFIED": [],
            "UNVERIFIED": [],
            "NEEDS_REVIEW": [],
            "MISSING": [],
            "CONFLICTED": [],
        }
        for f in facts:
            st = f.get("verification_status") or "UNVERIFIED"
            buckets.setdefault(st, []).append(f.get("canonical_key") or "")
        return {
            "candidate_id": cid,
            "counts": {k: len(v) for k, v in buckets.items()},
            "buckets": buckets,
            "open_conflicts": conflicts,
        }
