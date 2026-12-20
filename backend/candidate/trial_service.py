"""Backend-authoritative 7-Day Trial Entitlement Service (SJA-004A).

Rules:
- Trial starts ONLY after completed + confirmed onboarding AND explicit user activation.
- All backend timestamps are UTC ISO-8601 (``YYYY-MM-DDTHH:MM:SSZ``).
- Activation is idempotent while ACTIVE; expired/cancelled trials cannot be reset.
- Uses ``BEGIN IMMEDIATE`` in SQLite to prevent concurrent activation races.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
import sqlite3
from typing import Any
import uuid

from candidate.repository import CandidateRepository
from candidate.services import (
    CandidateConflictError,
    CandidateIdentityService,
    CandidateValidationError,
)


TRIAL_STATUSES: tuple[str, ...] = ("NOT_STARTED", "ACTIVE", "EXPIRED", "CANCELLED")


def get_trial_duration_days() -> int:
    env = (os.getenv("SJA_ENV") or os.getenv("ENVIRONMENT") or os.getenv("APP_ENV") or "development").strip().lower()
    raw = os.getenv("SJA_TRIAL_DURATION_DAYS", "").strip()
    if env in ("production", "prod", "staging"):
        if raw and raw != "7":
            raise RuntimeError("SJA_TRIAL_DURATION_DAYS must be 7 (or unset) in production/staging environments")
        return 7
    if not raw:
        return 7
    try:
        return max(1, int(raw))
    except ValueError:
        return 7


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


class TrialEntitlementService:
    """Server-authoritative 7-day trial entitlement lifecycle."""

    def __init__(
        self,
        repo: CandidateRepository | None = None,
        identity: CandidateIdentityService | None = None,
    ) -> None:
        self.repo = repo or CandidateRepository()
        self.identity = identity or CandidateIdentityService(self.repo)

    def _check_eligibility(self, conn: sqlite3.Connection, candidate_id: str) -> dict[str, Any]:
        prof = conn.execute(
            "SELECT first_name, full_name, profile_status FROM candidate_profile WHERE candidate_id = ?",
            (candidate_id,),
        ).fetchone()
        ob = conn.execute(
            "SELECT onboarding_status, confirmed_at FROM candidate_onboarding_state WHERE candidate_id = ?",
            (candidate_id,),
        ).fetchone()

        has_name = bool(prof and ((prof["full_name"] or "").strip() or (prof["first_name"] or "").strip()))
        ob_completed = bool(ob and ob["onboarding_status"] == "COMPLETED")
        confirmed = bool(ob and (ob["confirmed_at"] or "").strip())

        missing: list[str] = []
        if not has_name:
            missing.append("personal_name")
        if not ob_completed:
            missing.append("onboarding_incomplete")
        if not confirmed:
            missing.append("profile_confirmation_required")

        return {
            "eligible": len(missing) == 0,
            "onboarding_completed": ob_completed,
            "profile_confirmed": confirmed,
            "missing_requirements": missing,
        }

    def _serialize(
        self,
        row: sqlite3.Row | dict[str, Any] | None,
        *,
        user_id: str,
        candidate_id: str,
        eligibility: dict[str, Any],
        now_dt: datetime,
    ) -> dict[str, Any]:
        duration = get_trial_duration_days()
        if not row:
            return {
                "user_id": user_id,
                "candidate_id": candidate_id,
                "trial_status": "NOT_STARTED",
                "duration_days": duration,
                "activated_at": "",
                "expires_at": "",
                "remaining_seconds": 0,
                "remaining_days": 0,
                "remaining_hours": 0,
                "server_time_utc": _fmt_utc(now_dt),
                "eligibility": eligibility,
            }

        status = str(row["trial_status"])
        exp_dt = _parse_utc(row["expires_at"])
        rem_sec = 0
        if status == "ACTIVE" and exp_dt is not None:
            rem_sec = max(0, int((exp_dt - now_dt).total_seconds()))
            if rem_sec == 0:
                status = "EXPIRED"

        rem_days = rem_sec // 86400
        rem_hours = (rem_sec % 86400) // 3600
        return {
            "trial_id": row["trial_id"],
            "user_id": user_id,
            "candidate_id": candidate_id,
            "trial_status": status,
            "duration_days": int(row["duration_days"] or duration),
            "activated_at": row["activated_at"] or "",
            "expires_at": row["expires_at"] or "",
            "cancelled_at": row["cancelled_at"] or "",
            "remaining_seconds": rem_sec,
            "remaining_days": rem_days,
            "remaining_hours": rem_hours,
            "version": int(row["version"] or 1),
            "server_time_utc": _fmt_utc(now_dt),
            "eligibility": eligibility,
        }

    def get_status(self, user_id: str) -> dict[str, Any]:
        profile = self.identity.get_or_create_profile(user_id)
        cid = profile["candidate_id"]
        now_dt = _now_utc()
        now_iso = _fmt_utc(now_dt)
        with self.repo.transaction() as conn:
            eligibility = self._check_eligibility(conn, cid)
            row = conn.execute("SELECT * FROM candidate_trials WHERE candidate_id = ?", (cid,)).fetchone()
            if row and row["trial_status"] == "ACTIVE":
                exp_dt = _parse_utc(row["expires_at"])
                if exp_dt is not None and now_dt >= exp_dt:
                    conn.execute(
                        "UPDATE candidate_trials SET trial_status = 'EXPIRED', version = version + 1, updated_at = ? WHERE trial_id = ?",
                        (now_iso, row["trial_id"]),
                    )
                    row = conn.execute("SELECT * FROM candidate_trials WHERE candidate_id = ?", (cid,)).fetchone()
            return self._serialize(row, user_id=user_id, candidate_id=cid, eligibility=eligibility, now_dt=now_dt)

    def activate_trial(self, user_id: str) -> dict[str, Any]:
        profile = self.identity.get_or_create_profile(user_id)
        cid = profile["candidate_id"]
        now_dt = _now_utc()
        now_iso = _fmt_utc(now_dt)
        duration = get_trial_duration_days()

        conn = sqlite3.connect(self.repo.resolve_db_path())
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            conn.execute("BEGIN IMMEDIATE")
            eligibility = self._check_eligibility(conn, cid)
            existing = conn.execute("SELECT * FROM candidate_trials WHERE candidate_id = ?", (cid,)).fetchone()

            if existing:
                st = str(existing["trial_status"])
                exp_dt = _parse_utc(existing["expires_at"])
                if st == "ACTIVE" and exp_dt is not None and now_dt < exp_dt:
                    # Idempotent: return existing ACTIVE entitlement without resetting timestamps
                    conn.commit()
                    return self._serialize(existing, user_id=user_id, candidate_id=cid, eligibility=eligibility, now_dt=now_dt)
                if st == "ACTIVE" and (exp_dt is None or now_dt >= exp_dt):
                    conn.execute(
                        "UPDATE candidate_trials SET trial_status = 'EXPIRED', version = version + 1, updated_at = ? WHERE trial_id = ?",
                        (now_iso, existing["trial_id"]),
                    )
                    conn.commit()
                    raise CandidateConflictError("Your 7-day free trial has already expired and cannot be restarted.")
                if st in ("EXPIRED", "CANCELLED"):
                    conn.commit()
                    raise CandidateConflictError(f"Trial is {st} and cannot be reactivated.")

            if not eligibility["eligible"]:
                conn.rollback()
                raise CandidateValidationError(
                    "Complete and confirm onboarding before starting your 7-day free trial."
                )

            exp_iso = _fmt_utc(now_dt + timedelta(days=duration))
            tid = f"trl_{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO candidate_trials (
                    trial_id, user_id, candidate_id, trial_status, duration_days,
                    activated_at, expires_at, cancelled_at, version, created_at, updated_at
                )
                VALUES (?, ?, ?, 'ACTIVE', ?, ?, ?, '', 1, ?, ?)
                """,
                (tid, user_id, cid, duration, now_iso, exp_iso, now_iso, now_iso),
            )
            row = conn.execute("SELECT * FROM candidate_trials WHERE trial_id = ?", (tid,)).fetchone()
            conn.commit()
            return self._serialize(row, user_id=user_id, candidate_id=cid, eligibility=eligibility, now_dt=now_dt)
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise
        finally:
            conn.close()
