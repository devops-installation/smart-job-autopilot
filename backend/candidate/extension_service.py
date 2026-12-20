"""Secure Chrome Extension Handoff & Session Lifecycle Service (SJA-004B).

Security guarantees:
- Handoff codes are cryptographically random, short-lived (5 min), single-use, and stored only as SHA-256 hashes.
- Atomic ``BEGIN IMMEDIATE`` consumption prevents replay and concurrent duplicate sessions.
- Extension bearer tokens are stored only as SHA-256 hashes in ``extension_sessions.session_token_hash``.
- Never logs plaintext codes or tokens.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import secrets
import sqlite3
from typing import Any
import uuid

from candidate.repository import CandidateRepository
from candidate.services import (
    CandidateConflictError,
    CandidateIdentityService,
    CandidateNotFoundError,
    CandidateOwnershipError,
    CandidateValidationError,
)

HANDOFF_TTL_SECONDS = 300
EXTENSION_SESSION_DAYS = 30


def _now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _fmt_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_utc(raw: str | None) -> datetime | None:
    txt = (raw or "").strip()
    if not txt:
        return None
    if txt.endswith("Z"):
        txt = txt[:-1] + "+00:00"
    dt = datetime.fromisoformat(txt)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _sha256(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class ExtensionConnectionService:
    """Manages short-lived handoff codes and server-authoritative extension sessions."""

    def __init__(
        self,
        repo: CandidateRepository | None = None,
        identity: CandidateIdentityService | None = None,
    ) -> None:
        self.repo = repo or CandidateRepository()
        self.identity = identity or CandidateIdentityService(self.repo)

    def request_handoff_code(self, user_id: str) -> dict[str, Any]:
        profile = self.identity.get_or_create_profile(user_id)
        cid = profile["candidate_id"]
        now_dt = _now_utc()
        now_iso = _fmt_utc(now_dt)
        exp_iso = _fmt_utc(now_dt + timedelta(seconds=HANDOFF_TTL_SECONDS))
        raw_code = f"sja_ext_{secrets.token_urlsafe(24)}"
        code_id = f"ehc_{uuid.uuid4().hex[:12]}"

        with self.repo.transaction() as conn:
            conn.execute(
                """
                INSERT INTO extension_handoff_codes (code_id, user_id, candidate_id, code_hash, expires_at, consumed_at, created_at)
                VALUES (?, ?, ?, ?, ?, '', ?)
                """,
                (code_id, user_id, cid, _sha256(raw_code), exp_iso, now_iso),
            )

        return {
            "code_id": code_id,
            "handoff_code": raw_code,
            "expires_at": exp_iso,
            "expires_in_seconds": HANDOFF_TTL_SECONDS,
        }

    def complete_connection(self, handoff_code: str, *, browser_info: str = "Chrome Extension") -> dict[str, Any]:
        raw = (handoff_code or "").strip()
        if not raw:
            raise CandidateValidationError("handoff_code is required")

        now_dt = _now_utc()
        now_iso = _fmt_utc(now_dt)
        session_exp_iso = _fmt_utc(now_dt + timedelta(days=EXTENSION_SESSION_DAYS))
        raw_token = f"sja_sess_{secrets.token_urlsafe(32)}"
        session_id = f"ext_{uuid.uuid4().hex[:12]}"

        conn = sqlite3.connect(self.repo.resolve_db_path())
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            conn.execute("BEGIN IMMEDIATE")
            code_row = conn.execute(
                "SELECT * FROM extension_handoff_codes WHERE code_hash = ?",
                (_sha256(raw),),
            ).fetchone()
            if not code_row:
                conn.rollback()
                raise CandidateValidationError("Invalid extension connection code")
            if (code_row["consumed_at"] or "").strip():
                conn.rollback()
                raise CandidateConflictError("Extension connection code has already been used")
            exp_dt = _parse_utc(code_row["expires_at"])
            if exp_dt is None or now_dt >= exp_dt:
                conn.rollback()
                raise CandidateValidationError("Extension connection code has expired")

            user_id = str(code_row["user_id"])
            user_row = conn.execute(
                "SELECT user_id, email, username, full_name, is_active, account_status FROM users WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            if not user_row or int(user_row["is_active"] or 0) != 1 or str(user_row["account_status"] or "ACTIVE").upper() != "ACTIVE":
                conn.rollback()
                raise CandidateOwnershipError("Account is disabled or unavailable")

            # Atomically consume one-time code
            cur = conn.execute(
                "UPDATE extension_handoff_codes SET consumed_at = ? WHERE code_id = ? AND consumed_at = ''",
                (now_iso, code_row["code_id"]),
            )
            if cur.rowcount != 1:
                conn.rollback()
                raise CandidateConflictError("Extension connection code has already been used")

            # Disconnect any prior active sessions for this user (1 active connection per account)
            conn.execute(
                """
                UPDATE extension_sessions
                SET connection_status = 'DISCONNECTED', active = 0, disconnected_at = ?, version = COALESCE(version, 1) + 1
                WHERE user_id = ? AND connection_status = 'CONNECTED'
                """,
                (now_iso, user_id),
            )

            conn.execute(
                """
                INSERT INTO extension_sessions (
                    session_id, user_id, browser_info, active, last_seen, created_at,
                    connection_status, expires_at, disconnected_at, session_token_hash, version
                )
                VALUES (?, ?, ?, 1, ?, ?, 'CONNECTED', ?, '', ?, 1)
                """,
                (session_id, user_id, (browser_info or "Chrome Extension")[:120], now_iso, now_iso, session_exp_iso, _sha256(raw_token)),
            )
            conn.commit()
            return {
                "session_id": session_id,
                "extension_token": raw_token,
                "connection_status": "CONNECTED",
                "expires_at": session_exp_iso,
                "last_seen": now_iso,
                "user": {
                    "user_id": user_row["user_id"],
                    "email": user_row["email"],
                    "username": user_row["username"],
                    "full_name": user_row["full_name"] or "",
                },
            }
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise
        finally:
            conn.close()

    def get_status(self, user_id: str) -> dict[str, Any]:
        now_dt = _now_utc()
        now_iso = _fmt_utc(now_dt)
        with self.repo.transaction() as conn:
            rows = conn.execute(
                """
                SELECT session_id, user_id, browser_info, active, last_seen, created_at,
                       connection_status, expires_at, disconnected_at, version
                FROM extension_sessions
                WHERE user_id = ?
                ORDER BY created_at DESC
                """,
                (user_id,),
            ).fetchall()

            active_session = None
            sessions_out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                if d["connection_status"] == "CONNECTED":
                    exp_dt = _parse_utc(d.get("expires_at"))
                    if exp_dt is not None and now_dt >= exp_dt:
                        conn.execute(
                            "UPDATE extension_sessions SET connection_status = 'EXPIRED', active = 0, version = COALESCE(version, 1) + 1 WHERE session_id = ?",
                            (d["session_id"],),
                        )
                        d["connection_status"] = "EXPIRED"
                        d["active"] = 0
                if d["connection_status"] == "CONNECTED" and active_session is None:
                    active_session = d
                sessions_out.append(d)

            overall = "NOT_CONNECTED"
            if active_session:
                overall = "CONNECTED"
            elif sessions_out:
                overall = str(sessions_out[0]["connection_status"])

            return {
                "connection_status": overall,
                "active_session": active_session,
                "sessions": sessions_out[:10],
            }

    def disconnect(self, user_id: str, *, session_id: str | None = None) -> dict[str, Any]:
        now_iso = _fmt_utc(_now_utc())
        with self.repo.transaction() as conn:
            if session_id:
                row = conn.execute("SELECT user_id FROM extension_sessions WHERE session_id = ?", (session_id,)).fetchone()
                if not row:
                    raise CandidateNotFoundError("Extension session not found")
                if row["user_id"] != user_id:
                    raise CandidateOwnershipError("Access denied to another user's extension session")
                conn.execute(
                    """
                    UPDATE extension_sessions
                    SET connection_status = 'DISCONNECTED', active = 0, disconnected_at = ?, version = COALESCE(version, 1) + 1
                    WHERE session_id = ? AND user_id = ?
                    """,
                    (now_iso, session_id, user_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE extension_sessions
                    SET connection_status = 'DISCONNECTED', active = 0, disconnected_at = ?, version = COALESCE(version, 1) + 1
                    WHERE user_id = ? AND connection_status = 'CONNECTED'
                    """,
                    (now_iso, user_id),
                )
        return self.get_status(user_id)

    def authenticate_extension_token(self, raw_token: str, *, update_heartbeat: bool = False) -> dict[str, Any]:
        tok = (raw_token or "").strip()
        if not tok:
            raise CandidateOwnershipError("Extension token required")
        now_dt = _now_utc()
        now_iso = _fmt_utc(now_dt)
        with self.repo.transaction() as conn:
            row = conn.execute(
                """
                SELECT s.session_id, s.user_id, s.browser_info, s.active, s.last_seen, s.created_at,
                       s.connection_status, s.expires_at, u.email, u.username, u.full_name, u.is_active, u.account_status
                FROM extension_sessions s
                JOIN users u ON u.user_id = s.user_id
                WHERE s.session_token_hash = ?
                """,
                (_sha256(tok),),
            ).fetchone()
            if not row:
                raise CandidateOwnershipError("Invalid extension session")
            if row["connection_status"] != "CONNECTED" or int(row["active"] or 0) != 1:
                raise CandidateOwnershipError(f"Extension session is {row['connection_status']}")
            exp_dt = _parse_utc(row["expires_at"])
            if exp_dt is not None and now_dt >= exp_dt:
                conn.execute(
                    "UPDATE extension_sessions SET connection_status = 'EXPIRED', active = 0 WHERE session_id = ?",
                    (row["session_id"],),
                )
                raise CandidateOwnershipError("Extension session has expired")
            if int(row["is_active"] or 0) != 1 or str(row["account_status"] or "ACTIVE").upper() != "ACTIVE":
                raise CandidateOwnershipError("Account is disabled or suspended")

            if update_heartbeat:
                conn.execute("UPDATE extension_sessions SET last_seen = ? WHERE session_id = ?", (now_iso, row["session_id"]))
            return {
                "session_id": row["session_id"],
                "user_id": row["user_id"],
                "email": row["email"],
                "username": row["username"],
                "full_name": row["full_name"] or "",
                "connection_status": "CONNECTED",
                "last_seen": now_iso if update_heartbeat else row["last_seen"],
                "expires_at": row["expires_at"],
            }
