"""Controlled enums and constants for the Unified Candidate Data Foundation (SJA-002)."""

from __future__ import annotations

VERIFICATION_STATUSES: tuple[str, ...] = (
    "VERIFIED",
    "UNVERIFIED",
    "NEEDS_REVIEW",
    "MISSING",
    "CONFLICTED",
)

VERIFICATION_STATUS_SET: frozenset[str] = frozenset(VERIFICATION_STATUSES)

ACCOUNT_STATUSES: tuple[str, ...] = (
    "ACTIVE",
    "PENDING_VERIFICATION",
    "SUSPENDED",
    "DEACTIVATED",
)

PROFILE_STATUSES: tuple[str, ...] = (
    "DRAFT",
    "INCOMPLETE",
    "COMPLETE",
    "NEEDS_REVIEW",
)

CONTACT_TYPES: tuple[str, ...] = (
    "email",
    "alt_email",
    "phone",
    "alt_phone",
    "linkedin",
    "github",
    "portfolio",
    "other",
)

ADDRESS_TYPES: tuple[str, ...] = (
    "current",
    "permanent",
    "mailing",
    "work",
)

VALUE_TYPES: tuple[str, ...] = (
    "text",
    "integer",
    "decimal",
    "boolean",
    "date",
    "duration_months",
    "currency_amount",
    "enum",
    "structured",
)

PREF_DOMAINS: tuple[str, ...] = (
    "preferred_location",
    "preferred_country",
    "preferred_work_mode",
    "preferred_employment_type",
    "relocation_preference",
)

NOTICE_PERIOD_UNITS: tuple[str, ...] = ("days", "weeks", "months", "immediate")

COMPENSATION_PERIODS: tuple[str, ...] = ("annual", "monthly", "hourly", "daily")

EMPLOYMENT_STATUSES: tuple[str, ...] = (
    "employed",
    "serving_notice",
    "unemployed",
    "student",
    "freelance",
)

DOCUMENT_TYPES: tuple[str, ...] = (
    "resume",
    "cover_letter",
    "transcript",
    "certificate",
    "passport_copy",
    "visa_copy",
    "other",
)

PROVENANCE_SOURCE_TYPES: tuple[str, ...] = (
    "candidate_input",
    "onboarding",
    "resume_import",
    "legacy_migration",
    "system_derived",
    "manual_review",
    "api_import",
)

CONFLICT_RESOLUTION_STATUSES: tuple[str, ...] = (
    "OPEN",
    "RESOLVED_KEEP_EXISTING",
    "RESOLVED_USE_INCOMING",
    "RESOLVED_MANUAL",
    "DISMISSED",
)
