"""Multi-user authentication, scrypt password hashing, token rotation, and tenant dependencies."""

from __future__ import annotations

import base64
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from typing import Any
import uuid

from fastapi import Depends, HTTPException, Header

import db
from db_config import get_security_config

IST = timezone(timedelta(hours=5, minutes=30))

# Documented target registration password policy for SJA-003 UI/onboarding activation:
# Enforce during SJA-003 (kept separate from current dev baseline so existing auth tests remain intact).
PASSWORD_POLICY_SJA003: dict[str, Any] = {
    "min_length": 12,
    "require_uppercase": True,
    "require_lowercase": True,
    "require_digit": True,
    "require_special": True,
    "require_confirmation_match": True,
    "reject_common_passwords": True,
}


def _is_account_active(user: dict[str, Any] | sqlite3.Row | None) -> bool:
    if not user:
        return False
    d = dict(user)
    if int(d.get("is_active") if d.get("is_active") is not None else 1) != 1:
        return False
    status = str(d.get("account_status") or "ACTIVE").strip().upper()
    return status == "ACTIVE"


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        parts = (stored_hash or "").split("$")
        if len(parts) != 6 or parts[0] != "scrypt":
            return False
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = base64.b64decode(parts[4])
        expected = base64.b64decode(parts[5])
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=len(expected))
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(s: str) -> bytes:
    pad = "=" * ((4 - len(s) % 4) % 4)
    return base64.urlsafe_b64decode(s + pad)


def create_access_token(user: dict[str, Any]) -> str:
    cfg = get_security_config()
    now = int(datetime.now(timezone.utc).timestamp())
    exp = now + cfg["access_token_expire_minutes"] * 60
    payload = {
        "sub": user["user_id"],
        "email": user["email"],
        "username": user["username"],
        "role": user.get("role", "user"),
        "iat": now,
        "exp": exp,
        "jti": uuid.uuid4().hex[:12],
    }
    body = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = _b64url(hmac.new(cfg["secret_key"].encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest())
    return f"{body}.{sig}"


def decode_access_token(token: str) -> dict[str, Any]:
    cfg = get_security_config()
    try:
        body, sig = token.strip().split(".", 1)
        expected_sig = _b64url(hmac.new(cfg["secret_key"].encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected_sig):
            raise ValueError("Invalid token signature")
        payload = json.loads(_b64url_decode(body).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(datetime.now(timezone.utc).timestamp()):
            raise ValueError("Token expired")
        return payload
    except Exception as exc:
        raise HTTPException(status_code=401, detail=f"Invalid or expired access token: {exc}")


def _hash_refresh(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


_COMMON_PASSWORDS: frozenset[str] = frozenset({
    "password123!",
    "password1234!",
    "welcome12345!",
    "qwerty123456!",
    "admin1234567!",
    "letmein12345!",
    "changeme1234!",
    "test12345678!",
    "smartjob1234!",
})


def validate_registration_password(password: str, confirm_password: str | None = None) -> list[str]:
    errors: list[str] = []
    pw = password or ""
    if len(pw) < 12:
        errors.append("Password must be at least 12 characters long.")
    if not any(ch.isupper() for ch in pw):
        errors.append("Password must include at least one uppercase letter.")
    if not any(ch.islower() for ch in pw):
        errors.append("Password must include at least one lowercase letter.")
    if not any(ch.isdigit() for ch in pw):
        errors.append("Password must include at least one number.")
    if not any(not ch.isalnum() for ch in pw):
        errors.append("Password must include at least one special character.")
    if pw.lower() in _COMMON_PASSWORDS:
        errors.append("This password is too common; choose a stronger password.")
    if confirm_password is not None and pw != confirm_password:
        errors.append("Password and confirmation do not match.")
    return errors


def register_user(
    *,
    email: str,
    username: str,
    password: str,
    full_name: str = "",
    mobile_number: str = "",
    confirm_password: str | None = None,
    enforce_strong_policy: bool = False,
) -> dict[str, Any]:
    field_errors: dict[str, str] = {}
    email_clean = (email or "").strip().lower()
    user_clean = (username or "").strip().lower()
    full_clean = (full_name or "").strip()
    mobile_clean = (mobile_number or "").strip()

    if not email_clean or "@" not in email_clean or "." not in email_clean.split("@")[-1]:
        field_errors["email"] = "Valid email is required."
    if not user_clean or len(user_clean) < 3:
        field_errors["username"] = "Username must be at least 3 characters."

    if enforce_strong_policy:
        pw_errors = validate_registration_password(password, confirm_password)
        if pw_errors:
            field_errors["password"] = " ".join(pw_errors)
            if confirm_password is not None and password != confirm_password:
                field_errors["confirm_password"] = "Password and confirmation do not match."
    else:
        if not password or len(password) < 8:
            field_errors["password"] = "Password must be at least 8 characters."
        if confirm_password is not None and password != confirm_password:
            field_errors["confirm_password"] = "Password and confirmation do not match."

    if field_errors:
        msg = " ".join(field_errors.values())
        raise HTTPException(status_code=400, detail={"message": msg, "field_errors": field_errors})

    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    user_id = f"usr_{uuid.uuid4().hex[:12]}"
    pw_hash = hash_password(password)
    try:
        with closing(sqlite3.connect(db.DB_PATH)) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            existing_email = conn.execute("SELECT 1 FROM users WHERE email = ?", (email_clean,)).fetchone()
            if existing_email:
                raise HTTPException(status_code=409, detail={"message": "Email already registered.", "field_errors": {"email": "Email already registered."}})
            existing_user = conn.execute("SELECT 1 FROM users WHERE username = ?", (user_clean,)).fetchone()
            if existing_user:
                raise HTTPException(status_code=409, detail={"message": "Username already registered.", "field_errors": {"username": "Username already registered."}})
            conn.execute(
                """
                INSERT INTO users (
                    user_id, email, username, password_hash, full_name,
                    mobile_number, account_status, role, is_active,
                    failed_login_attempts, locked_until, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 'ACTIVE', 'user', 1, 0, '', ?, ?)
                """,
                (user_id, email_clean, user_clean, pw_hash, full_clean, mobile_clean, now, now),
            )
            conn.commit()
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail={"message": "Email or username already registered.", "field_errors": {"email": "Duplicate account detected."}})

    # Provision the 1:1 unified candidate_profile automatically (never creates duplicate profiles)
    try:
        from candidate.services import CandidateIdentityService, CandidateProfileService

        identity = CandidateIdentityService()
        profile = identity.get_or_create_profile(user_id, defaults={"full_name": full_clean, "display_name": full_clean})
        if email_clean or mobile_clean:
            svc = CandidateProfileService(identity=identity)
            if email_clean:
                svc.add_contact(user_id, contact_type="email", contact_value=email_clean, is_primary=True, source_type="onboarding")
            if mobile_clean:
                try:
                    svc.add_contact(user_id, contact_type="phone", contact_value=mobile_clean, is_primary=True, source_type="onboarding")
                except Exception:
                    pass
    except Exception:
        pass

    return {
        "user_id": user_id,
        "email": email_clean,
        "username": user_clean,
        "full_name": full_clean,
        "mobile_number": mobile_clean,
        "role": "user",
    }


def _issue_session_tokens(user: dict[str, Any], device_name: str = "web") -> dict[str, Any]:
    cfg = get_security_config()
    access_token = create_access_token(user)
    raw_refresh = f"rt_{secrets.token_urlsafe(32)}"
    token_id = f"tok_{uuid.uuid4().hex[:12]}"
    now = datetime.now(timezone.utc)
    expires_at = (now + timedelta(days=cfg["refresh_token_expire_days"])).isoformat()
    with closing(sqlite3.connect(db.DB_PATH)) as conn:
        conn.execute(
            """
            INSERT INTO refresh_tokens (token_id, user_id, token_hash, device_name, expires_at, revoked, created_at)
            VALUES (?, ?, ?, ?, ?, 0, ?)
            """,
            (token_id, user["user_id"], _hash_refresh(raw_refresh), device_name, expires_at, now.isoformat()),
        )
        conn.commit()
    return {
        "access_token": access_token,
        "refresh_token": raw_refresh,
        "token_type": "bearer",
        "expires_in": cfg["access_token_expire_minutes"] * 60,
        "user": {
            "user_id": user["user_id"],
            "email": user["email"],
            "username": user["username"],
            "full_name": user.get("full_name", ""),
            "role": user.get("role", "user"),
        },
    }


def authenticate_user(*, identifier: str, password: str, device_name: str = "web") -> dict[str, Any]:
    ident = (identifier or "").strip().lower()
    cfg = get_security_config()
    now_utc = datetime.now(timezone.utc)
    with closing(sqlite3.connect(db.DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM users WHERE email = ? OR username = ?",
            (ident, ident),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=401, detail="Invalid credentials")
        user = dict(row)
        if user.get("locked_until"):
            try:
                if datetime.fromisoformat(user["locked_until"]) > now_utc:
                    raise HTTPException(status_code=429, detail="Account temporarily locked due to failed logins")
            except ValueError:
                pass
        if not verify_password(password or "", user["password_hash"]):
            fails = int(user.get("failed_login_attempts") or 0) + 1
            locked_until = ""
            if fails >= cfg["max_failed_logins"]:
                locked_until = (now_utc + timedelta(minutes=cfg["lockout_minutes"])).isoformat()
            conn.execute(
                "UPDATE users SET failed_login_attempts = ?, locked_until = ? WHERE user_id = ?",
                (fails, locked_until, user["user_id"]),
            )
            conn.commit()
            raise HTTPException(status_code=401, detail="Invalid credentials")
        if not _is_account_active(user):
            raise HTTPException(status_code=403, detail="Account is disabled or suspended")
        conn.execute(
            "UPDATE users SET failed_login_attempts = 0, locked_until = '' WHERE user_id = ?",
            (user["user_id"],),
        )
        conn.commit()
    return _issue_session_tokens(user, device_name=device_name)


def refresh_session(refresh_token: str, device_name: str = "web") -> dict[str, Any]:
    h = _hash_refresh(refresh_token or "")
    now_utc = datetime.now(timezone.utc)
    with closing(sqlite3.connect(db.DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM refresh_tokens WHERE token_hash = ?", (h,)).fetchone()
        if not row or int(row["revoked"]) == 1:
            raise HTTPException(status_code=401, detail="Refresh token invalid or revoked")
        if datetime.fromisoformat(row["expires_at"]) < now_utc:
            raise HTTPException(status_code=401, detail="Refresh token expired")
        conn.execute("UPDATE refresh_tokens SET revoked = 1 WHERE token_id = ?", (row["token_id"],))
        user_row = conn.execute("SELECT * FROM users WHERE user_id = ?", (row["user_id"],)).fetchone()
        conn.commit()
        if not user_row:
            raise HTTPException(status_code=401, detail="User not found")
        if not _is_account_active(user_row):
            raise HTTPException(status_code=403, detail="Account is disabled or suspended")
        user = dict(user_row)
    return _issue_session_tokens(user, device_name=device_name)


def revoke_refresh_token(refresh_token: str) -> None:
    h = _hash_refresh(refresh_token or "")
    with closing(sqlite3.connect(db.DB_PATH)) as conn:
        conn.execute("UPDATE refresh_tokens SET revoked = 1 WHERE token_hash = ?", (h,))
        conn.commit()


def change_user_password(user_id: str, current_password: str, new_password: str) -> None:
    if not new_password or len(new_password) < 8:
        raise HTTPException(status_code=400, detail="New password must be at least 8 characters")
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    with closing(sqlite3.connect(db.DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        if not row or not verify_password(current_password, row["password_hash"]):
            raise HTTPException(status_code=401, detail="Current password is incorrect")
        conn.execute(
            "UPDATE users SET password_hash = ?, updated_at = ? WHERE user_id = ?",
            (hash_password(new_password), now, user_id),
        )
        conn.execute("UPDATE refresh_tokens SET revoked = 1 WHERE user_id = ?", (user_id,))
        conn.commit()


def get_current_user(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Authentication required")
    token = authorization.split(" ", 1)[1].strip()
    payload = decode_access_token(token)
    with closing(sqlite3.connect(db.DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        user_row = conn.execute("SELECT user_id, email, username, full_name, role, is_active, account_status FROM users WHERE user_id = ?", (payload["sub"],)).fetchone()
    if user_row and not _is_account_active(user_row):
        raise HTTPException(status_code=403, detail="Account is disabled or suspended")
    if not user_row:
        raise HTTPException(status_code=401, detail="User account no longer exists")
    return {
        "user_id": payload["sub"],
        "email": payload.get("email", ""),
        "username": payload.get("username", ""),
        "full_name": user_row["full_name"] or "",
        "role": payload.get("role", "user"),
    }


def get_optional_user(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Allows local single-user dev mode when unauthenticated, or strictly enforces Bearer token when supplied."""
    if authorization and authorization.lower().startswith("bearer "):
        return get_current_user(authorization)
    if os.getenv("SJA_REQUIRE_AUTH", "false").lower() == "true":
        raise HTTPException(status_code=401, detail="Authentication required")
    return {"user_id": "user_owner", "email": "owner@local", "username": "owner", "role": "owner"}
