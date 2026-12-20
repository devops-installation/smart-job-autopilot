"""Reusable deterministic normalization, validation, and interval utilities (SJA-002).

Principles:
- Never silently alter candidate-entered data: always preserve ``original_value``.
- Never fabricate missing values; unknown stays None / MISSING.
- Never auto-convert GPA to percentage without a verified institution scale.
- Never double-count overlapping employment periods.
- Never log plaintext sensitive identity values (e.g. passport numbers).
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import date, datetime
import hashlib
import hmac
import os
import re
import secrets
from typing import Any

from .constants import (
    COMPENSATION_PERIODS,
    NOTICE_PERIOD_UNITS,
    VERIFICATION_STATUS_SET,
)


@dataclass
class NormalizedResult:
    original_value: str
    normalized_value: str | None
    valid: bool
    warnings: list[str] = field(default_factory=list)
    error: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
ISO_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")

_COUNTRY_ALIASES: dict[str, tuple[str, str]] = {
    "india": ("India", "IN"),
    "in": ("India", "IN"),
    "ind": ("India", "IN"),
    "united states": ("United States", "US"),
    "united states of america": ("United States", "US"),
    "usa": ("United States", "US"),
    "us": ("United States", "US"),
    "united kingdom": ("United Kingdom", "GB"),
    "uk": ("United Kingdom", "GB"),
    "gb": ("United Kingdom", "GB"),
    "canada": ("Canada", "CA"),
    "ca": ("Canada", "CA"),
    "germany": ("Germany", "DE"),
    "de": ("Germany", "DE"),
    "australia": ("Australia", "AU"),
    "au": ("Australia", "AU"),
    "singapore": ("Singapore", "SG"),
    "sg": ("Singapore", "SG"),
    "uae": ("United Arab Emirates", "AE"),
    "united arab emirates": ("United Arab Emirates", "AE"),
    "ae": ("United Arab Emirates", "AE"),
}

_COUNTRY_DIAL_CODES: dict[str, str] = {
    "IN": "+91",
    "US": "+1",
    "CA": "+1",
    "GB": "+44",
    "DE": "+49",
    "AU": "+61",
    "SG": "+65",
    "AE": "+971",
}

_CURRENCY_ALIASES: dict[str, str] = {
    "rs": "INR",
    "rs.": "INR",
    "rupee": "INR",
    "rupees": "INR",
    "₹": "INR",
    "inr": "INR",
    "usd": "USD",
    "$": "USD",
    "eur": "EUR",
    "€": "EUR",
    "gbp": "GBP",
    "£": "GBP",
    "sgd": "SGD",
    "aed": "AED",
    "cad": "CAD",
    "aud": "AUD",
}

_DATE_FORMATS: tuple[str, ...] = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%d %B %Y",
    "%d %b %Y",
    "%B %d, %Y",
    "%b %d, %Y",
    "%B %Y",
    "%b %Y",
    "%Y-%m",
    "%Y",
)


def normalize_text(raw: str | None) -> str:
    return re.sub(r"\s+", " ", (raw or "").strip())


def normalize_key(raw: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (raw or "").strip().lower()).strip("_")


def normalize_alias(raw: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (raw or "").strip().lower()).strip()


def normalize_verification_status(raw: str | None, *, default: str = "UNVERIFIED") -> str:
    val = (raw or "").strip().upper()
    if val in VERIFICATION_STATUS_SET:
        return val
    legacy_map = {
        "VERIFIED": "VERIFIED",
        "1": "VERIFIED",
        "TRUE": "VERIFIED",
        "APPROVED": "VERIFIED",
        "USER_APPROVED": "VERIFIED",
        "UNVERIFIED": "UNVERIFIED",
        "0": "UNVERIFIED",
        "FALSE": "UNVERIFIED",
        "PENDING": "NEEDS_REVIEW",
        "REVIEW_REQUIRED": "NEEDS_REVIEW",
        "NEEDS_REVIEW": "NEEDS_REVIEW",
        "MISSING": "MISSING",
        "CONFLICT": "CONFLICTED",
        "CONFLICTED": "CONFLICTED",
    }
    return legacy_map.get(val, default)


def normalize_email(raw: str | None) -> NormalizedResult:
    original = (raw or "").strip()
    if not original:
        return NormalizedResult(original_value="", normalized_value=None, valid=False, error="Email is required")
    lowered = original.lower()
    if not EMAIL_RE.match(lowered):
        return NormalizedResult(original_value=original, normalized_value=None, valid=False, error="Invalid email format")
    warnings = []
    if original != lowered:
        warnings.append("Email normalized to lowercase; original preserved.")
    return NormalizedResult(original_value=original, normalized_value=lowered, valid=True, warnings=warnings)


def normalize_phone(raw: str | None, *, default_country_code: str = "") -> NormalizedResult:
    original = (raw or "").strip()
    if not original:
        return NormalizedResult(original_value="", normalized_value=None, valid=False, error="Phone number is required")
    if re.search(r"[A-Za-z]", original):
        return NormalizedResult(original_value=original, normalized_value=None, valid=False, error="Phone number contains letters")

    compact = re.sub(r"[\s\-\(\)\.]+", "", original)
    if compact.startswith("00"):
        compact = "+" + compact[2:]

    if compact.startswith("+"):
        digits = compact[1:]
        if not digits.isdigit() or not (7 <= len(digits) <= 15):
            return NormalizedResult(original_value=original, normalized_value=None, valid=False, error="Invalid E.164 phone length")
        return NormalizedResult(
            original_value=original,
            normalized_value=f"+{digits}",
            valid=True,
            metadata={"e164": f"+{digits}", "digits_only": digits},
        )

    digits = re.sub(r"\D+", "", compact)
    if not (7 <= len(digits) <= 15):
        return NormalizedResult(original_value=original, normalized_value=None, valid=False, error="Phone number must have 7 to 15 digits")

    cc = (default_country_code or "").strip()
    if cc and cc.upper() in _COUNTRY_DIAL_CODES:
        cc = _COUNTRY_DIAL_CODES[cc.upper()]
    if cc and not cc.startswith("+") and cc.isdigit():
        cc = f"+{cc}"

    if cc:
        cc_digits = re.sub(r"\D+", "", cc)
        national = digits.lstrip("0") if len(digits) > 10 else digits
        e164 = f"+{cc_digits}{national}"
        return NormalizedResult(
            original_value=original,
            normalized_value=e164,
            valid=True,
            metadata={"country_code": f"+{cc_digits}", "national_number": national, "e164": e164},
        )
    return NormalizedResult(
        original_value=original,
        normalized_value=digits,
        valid=True,
        warnings=["No country code supplied; stored without E.164 prefix."],
        metadata={"national_number": digits},
    )


def normalize_country(raw: str | None) -> NormalizedResult:
    original = normalize_text(raw)
    if not original:
        return NormalizedResult(original_value="", normalized_value=None, valid=False, error="Country is empty")
    hit = _COUNTRY_ALIASES.get(original.lower())
    if hit:
        canonical_name, iso2 = hit
        warnings = []
        if original != canonical_name:
            warnings.append(f"Country normalized from '{original}' to '{canonical_name}'.")
        return NormalizedResult(
            original_value=original,
            normalized_value=canonical_name,
            valid=True,
            warnings=warnings,
            metadata={"iso2": iso2},
        )
    return NormalizedResult(
        original_value=original,
        normalized_value=original,
        valid=True,
        warnings=["Unrecognized country alias; original value preserved."],
    )


def normalize_date(raw: str | None, *, allow_partial: bool = True) -> NormalizedResult:
    original = (raw or "").strip()
    if not original:
        return NormalizedResult(original_value="", normalized_value=None, valid=True, metadata={"precision": "missing"})
    if original.lower() in ("present", "current", "till date", "ongoing"):
        return NormalizedResult(original_value=original, normalized_value="PRESENT", valid=True, metadata={"precision": "present"})

    for fmt in _DATE_FORMATS:
        try:
            dt = datetime.strptime(original, fmt).date()
        except ValueError:
            continue
        if fmt == "%Y":
            if not allow_partial:
                return NormalizedResult(original_value=original, normalized_value=None, valid=False, error="Full YYYY-MM-DD date required")
            return NormalizedResult(original_value=original, normalized_value=f"{dt.year:04d}", valid=True, metadata={"precision": "year"})
        if fmt in ("%B %Y", "%b %Y", "%Y-%m"):
            if not allow_partial:
                return NormalizedResult(original_value=original, normalized_value=None, valid=False, error="Full YYYY-MM-DD date required")
            return NormalizedResult(original_value=original, normalized_value=f"{dt.year:04d}-{dt.month:02d}", valid=True, metadata={"precision": "month"})
        return NormalizedResult(original_value=original, normalized_value=dt.isoformat(), valid=True, metadata={"precision": "day"})

    return NormalizedResult(original_value=original, normalized_value=None, valid=False, error=f"Unparseable date: '{original}'")


def parse_date_bounds(raw: str | None, *, is_end: bool = False, reference_date: date | None = None) -> date | None:
    """Convert ISO full/partial date or PRESENT to a concrete date for overlap-safe math."""
    res = normalize_date(raw, allow_partial=True)
    if not res.valid or not res.normalized_value:
        return None
    if res.normalized_value == "PRESENT":
        return reference_date or date.today()
    prec = res.metadata.get("precision")
    if prec == "day":
        return date.fromisoformat(res.normalized_value)
    if prec == "month":
        y, m = (int(p) for p in res.normalized_value.split("-"))
        if is_end:
            if m == 12:
                return date(y, 12, 31)
            return date(y, m + 1, 1)
        return date(y, m, 1)
    if prec == "year":
        y = int(res.normalized_value)
        return date(y, 12, 31) if is_end else date(y, 1, 1)
    return None


def validate_date_range(start_raw: str | None, end_raw: str | None, *, is_current: bool = False) -> tuple[NormalizedResult, NormalizedResult, str]:
    s_res = normalize_date(start_raw)
    if not s_res.valid:
        return s_res, normalize_date(end_raw), s_res.error
    e_res = normalize_date("PRESENT" if is_current and not end_raw else end_raw)
    if not e_res.valid:
        return s_res, e_res, e_res.error
    if s_res.normalized_value and e_res.normalized_value and e_res.normalized_value != "PRESENT":
        s_dt = parse_date_bounds(s_res.normalized_value, is_end=False)
        e_dt = parse_date_bounds(e_res.normalized_value, is_end=True)
        if s_dt and e_dt and e_dt < s_dt:
            return s_res, e_res, "End date cannot be earlier than start date"
    return s_res, e_res, ""


def calculate_non_overlapping_experience(
    periods: list[dict[str, Any]],
    *,
    reference_date: date | None = None,
) -> dict[str, Any]:
    """Calculate total experience by merging overlapping employment intervals.

    Returns exact merged days, approximate months/years, merged intervals, and any skipped invalid rows.
    """
    ref = reference_date or date.today()
    intervals: list[tuple[date, date]] = []
    skipped: list[dict[str, Any]] = []
    for item in periods:
        s_dt = parse_date_bounds(item.get("start_date"), is_end=False, reference_date=ref)
        is_curr = bool(item.get("is_current") or item.get("currently_working"))
        e_raw = item.get("end_date") or ("PRESENT" if is_curr else "")
        e_dt = parse_date_bounds(e_raw, is_end=True, reference_date=ref)
        if not s_dt or not e_dt or e_dt < s_dt:
            skipped.append({"record_id": item.get("record_id", ""), "reason": "missing_or_invalid_dates"})
            continue
        intervals.append((s_dt, e_dt))

    if not intervals:
        return {
            "total_days": 0,
            "total_months": 0.0,
            "total_years": 0.0,
            "merged_intervals": [],
            "overlap_policy": "union_merge_no_double_count",
            "skipped_records": skipped,
        }

    intervals.sort(key=lambda pair: (pair[0], pair[1]))
    merged: list[tuple[date, date]] = [intervals[0]]
    for s_dt, e_dt in intervals[1:]:
        prev_s, prev_e = merged[-1]
        if s_dt <= prev_e:
            merged[-1] = (prev_s, max(prev_e, e_dt))
        else:
            merged.append((s_dt, e_dt))

    total_days = sum((e - s).days for s, e in merged)
    total_months = round(total_days / 30.4375, 2)
    total_years = round(total_days / 365.25, 2)
    return {
        "total_days": total_days,
        "total_months": total_months,
        "total_years": total_years,
        "merged_intervals": [{"start": s.isoformat(), "end": e.isoformat()} for s, e in merged],
        "overlap_policy": "union_merge_no_double_count",
        "skipped_records": skipped,
    }


def normalize_currency(raw: str | None) -> NormalizedResult:
    original = (raw or "").strip()
    if not original:
        return NormalizedResult(original_value="", normalized_value=None, valid=False, error="Currency is required")
    key = original.lower()
    if key in _CURRENCY_ALIASES:
        return NormalizedResult(original_value=original, normalized_value=_CURRENCY_ALIASES[key], valid=True)
    upper = original.upper()
    if ISO_CURRENCY_RE.match(upper):
        return NormalizedResult(original_value=original, normalized_value=upper, valid=True)
    return NormalizedResult(original_value=original, normalized_value=None, valid=False, error=f"Unsupported currency code: '{original}'")


def normalize_compensation_period(raw: str | None) -> NormalizedResult:
    original = (raw or "").strip()
    low = original.lower()
    if low in COMPENSATION_PERIODS:
        return NormalizedResult(original_value=original, normalized_value=low, valid=True)
    alias_map = {
        "year": "annual",
        "yearly": "annual",
        "per year": "annual",
        "p.a.": "annual",
        "pa": "annual",
        "month": "monthly",
        "per month": "monthly",
        "hour": "hourly",
        "per hour": "hourly",
        "day": "daily",
        "per day": "daily",
    }
    if low in alias_map:
        return NormalizedResult(original_value=original, normalized_value=alias_map[low], valid=True)
    return NormalizedResult(original_value=original, normalized_value=None, valid=False, error=f"Unsupported compensation period: '{original}'")


def normalize_notice_period_unit(raw: str | None) -> NormalizedResult:
    original = (raw or "").strip()
    low = original.lower()
    if low in NOTICE_PERIOD_UNITS:
        return NormalizedResult(original_value=original, normalized_value=low, valid=True)
    aliases = {"day": "days", "d": "days", "week": "weeks", "w": "weeks", "month": "months", "m": "months"}
    if low in aliases:
        return NormalizedResult(original_value=original, normalized_value=aliases[low], valid=True)
    return NormalizedResult(original_value=original, normalized_value=None, valid=False, error=f"Unsupported notice period unit: '{original}'")


def normalize_skill_name(raw: str | None) -> NormalizedResult:
    original = normalize_text(raw)
    if not original:
        return NormalizedResult(original_value="", normalized_value=None, valid=False, error="Skill name is required")
    alias_map = {
        "k8s": "kubernetes",
        "aws": "aws",
        "amazon web services": "aws",
        "gcp": "gcp",
        "google cloud": "gcp",
        "google cloud platform": "gcp",
        "azure": "azure",
        "microsoft azure": "azure",
        "js": "javascript",
        "ts": "typescript",
        "py": "python",
        "postgres": "postgresql",
        "pgsql": "postgresql",
    }
    low = original.lower()
    norm = alias_map.get(low, re.sub(r"\s+", " ", low))
    return NormalizedResult(original_value=original, normalized_value=norm, valid=True, metadata={"display_name": original})


def validate_grade(grade_type: str | None, grade_value: str | None) -> NormalizedResult:
    """Validate academic grade WITHOUT auto-converting GPA to percentage."""
    gt = (grade_type or "").strip().lower()
    gv = (grade_value or "").strip()
    if not gv:
        return NormalizedResult(original_value="", normalized_value=None, valid=True, metadata={"grade_type": gt, "converted": False})
    if not gt:
        return NormalizedResult(
            original_value=gv,
            normalized_value=gv,
            valid=True,
            warnings=["No grade_type specified; stored verbatim without conversion."],
            metadata={"grade_type": "", "converted": False},
        )
    if gt in ("percentage", "%"):
        m = re.match(r"^(\d+(?:\.\d+)?)\s*%?$", gv)
        if not m or not (0.0 <= float(m.group(1)) <= 100.0):
            return NormalizedResult(original_value=gv, normalized_value=None, valid=False, error="Percentage must be between 0 and 100")
        return NormalizedResult(original_value=gv, normalized_value=f"{float(m.group(1)):g}", valid=True, metadata={"grade_type": "percentage", "converted": False})
    if gt in ("cgpa_10", "gpa_10"):
        m = re.match(r"^(\d+(?:\.\d+)?)$", gv)
        if not m or not (0.0 <= float(m.group(1)) <= 10.0):
            return NormalizedResult(original_value=gv, normalized_value=None, valid=False, error="10-point GPA must be between 0 and 10")
        return NormalizedResult(original_value=gv, normalized_value=f"{float(m.group(1)):g}", valid=True, metadata={"grade_type": gt, "converted": False})
    if gt in ("gpa_4", "cgpa_4"):
        m = re.match(r"^(\d+(?:\.\d+)?)$", gv)
        if not m or not (0.0 <= float(m.group(1)) <= 4.0):
            return NormalizedResult(original_value=gv, normalized_value=None, valid=False, error="4-point GPA must be between 0 and 4")
        return NormalizedResult(original_value=gv, normalized_value=f"{float(m.group(1)):g}", valid=True, metadata={"grade_type": gt, "converted": False})
    return NormalizedResult(original_value=gv, normalized_value=gv, valid=True, metadata={"grade_type": gt, "converted": False})


def mask_sensitive(raw: str | None, *, visible_tail: int = 4) -> str:
    val = (raw or "").strip()
    if not val:
        return ""
    if len(val) <= visible_tail:
        return "*" * len(val)
    return ("*" * (len(val) - visible_tail)) + val[-visible_tail:]


def _derive_stream_key(master_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(master_key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


_DEV_FALLBACK_DATA_KEY = "sja-dev-data-key-change-in-production-32b"


def _is_production_like_env() -> bool:
    env = (os.getenv("SJA_ENV") or os.getenv("ENVIRONMENT") or os.getenv("APP_ENV") or "development").strip().lower()
    return env in ("production", "prod", "staging")


def _get_data_encryption_key() -> bytes:
    """Resolve active data encryption key.

    Fails closed in production/staging if ``SJA_DATA_KEY`` is missing, shorter than 32 chars,
    or equals the local development fallback string.
    Note: stdlib SHA-256 CTR + HMAC-SHA256 Encrypt-then-MAC is for LOCAL DEVELOPMENT ONLY.
    Production deployments MUST use KMS / envelope encryption (e.g. AWS KMS or GCP KMS + AES-256-GCM).
    """
    raw = os.getenv("SJA_DATA_KEY", "").strip()
    if _is_production_like_env():
        if not raw or len(raw) < 32 or raw == _DEV_FALLBACK_DATA_KEY:
            raise RuntimeError("SJA_DATA_KEY must be explicitly configured (>= 32 chars, non-default) in production/staging")
        return hashlib.sha256(raw.encode("utf-8")).digest()
    if not raw:
        raw = os.getenv("SJA_SECRET_KEY", "").strip() or _DEV_FALLBACK_DATA_KEY
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _get_decryption_keys() -> list[bytes]:
    """Return active key followed by optional previous keys (``SJA_DATA_KEY_PREVIOUS``) for rotation."""
    keys = [_get_data_encryption_key()]
    prev_raw = os.getenv("SJA_DATA_KEY_PREVIOUS", "").strip()
    if prev_raw:
        for part in prev_raw.split(","):
            k = part.strip()
            if k:
                keys.append(hashlib.sha256(k.encode("utf-8")).digest())
    return keys


def get_encryption_key_status() -> dict[str, Any]:
    """Safe diagnostic metadata without exposing any key material."""
    raw = os.getenv("SJA_DATA_KEY", "").strip()
    prod_like = _is_production_like_env()
    using_fallback = not raw or raw == _DEV_FALLBACK_DATA_KEY
    prev_count = len([p for p in os.getenv("SJA_DATA_KEY_PREVIOUS", "").split(",") if p.strip()])
    return {
        "environment_is_production_like": prod_like,
        "explicit_data_key_configured": bool(raw) and raw != _DEV_FALLBACK_DATA_KEY,
        "using_dev_fallback": using_fallback and not prod_like,
        "previous_keys_configured": prev_count,
        "algorithm": "stdlib-ctr-hmac-sha256-dev-only",
        "production_ready": False,
    }


def encrypt_sensitive(plaintext: str | None) -> str:
    """Encrypt sensitive identity value (stdlib Encrypt-then-MAC for local dev; use KMS/envelope encryption in prod)."""
    val = (plaintext or "").strip()
    if not val:
        return ""
    key = _get_data_encryption_key()
    nonce = secrets.token_bytes(16)
    pt = val.encode("utf-8")
    stream = _derive_stream_key(key, nonce, len(pt))
    ct = bytes(a ^ b for a, b in zip(pt, stream))
    tag = hmac.new(key, nonce + ct, hashlib.sha256).digest()
    return "enc1:" + base64.urlsafe_b64encode(nonce + tag + ct).decode("ascii")


def decrypt_sensitive(token: str | None) -> str:
    val = (token or "").strip()
    if not val or not val.startswith("enc1:"):
        return ""
    raw = base64.urlsafe_b64decode(val[5:].encode("ascii"))
    if len(raw) < 48:
        raise ValueError("Sensitive ciphertext is truncated")
    nonce, tag, ct = raw[:16], raw[16:48], raw[48:]
    for key in _get_decryption_keys():
        expected = hmac.new(key, nonce + ct, hashlib.sha256).digest()
        if hmac.compare_digest(tag, expected):
            stream = _derive_stream_key(key, nonce, len(ct))
            return bytes(a ^ b for a, b in zip(ct, stream)).decode("utf-8")
    raise ValueError("Sensitive value integrity check failed")
