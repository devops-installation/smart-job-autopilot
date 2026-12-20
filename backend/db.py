import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
import requests

DB_PATH = Path(__file__).resolve().parent / "naukri_applier.db"
PROFILE_PATH = Path(__file__).resolve().parent / "profile_data.json"
IST = timezone(timedelta(hours=5, minutes=30))

QA_EXTRA_COLUMNS = {
    "category": "TEXT DEFAULT 'custom_screening'",
    "company": "TEXT DEFAULT ''",
    "job_title": "TEXT DEFAULT ''",
    "answer_source": "TEXT DEFAULT 'ai_generated'",
    "generation_timestamp": "TEXT DEFAULT ''",
    "execution_status": "TEXT DEFAULT 'generated'",
    "profile_version": "TEXT DEFAULT ''",
    "verification_status": "TEXT DEFAULT 'unverified'",
    "usage_count": "INTEGER DEFAULT 1",
    "question_id": "TEXT DEFAULT ''",
    "canonical_question": "TEXT DEFAULT ''",
    "canonical_fact_key": "TEXT DEFAULT ''",
    "keywords_json": "TEXT DEFAULT '[]'",
    "aliases_json": "TEXT DEFAULT '[]'",
    "expected_answer_type": "TEXT DEFAULT 'text'",
    "confidence": "REAL DEFAULT 0.0",
    "portal": "TEXT DEFAULT ''",
    "job_url": "TEXT DEFAULT ''",
    "control_type": "TEXT DEFAULT ''",
    "semantic_answer_type": "TEXT DEFAULT 'text'",
    "available_options_json": "TEXT DEFAULT '[]'",
    "capture_source": "TEXT DEFAULT ''",
    "snapshot_id": "TEXT DEFAULT ''",
}

ANSWER_FORMATS_SEED = [
    ("text", "Plain Text", "Concise single-line text", "Cloud Engineer - Assistant Manager"),
    ("textarea", "Long Text", "Multi-sentence plain text", "5 years of AWS/Kubernetes experience."),
    ("integer", "Whole Integer", "Digits only without units or decimals", "16"),
    ("decimal", "Decimal Number", "Numeric decimal value", "6.7"),
    ("currency", "Currency / Salary", "Salary text or converted numeric amount", "16 LPA"),
    ("annual_salary", "Annual INR Salary", "Annual rupees integer", "1600000"),
    ("monthly_salary", "Monthly INR Salary", "Monthly rupees integer", "133333"),
    ("date", "Calendar Date", "ISO YYYY-MM-DD, DD/MM/YYYY, or Month DD YYYY", "2025-12-10"),
    ("date_part", "Date Component", "Separate Day, Month, or Year value", "December"),
    ("boolean", "Boolean Yes/No", "Yes or No option", "Yes"),
    ("radio", "Radio Option", "Exact label match from radio group", "Immediate"),
    ("checkbox", "Checkbox Selection", "Verified matching option only", "Pune, Maharashtra"),
    ("select", "Native Dropdown", "Exact label from <select>", "India"),
    ("custom_dropdown", "Custom Dropdown", "Exact label from [role=option]", "+91"),
]

FIELD_FORMAT_RULES_SEED = [
    ("ctc_lpa_number", "last_drawn_ctc", "*", "number", r"\b(lpa|lac|lakh)\b", "integer"),
    ("ctc_inr_annual", "last_drawn_ctc", "*", "number", r"\b(inr|rupees|rs|annual)\b", "annual_salary"),
    ("ctc_lpa_text", "last_drawn_ctc", "*", "text", r"\b(ctc|salary|compensation)\b", "currency"),
    ("exp_ctc_lpa_number", "expected_ctc", "*", "number", r"\b(lpa|lac|lakh)\b", "integer"),
    ("exp_ctc_inr_annual", "expected_ctc", "*", "number", r"\b(inr|rupees|rs|annual)\b", "annual_salary"),
    ("lwd_iso_date", "last_working_day", "*", "date", r"\b(lwd|last working day|relieving)\b", "date"),
    ("dob_iso_date", "date_of_birth", "*", "date", r"\b(dob|date of birth|birth)\b", "date"),
    ("age_integer", "age", "*", "number", r"\bage\b", "integer"),
]

CANONICAL_CONCEPTS_SEED = [
    {
        "fact_key": "last_working_day",
        "category": "last_working_day",
        "expected_answer_type": "date",
        "canonical_question": "What is your last working day?",
        "aliases": [
            "What is your last working day?",
            "What is your LWD?",
            "Please provide your relieving date.",
            "When did you leave your previous employer?",
            "What is your last working day if serving notice period?",
            "Relieving date",
        ],
        "keywords": ["last working day", "lwd", "relieving date", "relieved", "last date", "leave employer"],
    },
    {
        "fact_key": "date_of_birth",
        "category": "personal_profile",
        "expected_answer_type": "date",
        "canonical_question": "What is your date of birth?",
        "aliases": [
            "What is your date of birth?",
            "Date of Birth",
            "DOB",
            "Please enter your birth date",
            "DOB as per legal document",
        ],
        "keywords": ["date of birth", "dob", "birth date", "birthday"],
    },
    {
        "fact_key": "age",
        "category": "personal_profile",
        "expected_answer_type": "integer",
        "canonical_question": "What is your current age in years?",
        "aliases": [
            "What is your age?",
            "How old are you?",
            "Age in years",
            "Current age",
        ],
        "keywords": ["age", "how old", "years old", "current age"],
    },
    {
        "fact_key": "last_drawn_ctc",
        "category": "ctc_current",
        "expected_answer_type": "currency",
        "canonical_question": "What is your current / last drawn annual CTC?",
        "aliases": [
            "What is your current CTC?",
            "What is your current CTC in Lacs per annum?",
            "What is your last drawn CTC?",
            "What is your current annual salary?",
            "Present salary / compensation",
        ],
        "keywords": ["current ctc", "last drawn ctc", "current salary", "present ctc", "current annual salary", "current compensation"],
    },
    {
        "fact_key": "expected_ctc",
        "category": "ctc_expected",
        "expected_answer_type": "currency",
        "canonical_question": "What is your expected annual CTC?",
        "aliases": [
            "What is your expected CTC?",
            "What is your expected CTC in Lacs per annum?",
            "How much annual salary are you expecting?",
            "Expected annual compensation",
            "Desired salary",
        ],
        "keywords": ["expected ctc", "expected salary", "expecting salary", "expected compensation", "desired ctc"],
    },
    {
        "fact_key": "employment_status",
        "category": "personal_profile",
        "expected_answer_type": "text",
        "canonical_question": "What is your current employment status?",
        "aliases": [
            "What is your current employment status?",
            "Are you currently employed?",
            "Present employment status",
        ],
        "keywords": ["employment status", "currently employed", "currently working"],
    },
    {
        "fact_key": "last_employer",
        "category": "personal_profile",
        "expected_answer_type": "text",
        "canonical_question": "What is your current or last employer name?",
        "aliases": [
            "What is your current company?",
            "What is your last employer?",
            "Previous company / employer name",
        ],
        "keywords": ["last employer", "current company", "previous company", "employer", "organization"],
    },
    {
        "fact_key": "last_designation",
        "category": "personal_profile",
        "expected_answer_type": "text",
        "canonical_question": "What is your current or last job designation?",
        "aliases": [
            "What is your current title?",
            "What is your last designation?",
            "Current job title / role",
        ],
        "keywords": ["last designation", "current title", "job title", "designation", "current role"],
    },
    {
        "fact_key": "notice_period_days",
        "category": "notice_period",
        "expected_answer_type": "radio",
        "canonical_question": "What is your notice period / earliest joining availability?",
        "aliases": [
            "What is your notice period?",
            "What is your Notice Period / Earliest Joining Availability?",
            "How soon can you join?",
            "Availability to join",
        ],
        "keywords": ["notice period", "earliest joining", "joining availability", "how soon", "availability"],
    },
    {
        "fact_key": "total_experience_years",
        "category": "experience_years",
        "expected_answer_type": "integer",
        "canonical_question": "How many years of total overall work experience do you have?",
        "aliases": [
            "What is your total years of experience?",
            "Total overall experience in years",
            "How many years of total work experience do you have?",
        ],
        "keywords": ["total experience", "overall experience", "total years experience", "total work experience"],
    },
    {
        "fact_key": "preferred_locations",
        "category": "preferred_locations",
        "expected_answer_type": "text",
        "canonical_question": "What are your preferred job locations?",
        "aliases": [
            "Please mention your preferred locations?",
            "Preferred work locations",
            "Which locations are you open to?",
        ],
        "keywords": ["preferred location", "preferred locations", "location preference", "preferred work location"],
    },
]

APPLIED_JOBS_EXTRA_COLUMNS = {
    "portal": "TEXT DEFAULT ''",
    "pipeline_stage": "TEXT DEFAULT ''",
    "resume_used": "TEXT DEFAULT ''",
    "notes": "TEXT DEFAULT ''",
    "job_description": "TEXT DEFAULT ''",
    "updated_at": "TEXT DEFAULT ''",
}


def _normalize(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def infer_portal_from_url(url: str = "") -> str:
    u = (url or "").lower()
    if "naukri.com" in u:
        return "naukri"
    if "hirist.com" in u or "hirist.tech" in u:
        return "hirist"
    if "myworkdayjobs.com" in u or "workday" in u:
        return "workday"
    if "linkedin.com" in u:
        return "linkedin"
    if "indeed.com" in u:
        return "indeed"
    if "instahyre.com" in u or "instahire" in u:
        return "instahire"
    if "greenhouse.io" in u:
        return "greenhouse"
    if "lever.co" in u:
        return "lever"
    return "portal"


def default_pipeline_stage(status: str = "", explicit_stage: str = "") -> str:
    if explicit_stage:
        return explicit_stage.upper()
    s = (status or "").upper()
    if s in ("APPLIED", "SUBMITTED_CHECK"):
        return "APPLIED"
    if s in ("INTERVIEW", "SHORTLISTED", "OFFER", "REJECTED", "PENDING"):
        return s
    if s in ("NOT_CONFIRMED", "FAILED", "PAUSED_FOR_REVIEW", "NEEDS_LOGIN"):
        return "PENDING"
    if s.startswith("SKIPPED") or s == "ALREADY_APPLIED":
        return "SKIPPED"
    return "APPLIED" if s == "" else s


def compute_profile_version(profile_path: Path = PROFILE_PATH) -> str:
    if not profile_path.exists():
        return "v0"
    raw = profile_path.read_bytes()
    return hashlib.sha256(raw).hexdigest()[:12]


def _ensure_columns(conn: sqlite3.Connection, table: str, cols: dict[str, str]) -> None:
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    for col_name, col_def in cols.items():
        if col_name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")


def init_db() -> None:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS qa_bank (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                normalized_question TEXT UNIQUE NOT NULL,
                original_question TEXT NOT NULL,
                answer TEXT NOT NULL,
                source TEXT DEFAULT 'manual',
                category TEXT DEFAULT 'custom_screening',
                company TEXT DEFAULT '',
                job_title TEXT DEFAULT '',
                answer_source TEXT DEFAULT 'ai_generated',
                generation_timestamp TEXT DEFAULT '',
                execution_status TEXT DEFAULT 'generated',
                profile_version TEXT DEFAULT '',
                verification_status TEXT DEFAULT 'unverified',
                usage_count INTEGER DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        _ensure_columns(conn, "qa_bank", QA_EXTRA_COLUMNS)

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS applied_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_title TEXT,
                company TEXT,
                location TEXT,
                job_url TEXT,
                status TEXT,
                questions_asked TEXT,
                applied_at TEXT NOT NULL,
                portal TEXT DEFAULT '',
                pipeline_stage TEXT DEFAULT '',
                resume_used TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                job_description TEXT DEFAULT '',
                updated_at TEXT DEFAULT ''
            )
            """
        )
        _ensure_columns(conn, "applied_jobs", APPLIED_JOBS_EXTRA_COLUMNS)

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS application_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                application_id INTEGER,
                event_type TEXT NOT NULL,
                portal TEXT DEFAULT '',
                company TEXT DEFAULT '',
                job_title TEXT DEFAULT '',
                question_id TEXT DEFAULT '',
                request_id TEXT DEFAULT '',
                message TEXT NOT NULL,
                payload_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS snapshot_history (
                snapshot_id TEXT PRIMARY KEY,
                portal TEXT DEFAULT '',
                company TEXT DEFAULT '',
                job_title TEXT DEFAULT '',
                job_url TEXT DEFAULT '',
                summary_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS automation_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT UNIQUE NOT NULL,
                mode TEXT DEFAULT 'portal',
                portal TEXT DEFAULT '',
                status TEXT DEFAULT 'running',
                total_jobs INTEGER DEFAULT 0,
                applied_count INTEGER DEFAULT 0,
                skipped_count INTEGER DEFAULT 0,
                failed_count INTEGER DEFAULT 0,
                started_at TEXT NOT NULL,
                ended_at TEXT DEFAULT '',
                metadata_json TEXT DEFAULT '{}'
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS pending_questions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                question_text TEXT NOT NULL,
                normalized_question TEXT UNIQUE NOT NULL,
                field_type TEXT DEFAULT 'text',
                available_options TEXT DEFAULT '[]',
                portal TEXT DEFAULT '',
                company TEXT DEFAULT '',
                job_title TEXT DEFAULT '',
                job_url TEXT DEFAULT '',
                suggested_answer TEXT DEFAULT '',
                reason TEXT DEFAULT '',
                status TEXT DEFAULT 'pending',
                resolved_answer TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS portal_recipes (
                portal TEXT NOT NULL,
                field_type TEXT NOT NULL,
                winning_step INTEGER NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (portal, field_type)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS candidate_facts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fact_id TEXT UNIQUE NOT NULL,
                fact_key TEXT UNIQUE NOT NULL,
                fact_value TEXT NOT NULL,
                data_type TEXT NOT NULL DEFAULT 'text',
                unit TEXT DEFAULT '',
                category TEXT DEFAULT 'personal',
                verified INTEGER DEFAULT 1,
                source TEXT DEFAULT 'profile_import',
                conflict_status TEXT DEFAULT '',
                conflict_note TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS question_aliases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                qa_id INTEGER,
                canonical_fact_key TEXT DEFAULT '',
                alias_text TEXT NOT NULL,
                normalized_alias TEXT UNIQUE NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS snapshot_history (
                snapshot_id TEXT PRIMARY KEY,
                portal TEXT DEFAULT '',
                company TEXT DEFAULT '',
                job_title TEXT DEFAULT '',
                job_url TEXT DEFAULT '',
                summary_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS diagnostic_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT UNIQUE NOT NULL,
                correlation_id TEXT DEFAULT '',
                application_run_id TEXT DEFAULT '',
                request_id TEXT DEFAULT '',
                snapshot_id TEXT DEFAULT '',
                timestamp TEXT NOT NULL,
                level TEXT DEFAULT 'INFO',
                component TEXT DEFAULT '',
                feature TEXT DEFAULT '',
                event_name TEXT NOT NULL,
                portal TEXT DEFAULT '',
                company TEXT DEFAULT '',
                job_title TEXT DEFAULT '',
                tab_id TEXT DEFAULT '',
                tab_url TEXT DEFAULT '',
                question_id TEXT DEFAULT '',
                field_id TEXT DEFAULT '',
                step TEXT DEFAULT '',
                status TEXT DEFAULT '',
                error_code TEXT DEFAULT '',
                message TEXT DEFAULT '',
                technical_details TEXT DEFAULT '',
                expected_value_safe TEXT DEFAULT '',
                actual_value_safe TEXT DEFAULT '',
                recovery_action TEXT DEFAULT '',
                recovery_result TEXT DEFAULT '',
                user_action_required TEXT DEFAULT ''
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_diag_run ON diagnostic_events(application_run_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_diag_level ON diagnostic_events(level)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_diag_ts ON diagnostic_events(timestamp)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS employment_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                record_id TEXT UNIQUE NOT NULL,
                company TEXT NOT NULL,
                job_title TEXT NOT NULL,
                currently_working INTEGER DEFAULT 0,
                start_date TEXT DEFAULT '',
                end_date TEXT DEFAULT '',
                location TEXT DEFAULT '',
                verified INTEGER DEFAULT 1,
                source TEXT DEFAULT 'profile_import',
                conflict_status TEXT DEFAULT '',
                conflict_note TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS education_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                record_id TEXT UNIQUE NOT NULL,
                course TEXT NOT NULL,
                branch TEXT DEFAULT '',
                university TEXT NOT NULL,
                start_date TEXT DEFAULT '',
                end_date TEXT DEFAULT '',
                location TEXT DEFAULT '',
                gpa TEXT DEFAULT '',
                verified INTEGER DEFAULT 1,
                source TEXT DEFAULT 'profile_import',
                conflict_status TEXT DEFAULT '',
                conflict_note TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS snapshot_diagnostics (
                snapshot_id TEXT PRIMARY KEY,
                application_run_id TEXT DEFAULT '',
                correlation_id TEXT DEFAULT '',
                target_tab_id TEXT DEFAULT '',
                target_tab_url TEXT DEFAULT '',
                portal TEXT DEFAULT '',
                request_time TEXT NOT NULL,
                content_script_status TEXT DEFAULT '',
                capture_duration_ms REAL DEFAULT 0.0,
                questions_detected INTEGER DEFAULT 0,
                answered_questions INTEGER DEFAULT 0,
                unanswered_questions INTEGER DEFAULT 0,
                records_saved INTEGER DEFAULT 0,
                duplicates_skipped INTEGER DEFAULT 0,
                protected_records INTEGER DEFAULT 0,
                failed_records INTEGER DEFAULT 0,
                status TEXT DEFAULT '',
                error_code TEXT DEFAULT '',
                summary_json TEXT DEFAULT '{}',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS question_keywords (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                qa_id INTEGER,
                canonical_fact_key TEXT DEFAULT '',
                keyword TEXT NOT NULL,
                weight REAL DEFAULT 1.0,
                UNIQUE(qa_id, canonical_fact_key, keyword)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS answer_formats (
                format_key TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                validation_hint TEXT DEFAULT '',
                example_value TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS field_format_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rule_key TEXT UNIQUE NOT NULL,
                fact_key TEXT DEFAULT '',
                portal TEXT DEFAULT '*',
                control_type TEXT DEFAULT 'text',
                pattern_regex TEXT DEFAULT '',
                output_format TEXT NOT NULL,
                priority INTEGER DEFAULT 10,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS answer_provenance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_type TEXT NOT NULL,
                target_key TEXT NOT NULL,
                answer_value TEXT NOT NULL,
                source TEXT NOT NULL,
                verification_status TEXT NOT NULL,
                confidence REAL DEFAULT 1.0,
                note TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS snapshot_history (
                snapshot_id TEXT PRIMARY KEY,
                portal TEXT DEFAULT '',
                company TEXT DEFAULT '',
                job_title TEXT DEFAULT '',
                job_url TEXT DEFAULT '',
                summary_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS diagnostic_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT UNIQUE NOT NULL,
                correlation_id TEXT DEFAULT '',
                application_run_id TEXT DEFAULT '',
                request_id TEXT DEFAULT '',
                snapshot_id TEXT DEFAULT '',
                timestamp TEXT NOT NULL,
                level TEXT DEFAULT 'INFO',
                component TEXT DEFAULT '',
                feature TEXT DEFAULT '',
                event_name TEXT NOT NULL,
                portal TEXT DEFAULT '',
                company TEXT DEFAULT '',
                job_title TEXT DEFAULT '',
                tab_id TEXT DEFAULT '',
                tab_url TEXT DEFAULT '',
                question_id TEXT DEFAULT '',
                field_id TEXT DEFAULT '',
                step TEXT DEFAULT '',
                status TEXT DEFAULT '',
                error_code TEXT DEFAULT '',
                message TEXT DEFAULT '',
                technical_details TEXT DEFAULT '',
                expected_value_safe TEXT DEFAULT '',
                actual_value_safe TEXT DEFAULT '',
                recovery_action TEXT DEFAULT '',
                recovery_result TEXT DEFAULT '',
                user_action_required TEXT DEFAULT ''
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_diag_run ON diagnostic_events(application_run_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_diag_level ON diagnostic_events(level)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_diag_ts ON diagnostic_events(timestamp)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS employment_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                record_id TEXT UNIQUE NOT NULL,
                company TEXT NOT NULL,
                job_title TEXT NOT NULL,
                currently_working INTEGER DEFAULT 0,
                start_date TEXT DEFAULT '',
                end_date TEXT DEFAULT '',
                location TEXT DEFAULT '',
                verified INTEGER DEFAULT 1,
                source TEXT DEFAULT 'profile_import',
                conflict_status TEXT DEFAULT '',
                conflict_note TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS education_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                record_id TEXT UNIQUE NOT NULL,
                course TEXT NOT NULL,
                branch TEXT DEFAULT '',
                university TEXT NOT NULL,
                start_date TEXT DEFAULT '',
                end_date TEXT DEFAULT '',
                location TEXT DEFAULT '',
                gpa TEXT DEFAULT '',
                verified INTEGER DEFAULT 1,
                source TEXT DEFAULT 'profile_import',
                conflict_status TEXT DEFAULT '',
                conflict_note TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS snapshot_diagnostics (
                snapshot_id TEXT PRIMARY KEY,
                application_run_id TEXT DEFAULT '',
                correlation_id TEXT DEFAULT '',
                target_tab_id TEXT DEFAULT '',
                target_tab_url TEXT DEFAULT '',
                portal TEXT DEFAULT '',
                request_time TEXT NOT NULL,
                content_script_status TEXT DEFAULT '',
                capture_duration_ms REAL DEFAULT 0.0,
                questions_detected INTEGER DEFAULT 0,
                answered_questions INTEGER DEFAULT 0,
                unanswered_questions INTEGER DEFAULT 0,
                records_saved INTEGER DEFAULT 0,
                duplicates_skipped INTEGER DEFAULT 0,
                protected_records INTEGER DEFAULT 0,
                failed_records INTEGER DEFAULT 0,
                status TEXT DEFAULT '',
                error_code TEXT DEFAULT '',
                summary_json TEXT DEFAULT '{}',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS candidate_skill_evidence (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                evidence_id TEXT UNIQUE NOT NULL,
                skill TEXT NOT NULL,
                normalized_skill TEXT NOT NULL,
                experience_level TEXT NOT NULL DEFAULT 'unknown',
                experience_years REAL,
                experience_months INTEGER,
                evidence_status TEXT NOT NULL DEFAULT 'verified',
                candidate_approved INTEGER DEFAULT 0,
                evidence_sources_json TEXT DEFAULT '[]',
                evidence_ids_json TEXT DEFAULT '[]',
                aliases_json TEXT DEFAULT '[]',
                employment_periods_json TEXT DEFAULT '[]',
                last_verified_at TEXT,
                approved_at TEXT,
                updated_at TEXT NOT NULL
            )
            """
        )
        _ensure_columns(
            conn,
            "candidate_skill_evidence",
            {
                "experience_months": "INTEGER",
                "candidate_approved": "INTEGER DEFAULT 0",
                "evidence_ids_json": "TEXT DEFAULT '[]'",
                "aliases_json": "TEXT DEFAULT '[]'",
                "approved_at": "TEXT",
            },
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS experience_approval_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                evidence_id TEXT NOT NULL,
                technology TEXT NOT NULL,
                previous_years REAL,
                new_years REAL,
                previous_months INTEGER,
                new_months INTEGER,
                previous_level TEXT DEFAULT '',
                new_level TEXT DEFAULT '',
                candidate_approved INTEGER DEFAULT 0,
                changed_by TEXT DEFAULT 'candidate',
                reason TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS snapshot_history (
                snapshot_id TEXT PRIMARY KEY,
                portal TEXT DEFAULT '',
                company TEXT DEFAULT '',
                job_title TEXT DEFAULT '',
                job_url TEXT DEFAULT '',
                summary_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS diagnostic_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT UNIQUE NOT NULL,
                correlation_id TEXT DEFAULT '',
                application_run_id TEXT DEFAULT '',
                request_id TEXT DEFAULT '',
                snapshot_id TEXT DEFAULT '',
                timestamp TEXT NOT NULL,
                level TEXT DEFAULT 'INFO',
                component TEXT DEFAULT '',
                feature TEXT DEFAULT '',
                event_name TEXT NOT NULL,
                portal TEXT DEFAULT '',
                company TEXT DEFAULT '',
                job_title TEXT DEFAULT '',
                tab_id TEXT DEFAULT '',
                tab_url TEXT DEFAULT '',
                question_id TEXT DEFAULT '',
                field_id TEXT DEFAULT '',
                step TEXT DEFAULT '',
                status TEXT DEFAULT '',
                error_code TEXT DEFAULT '',
                message TEXT DEFAULT '',
                technical_details TEXT DEFAULT '',
                expected_value_safe TEXT DEFAULT '',
                actual_value_safe TEXT DEFAULT '',
                recovery_action TEXT DEFAULT '',
                recovery_result TEXT DEFAULT '',
                user_action_required TEXT DEFAULT ''
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_diag_run ON diagnostic_events(application_run_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_diag_level ON diagnostic_events(level)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_diag_ts ON diagnostic_events(timestamp)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS employment_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                record_id TEXT UNIQUE NOT NULL,
                company TEXT NOT NULL,
                job_title TEXT NOT NULL,
                currently_working INTEGER DEFAULT 0,
                start_date TEXT DEFAULT '',
                end_date TEXT DEFAULT '',
                location TEXT DEFAULT '',
                verified INTEGER DEFAULT 1,
                source TEXT DEFAULT 'profile_import',
                conflict_status TEXT DEFAULT '',
                conflict_note TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS education_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                record_id TEXT UNIQUE NOT NULL,
                course TEXT NOT NULL,
                branch TEXT DEFAULT '',
                university TEXT NOT NULL,
                start_date TEXT DEFAULT '',
                end_date TEXT DEFAULT '',
                location TEXT DEFAULT '',
                gpa TEXT DEFAULT '',
                verified INTEGER DEFAULT 1,
                source TEXT DEFAULT 'profile_import',
                conflict_status TEXT DEFAULT '',
                conflict_note TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS snapshot_diagnostics (
                snapshot_id TEXT PRIMARY KEY,
                application_run_id TEXT DEFAULT '',
                correlation_id TEXT DEFAULT '',
                target_tab_id TEXT DEFAULT '',
                target_tab_url TEXT DEFAULT '',
                portal TEXT DEFAULT '',
                request_time TEXT NOT NULL,
                content_script_status TEXT DEFAULT '',
                capture_duration_ms REAL DEFAULT 0.0,
                questions_detected INTEGER DEFAULT 0,
                answered_questions INTEGER DEFAULT 0,
                unanswered_questions INTEGER DEFAULT 0,
                records_saved INTEGER DEFAULT 0,
                duplicates_skipped INTEGER DEFAULT 0,
                protected_records INTEGER DEFAULT 0,
                failed_records INTEGER DEFAULT 0,
                status TEXT DEFAULT '',
                error_code TEXT DEFAULT '',
                summary_json TEXT DEFAULT '{}',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS candidate_preferences (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pref_key TEXT UNIQUE NOT NULL,
                pref_value TEXT NOT NULL,
                confirmed INTEGER DEFAULT 0,
                source TEXT DEFAULT 'manual',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS application_field_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                application_id INTEGER,
                job_url TEXT DEFAULT '',
                portal TEXT DEFAULT '',
                company TEXT DEFAULT '',
                job_title TEXT DEFAULT '',
                question_id TEXT DEFAULT '',
                request_id TEXT DEFAULT '',
                original_question TEXT NOT NULL,
                canonical_fact_key TEXT DEFAULT '',
                field_type TEXT DEFAULT 'text',
                applied_format TEXT DEFAULT '',
                answer_value TEXT DEFAULT '',
                dom_readback_value TEXT DEFAULT '',
                answer_source TEXT DEFAULT '',
                verification_status TEXT DEFAULT '',
                confidence REAL DEFAULT 0.0,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS snapshot_history (
                snapshot_id TEXT PRIMARY KEY,
                portal TEXT DEFAULT '',
                company TEXT DEFAULT '',
                job_title TEXT DEFAULT '',
                job_url TEXT DEFAULT '',
                summary_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL
            )
            """
        )

        # Backfill missing stable question_id on pre-existing qa_bank rows without altering original_question
        conn.execute("UPDATE qa_bank SET question_id = 'q_' || id WHERE COALESCE(question_id, '') = ''")
        conn.execute("UPDATE qa_bank SET canonical_question = original_question WHERE COALESCE(canonical_question, '') = ''")

        now_iso = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
        for fkey, dname, vhint, ex in ANSWER_FORMATS_SEED:
            conn.execute(
                """
                INSERT OR IGNORE INTO answer_formats (format_key, display_name, validation_hint, example_value, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (fkey, dname, vhint, ex, now_iso),
            )
        for rkey, fkey, portal, ctype, pat, out_fmt in FIELD_FORMAT_RULES_SEED:
            conn.execute(
                """
                INSERT OR IGNORE INTO field_format_rules (rule_key, fact_key, portal, control_type, pattern_regex, output_format, priority, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 10, ?)
                """,
                (rkey, fkey, portal, ctype, pat, out_fmt, now_iso),
            )
        for concept in CANONICAL_CONCEPTS_SEED:
            fk = concept["fact_key"]
            for alias in concept["aliases"]:
                na = _normalize(alias)
                if na:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO question_aliases (qa_id, canonical_fact_key, alias_text, normalized_alias, created_at)
                        VALUES (NULL, ?, ?, ?, ?)
                        """,
                        (fk, alias, na, now_iso),
                    )
            for kw in concept["keywords"]:
                kw_clean = kw.strip().lower()
                if kw_clean:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO question_keywords (qa_id, canonical_fact_key, keyword, weight)
                        VALUES (NULL, ?, ?, 1.0)
                        """,
                        (fk, kw_clean),
                    )
        # Relational Candidate Career Knowledge Base extensions (backward-compatible)
        _ensure_columns(
            conn,
            "employment_records",
            {
                "designation": "TEXT DEFAULT ''",
                "employment_type": "TEXT DEFAULT 'Full-time'",
                "city": "TEXT DEFAULT ''",
                "state": "TEXT DEFAULT ''",
                "country": "TEXT DEFAULT 'India'",
                "work_mode": "TEXT DEFAULT ''",
                "role_description": "TEXT DEFAULT ''",
            },
        )
        _ensure_columns(
            conn,
            "education_records",
            {
                "college": "TEXT DEFAULT ''",
                "degree_level": "TEXT DEFAULT ''",
                "graduation_year": "TEXT DEFAULT ''",
            },
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS candidate_profile (
                candidate_id TEXT PRIMARY KEY,
                first_name TEXT DEFAULT '',
                middle_name TEXT DEFAULT '',
                last_name TEXT DEFAULT '',
                father_name TEXT DEFAULT '',
                full_name TEXT DEFAULT '',
                preferred_name TEXT DEFAULT '',
                date_of_birth TEXT DEFAULT '',
                primary_nationality TEXT DEFAULT 'India',
                email TEXT DEFAULT '',
                alt_email TEXT DEFAULT '',
                phone_device_type TEXT DEFAULT 'Mobile',
                phone_country_code TEXT DEFAULT '+91',
                phone_number TEXT DEFAULT '',
                total_experience_years TEXT DEFAULT '5',
                last_working_day TEXT DEFAULT '2025-12-10',
                notice_period_days TEXT DEFAULT '0',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS candidate_addresses (
                address_id TEXT PRIMARY KEY,
                candidate_id TEXT NOT NULL,
                address_type TEXT DEFAULT 'current',
                address_line_1 TEXT DEFAULT '',
                city TEXT DEFAULT '',
                state TEXT DEFAULT '',
                country TEXT DEFAULT 'India',
                postal_code TEXT DEFAULT '',
                is_primary INTEGER DEFAULT 1,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(candidate_id) REFERENCES candidate_profile(candidate_id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS employment_responsibilities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                employment_id TEXT NOT NULL,
                sort_order INTEGER DEFAULT 0,
                responsibility TEXT NOT NULL,
                UNIQUE(employment_id, sort_order),
                FOREIGN KEY(employment_id) REFERENCES employment_records(record_id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS certifications (
                certification_id TEXT PRIMARY KEY,
                candidate_id TEXT DEFAULT 'cand_001',
                name TEXT NOT NULL,
                issuer TEXT DEFAULT '',
                issue_date TEXT DEFAULT '',
                expiry_date TEXT DEFAULT '',
                credential_id TEXT DEFAULT '',
                verified INTEGER DEFAULT 1,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS languages (
                language_id TEXT PRIMARY KEY,
                candidate_id TEXT DEFAULT 'cand_001',
                language_name TEXT NOT NULL,
                proficiency TEXT NOT NULL,
                is_native INTEGER DEFAULT 0,
                is_primary INTEGER DEFAULT 0,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS company_aliases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                employment_id TEXT NOT NULL,
                canonical_company TEXT NOT NULL,
                alias_name TEXT NOT NULL,
                normalized_alias TEXT NOT NULL,
                UNIQUE(employment_id, normalized_alias),
                FOREIGN KEY(employment_id) REFERENCES employment_records(record_id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id TEXT PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                full_name TEXT DEFAULT '',
                role TEXT DEFAULT 'user',
                is_active INTEGER DEFAULT 1,
                failed_login_attempts INTEGER DEFAULT 0,
                locked_until TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS refresh_tokens (
                token_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                token_hash TEXT UNIQUE NOT NULL,
                device_name TEXT DEFAULT 'chrome-extension',
                expires_at TEXT NOT NULL,
                revoked INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS extension_sessions (
                session_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                browser_info TEXT DEFAULT '',
                active INTEGER DEFAULT 1,
                last_seen TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS copilot_sessions (
                session_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                application_id TEXT NOT NULL,
                portal TEXT DEFAULT 'generic',
                page_url TEXT DEFAULT '',
                job_title TEXT DEFAULT '',
                company TEXT DEFAULT '',
                workflow_state TEXT DEFAULT 'IDLE',
                fields_json TEXT DEFAULT '[]',
                decisions_json TEXT DEFAULT '[]',
                execution_results_json TEXT DEFAULT '{}',
                updated_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_copilot_user ON copilot_sessions(user_id)")
        for _tbl in (
            "qa_bank",
            "applied_jobs",
            "candidate_facts",
            "employment_records",
            "education_records",
            "certifications",
            "languages",
            "candidate_profile",
            "application_field_results",
        ):
            _ensure_columns(conn, _tbl, {"user_id": "TEXT DEFAULT 'user_owner'"})
        # Universal Website-Independent Form Intelligence tables
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS fact_representations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL DEFAULT 'user_owner',
                fact_key TEXT NOT NULL,
                representation_key TEXT NOT NULL,
                control_type TEXT DEFAULT 'TEXT_INPUT',
                formatted_value TEXT NOT NULL,
                format_spec TEXT DEFAULT '',
                verified INTEGER DEFAULT 1,
                source TEXT DEFAULT 'formatter',
                updated_at TEXT NOT NULL,
                UNIQUE(user_id, fact_key, representation_key)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_fact_repr_lookup ON fact_representations(user_id, fact_key)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS semantic_question_mappings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL DEFAULT 'user_owner',
                normalized_question TEXT NOT NULL,
                semantic_intent TEXT DEFAULT '',
                fact_key TEXT DEFAULT '',
                expected_answer_type TEXT DEFAULT 'SHORT_TEXT',
                compatible_controls_json TEXT DEFAULT '[]',
                confidence REAL DEFAULT 0.0,
                verification_status TEXT DEFAULT 'verified',
                usage_count INTEGER DEFAULT 1,
                portal_first_seen TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(user_id, normalized_question)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sem_map_lookup ON semantic_question_mappings(user_id, normalized_question)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS control_metadata_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL DEFAULT 'user_owner',
                snapshot_id TEXT NOT NULL,
                page_url TEXT NOT NULL,
                field_id TEXT NOT NULL,
                control_type TEXT NOT NULL,
                input_type TEXT DEFAULT '',
                accessible_label TEXT DEFAULT '',
                question_text TEXT DEFAULT '',
                section_context TEXT DEFAULT '',
                required INTEGER DEFAULT 0,
                options_json TEXT DEFAULT '[]',
                constraints_json TEXT DEFAULT '{}',
                selector_hint TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ctrl_snap ON control_metadata_snapshots(user_id, snapshot_id, page_url)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS learning_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL DEFAULT 'user_owner',
                normalized_question TEXT NOT NULL,
                fact_key TEXT DEFAULT '',
                portal TEXT DEFAULT '',
                verification_status TEXT DEFAULT '',
                learned INTEGER DEFAULT 0,
                reason TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS document_references (
                doc_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'user_owner',
                doc_type TEXT DEFAULT 'resume',
                role_track TEXT DEFAULT 'DevOps',
                filename TEXT NOT NULL,
                file_path TEXT NOT NULL,
                mime_type TEXT DEFAULT 'application/pdf',
                verified INTEGER DEFAULT 1,
                updated_at TEXT NOT NULL
            )
            """
        )
        # SJA-002 Unified Candidate Data Foundation (additive, idempotent, non-destructive)
        from migrations.sja_002_candidate_foundation import apply_sja_002_migration
        apply_sja_002_migration(conn)
        # SJA-003 Candidate Onboarding State (additive, idempotent, linked 1:1 to candidate_profile)
        from migrations.sja_003_onboarding import apply_sja_003_migration
        apply_sja_003_migration(conn)
        # SJA-004A 7-Day Trial Entitlement (additive, idempotent, linked 1:1 to candidate_profile)
        from migrations.sja_004_trial_entitlement import apply_sja_004a_migration
        apply_sja_004a_migration(conn)
        # SJA-004B Extension Session Lifecycle & Handoff Codes (additive, idempotent)
        from migrations.sja_004b_extension_sessions import apply_sja_004b_migration
        apply_sja_004b_migration(conn)
        # SJA-004C2 Additive 9-Section Profile Expansion
        from migrations.sja_004c_profile_expansion import apply_sja_004c_migration
        apply_sja_004c_migration(conn)
        conn.commit()


def get_saved_answer(question: str) -> str | None:
    norm = _normalize(question)
    if not norm:
        return None
    with closing(sqlite3.connect(DB_PATH)) as conn:
        row = conn.execute(
            "SELECT id, answer FROM qa_bank WHERE normalized_question = ?", (norm,)
        ).fetchone()
        if not row:
            return None
        try:
            conn.execute("UPDATE qa_bank SET usage_count = COALESCE(usage_count, 1) + 1 WHERE id = ?", (row[0],))
            conn.commit()
        except Exception:
            pass
        return row[1]


def get_relevant_cached_answer(
    question: str,
    profile_version: str = "",
    available_options: list[str] | None = None,
) -> dict | None:
    """
    Retrieve a cached answer only if it remains valid for the current profile
    version and compatible with available_options (when present).
    """
    norm = _normalize(question)
    noise_norms = {
        "",
        "write your answer here",
        "yes",
        "no",
        "1 month",
        "2 months",
        "3 months",
        "15 days or less",
        "immediate",
        "description",
        "institution",
        "facebook",
        "x fka twitter",
    }
    if not norm or norm in noise_norms or len(norm) < 5:
        return None
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            """
            SELECT id, answer, answer_source, source, category, profile_version, verification_status
            FROM qa_bank
            WHERE normalized_question = ?
            """,
            (norm,),
        ).fetchone()
        if not row:
            return None

        ans = (row["answer"] or "").strip()
        if not ans:
            return None

        ans_source = row["answer_source"] or row["source"] or "ai_generated"
        stored_ver = row["profile_version"] or ""

        if ans_source != "user_approved" and profile_version and stored_ver and stored_ver != profile_version:
            return None

        if available_options:
            ans_low = ans.lower()
            matched_opt = next(
                (opt for opt in available_options if ans_low == opt.strip().lower() or ans_low in opt.strip().lower() or opt.strip().lower() in ans_low),
                None,
            )
            if not matched_opt:
                return None
            ans = matched_opt

        try:
            conn.execute("UPDATE qa_bank SET usage_count = COALESCE(usage_count, 1) + 1 WHERE id = ?", (row["id"],))
            conn.commit()
        except Exception:
            pass

        return {
            "answer": ans,
            "answer_source": ans_source,
            "category": row["category"] or "custom_screening",
        }


def save_qa(
    question: str,
    answer: str,
    source: str = "ai_generated",
    *,
    category: str = "custom_screening",
    company: str = "",
    job_title: str = "",
    answer_source: str | None = None,
    execution_status: str = "filled",
    profile_version: str = "",
    verification_status: str = "verified",
    canonical_question: str = "",
    canonical_fact_key: str = "",
    keywords: list[str] | None = None,
    alternative_phrasings: list[str] | None = None,
    expected_answer_type: str = "text",
    confidence: float = 0.0,
    question_id: str = "",
    portal: str = "",
    job_url: str = "",
    control_type: str = "",
    semantic_answer_type: str = "",
    available_options: list[Any] | None = None,
    capture_source: str = "",
    snapshot_id: str = "",
) -> None:
    norm = _normalize(question)
    if not norm or not answer:
        return
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    resolved_answer_source = answer_source or (
        "user_approved" if source in ("manual", "user_approved", "manual_snapshot") else (
            "profile_verified" if str(source).startswith("profile") or source == "rule_notice" else "ai_generated"
        )
    )
    resolved_ver = verification_status
    if resolved_answer_source == "ai_generated" and source not in ("user_approved", "manual", "manual_snapshot"):
        # AI-generated answers remain non-authoritative relative to profile/manual facts
        resolved_ver = verification_status or "unverified"
    resolved_profile_ver = profile_version or compute_profile_version()
    canon_q = (canonical_question or question).strip()
    kw_list = [str(k).strip().lower() for k in (keywords or []) if str(k).strip()]
    alias_list = [str(a).strip() for a in (alternative_phrasings or []) if str(a).strip()]
    opts_list = list(available_options or [])
    resolved_sem_type = semantic_answer_type or expected_answer_type or "text"
    resolved_conf = float(confidence or (1.0 if resolved_answer_source == "user_approved" else (0.95 if resolved_answer_source == "profile_verified" else 0.85)))

    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute(
            """
            INSERT INTO qa_bank (
                normalized_question, original_question, answer, source,
                category, company, job_title, answer_source,
                generation_timestamp, execution_status, profile_version, verification_status,
                question_id, canonical_question, canonical_fact_key, keywords_json, aliases_json,
                expected_answer_type, confidence,
                portal, job_url, control_type, semantic_answer_type, available_options_json, capture_source, snapshot_id,
                usage_count, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            ON CONFLICT(normalized_question) DO UPDATE SET
                answer = excluded.answer,
                source = excluded.source,
                category = excluded.category,
                company = CASE WHEN excluded.company != '' THEN excluded.company ELSE qa_bank.company END,
                job_title = CASE WHEN excluded.job_title != '' THEN excluded.job_title ELSE qa_bank.job_title END,
                answer_source = excluded.answer_source,
                generation_timestamp = excluded.generation_timestamp,
                execution_status = excluded.execution_status,
                profile_version = excluded.profile_version,
                verification_status = excluded.verification_status,
                canonical_question = CASE WHEN excluded.canonical_question != '' THEN excluded.canonical_question ELSE qa_bank.canonical_question END,
                canonical_fact_key = CASE WHEN excluded.canonical_fact_key != '' THEN excluded.canonical_fact_key ELSE qa_bank.canonical_fact_key END,
                keywords_json = CASE WHEN excluded.keywords_json != '[]' THEN excluded.keywords_json ELSE qa_bank.keywords_json END,
                aliases_json = CASE WHEN excluded.aliases_json != '[]' THEN excluded.aliases_json ELSE qa_bank.aliases_json END,
                expected_answer_type = CASE WHEN excluded.expected_answer_type != '' THEN excluded.expected_answer_type ELSE qa_bank.expected_answer_type END,
                confidence = excluded.confidence,
                portal = CASE WHEN excluded.portal != '' THEN excluded.portal ELSE qa_bank.portal END,
                job_url = CASE WHEN excluded.job_url != '' THEN excluded.job_url ELSE qa_bank.job_url END,
                control_type = CASE WHEN excluded.control_type != '' THEN excluded.control_type ELSE qa_bank.control_type END,
                semantic_answer_type = CASE WHEN excluded.semantic_answer_type != '' THEN excluded.semantic_answer_type ELSE qa_bank.semantic_answer_type END,
                available_options_json = CASE WHEN excluded.available_options_json != '[]' THEN excluded.available_options_json ELSE qa_bank.available_options_json END,
                capture_source = CASE WHEN excluded.capture_source != '' THEN excluded.capture_source ELSE qa_bank.capture_source END,
                snapshot_id = CASE WHEN excluded.snapshot_id != '' THEN excluded.snapshot_id ELSE qa_bank.snapshot_id END,
                updated_at = excluded.updated_at
            """,
            (
                norm,
                question.strip(),
                answer.strip(),
                source,
                category,
                company,
                job_title,
                resolved_answer_source,
                now,
                execution_status,
                resolved_profile_ver,
                resolved_ver,
                question_id,
                canon_q,
                canonical_fact_key,
                json.dumps(kw_list),
                json.dumps(alias_list),
                expected_answer_type,
                resolved_conf,
                portal,
                job_url,
                control_type,
                resolved_sem_type,
                json.dumps(opts_list),
                capture_source,
                snapshot_id,
                now,
                now,
            ),
        )
        row = conn.execute("SELECT id, question_id FROM qa_bank WHERE normalized_question = ?", (norm,)).fetchone()
        if row:
            qa_id = row["id"]
            if not (row["question_id"] or "").strip():
                conn.execute("UPDATE qa_bank SET question_id = ? WHERE id = ?", (question_id or f"q_{qa_id}", qa_id))
            for al in alias_list:
                na = _normalize(al)
                if na:
                    conn.execute(
                        "INSERT OR IGNORE INTO question_aliases (qa_id, canonical_fact_key, alias_text, normalized_alias, created_at) VALUES (?, ?, ?, ?, ?)",
                        (qa_id, canonical_fact_key, al, na, now),
                    )
            for kw in kw_list:
                conn.execute(
                    "INSERT OR IGNORE INTO question_keywords (qa_id, canonical_fact_key, keyword, weight) VALUES (?, ?, ?, 1.0)",
                    (qa_id, canonical_fact_key, kw),
                )
        conn.execute(
            """
            INSERT INTO answer_provenance (target_type, target_key, answer_value, source, verification_status, confidence, note, created_at)
            VALUES ('qa_bank', ?, ?, ?, ?, ?, ?, ?)
            """,
            (norm, answer.strip(), resolved_answer_source, resolved_ver, resolved_conf, category, now),
        )
        conn.commit()


def _hydrate_qa_row(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    d["question_id"] = (d.get("question_id") or "") or f"q_{d.get('id')}"
    d["canonical_question"] = (d.get("canonical_question") or "") or d.get("original_question", "")
    d["canonical_fact_key"] = d.get("canonical_fact_key") or ""
    d["expected_answer_type"] = d.get("expected_answer_type") or "text"
    d["confidence"] = float(d.get("confidence") or (1.0 if d.get("answer_source") == "user_approved" else 0.85))
    try:
        d["keywords"] = json.loads(d.get("keywords_json") or "[]")
    except Exception:
        d["keywords"] = []
    try:
        d["alternative_phrasings"] = json.loads(d.get("aliases_json") or "[]")
    except Exception:
        d["alternative_phrasings"] = []
    try:
        d["available_options"] = json.loads(d.get("available_options_json") or "[]")
    except Exception:
        d["available_options"] = []
    d["portal"] = d.get("portal") or ""
    d["job_url"] = d.get("job_url") or ""
    d["control_type"] = d.get("control_type") or ""
    d["semantic_answer_type"] = d.get("semantic_answer_type") or d["expected_answer_type"]
    d["capture_source"] = d.get("capture_source") or ""
    d["snapshot_id"] = d.get("snapshot_id") or ""
    return d


def list_qa(
    limit: int = 100,
    search: str = "",
    category: str = "",
    answer_source: str = "",
) -> list[dict]:
    query = """
        SELECT id, question_id, original_question, normalized_question, canonical_question,
               canonical_fact_key, keywords_json, aliases_json, expected_answer_type, confidence,
               answer, source, category, company, job_title, answer_source, generation_timestamp,
               execution_status, profile_version, verification_status,
               portal, job_url, control_type, semantic_answer_type, available_options_json, capture_source, snapshot_id,
               COALESCE(usage_count, 1) AS usage_count, updated_at
        FROM qa_bank
        WHERE 1=1
    """
    params: list[Any] = []
    if search:
        query += " AND (LOWER(original_question) LIKE ? OR LOWER(canonical_question) LIKE ? OR LOWER(answer) LIKE ? OR LOWER(keywords_json) LIKE ? OR LOWER(aliases_json) LIKE ?)"
        pat = f"%{search.lower()}%"
        params.extend([pat, pat, pat, pat, pat])
    if category and category.lower() != "all":
        query += " AND LOWER(category) = ?"
        params.append(category.lower())
    if answer_source and answer_source.lower() != "all":
        query += " AND LOWER(answer_source) = ?"
        params.append(answer_source.lower())

    query += " ORDER BY updated_at DESC LIMIT ?"
    params.append(limit)

    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(query, params).fetchall()
        return [_hydrate_qa_row(r) for r in rows]


def update_qa_item(
    qa_id: int,
    *,
    original_question: str | None = None,
    canonical_question: str | None = None,
    canonical_fact_key: str | None = None,
    keywords: list[str] | None = None,
    alternative_phrasings: list[str] | None = None,
    expected_answer_type: str | None = None,
    confidence: float | None = None,
    answer: str | None = None,
    category: str | None = None,
    verification_status: str | None = None,
    answer_source: str | None = None,
) -> dict | None:
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        cur_row = conn.execute("SELECT * FROM qa_bank WHERE id = ?", (qa_id,)).fetchone()
        if not cur_row:
            return None
        new_q = (original_question if original_question is not None else cur_row["original_question"]).strip()
        new_cq = (canonical_question if canonical_question is not None else (cur_row["canonical_question"] or new_q)).strip()
        new_fk = (canonical_fact_key if canonical_fact_key is not None else (cur_row["canonical_fact_key"] or "")).strip()
        new_kw = json.dumps([str(k).strip().lower() for k in keywords if str(k).strip()]) if keywords is not None else (cur_row["keywords_json"] or "[]")
        new_al = json.dumps([str(a).strip() for a in alternative_phrasings if str(a).strip()]) if alternative_phrasings is not None else (cur_row["aliases_json"] or "[]")
        new_eat = (expected_answer_type if expected_answer_type is not None else (cur_row["expected_answer_type"] or "text")).strip()
        new_conf = float(confidence if confidence is not None else (cur_row["confidence"] or 1.0))
        new_a = (answer if answer is not None else cur_row["answer"]).strip()
        new_cat = category if category is not None else (cur_row["category"] or "custom_screening")
        new_ver = verification_status if verification_status is not None else (cur_row["verification_status"] or "verified")
        new_src = answer_source if answer_source is not None else (cur_row["answer_source"] or "user_approved")

        conn.execute(
            """
            UPDATE qa_bank
            SET normalized_question = ?, original_question = ?, canonical_question = ?,
                canonical_fact_key = ?, keywords_json = ?, aliases_json = ?,
                expected_answer_type = ?, confidence = ?, answer = ?,
                category = ?, verification_status = ?, answer_source = ?, updated_at = ?
            WHERE id = ?
            """,
            (_normalize(new_q), new_q, new_cq, new_fk, new_kw, new_al, new_eat, new_conf, new_a, new_cat, new_ver, new_src, now, qa_id),
        )
        if alternative_phrasings is not None:
            for al in json.loads(new_al):
                na = _normalize(al)
                if na:
                    conn.execute(
                        "INSERT OR IGNORE INTO question_aliases (qa_id, canonical_fact_key, alias_text, normalized_alias, created_at) VALUES (?, ?, ?, ?, ?)",
                        (qa_id, new_fk, al, na, now),
                    )
        if keywords is not None:
            for kw in json.loads(new_kw):
                conn.execute(
                    "INSERT OR IGNORE INTO question_keywords (qa_id, canonical_fact_key, keyword, weight) VALUES (?, ?, ?, 1.0)",
                    (qa_id, new_fk, kw),
                )
        conn.execute(
            """
            INSERT INTO answer_provenance (target_type, target_key, answer_value, source, verification_status, confidence, note, created_at)
            VALUES ('qa_bank', ?, ?, ?, ?, ?, 'Updated in KB', ?)
            """,
            (_normalize(new_q), new_a, new_src, new_ver, new_conf, now),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM qa_bank WHERE id = ?", (qa_id,)).fetchone()
        return _hydrate_qa_row(updated) if updated else None


def delete_qa(qa_id: int) -> bool:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        cur = conn.execute("DELETE FROM qa_bank WHERE id = ?", (qa_id,))
        conn.commit()
        return cur.rowcount > 0


def list_recent_qa_examples(limit: int = 8) -> list[dict]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT original_question, answer, answer_source
            FROM qa_bank
            WHERE verification_status = 'verified' OR answer_source = 'user_approved'
            ORDER BY updated_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def log_job(
    title: str,
    company: str,
    location: str,
    url: str,
    status: str = "APPLIED",
    qa_pairs: list | None = None,
    sync_sheet: bool = True,
    *,
    portal: str = "",
    pipeline_stage: str = "",
    resume_used: str = "",
    notes: str = "",
    job_description: str = "",
) -> int:
    now_ist = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    qa_json = json.dumps(qa_pairs or [])
    resolved_portal = portal or infer_portal_from_url(url)
    resolved_stage = default_pipeline_stage(status, pipeline_stage)

    with closing(sqlite3.connect(DB_PATH)) as conn:
        cur = conn.execute(
            """
            INSERT INTO applied_jobs (
                job_title, company, location, job_url, status, questions_asked,
                applied_at, portal, pipeline_stage, resume_used, notes, job_description, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                title,
                company,
                location,
                url,
                status,
                qa_json,
                now_ist,
                resolved_portal,
                resolved_stage,
                resume_used,
                notes,
                (job_description or "")[:4000],
                now_ist,
            ),
        )
        row_id = cur.lastrowid
        conn.execute(
            """
            INSERT INTO application_events (
                application_id, event_type, portal, company, job_title, message, payload_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row_id,
                f"APPLICATION_{status}",
                resolved_portal,
                company,
                title,
                f"{company}: {title} marked {status}",
                json.dumps({"stage": resolved_stage, "url": url}),
                now_ist,
            ),
        )
        conn.commit()

    webhook = os.environ.get("NAUKRI_SHEET_WEBHOOK", "").strip()
    if sync_sheet and webhook:
        notes_str = "; ".join(f"{item.get('q', '')}: {item.get('a', '')}" for item in (qa_pairs or []))
        payload = {
            "S.No": row_id,
            "Date & Time (IST)": now_ist,
            "Company Name": company,
            "Job Profile": title,
            "Location": location,
            "Platform": resolved_portal.capitalize(),
            "Status": status,
            "Job URL": url,
            "Application Notes": notes_str,
        }
        try:
            requests.post(webhook, json=payload, timeout=10)
        except Exception as exc:
            print(f"[Sheet Sync] Warning: {exc}")

    return row_id


def _hydrate_app_row(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["portal"] = (d.get("portal") or "") or infer_portal_from_url(d.get("job_url") or "")
    d["pipeline_stage"] = default_pipeline_stage(d.get("status") or "", d.get("pipeline_stage") or "")
    try:
        d["qa_pairs"] = json.loads(d.get("questions_asked") or "[]")
    except Exception:
        d["qa_pairs"] = []
    return d


def list_applications(
    *,
    search: str = "",
    stage: str = "",
    portal: str = "",
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM applied_jobs ORDER BY id DESC"
        ).fetchall()

    filtered: list[dict[str, Any]] = []
    s_low = (search or "").strip().lower()
    st_up = (stage or "").strip().upper()
    p_low = (portal or "").strip().lower()

    for r in rows:
        item = _hydrate_app_row(r)
        if s_low:
            hay = f"{item.get('company', '')} {item.get('job_title', '')} {item.get('location', '')} {item.get('portal', '')}".lower()
            if s_low not in hay:
                continue
        if st_up and st_up != "ALL":
            if item["pipeline_stage"] != st_up and (item.get("status") or "").upper() != st_up:
                continue
        if p_low and p_low != "all":
            if item["portal"].lower() != p_low:
                continue
        filtered.append(item)

    total = len(filtered)
    sliced = filtered[offset : offset + limit]
    return {"total": total, "items": sliced}


def get_application_detail(app_id: int) -> dict[str, Any] | None:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM applied_jobs WHERE id = ?", (app_id,)).fetchone()
        if not row:
            return None
        item = _hydrate_app_row(row)
        events = conn.execute(
            "SELECT * FROM application_events WHERE application_id = ? ORDER BY id DESC LIMIT 40",
            (app_id,),
        ).fetchall()
        item["events"] = [dict(ev) for ev in events]
        return item


def update_application(
    app_id: int,
    *,
    pipeline_stage: str | None = None,
    notes: str | None = None,
    resume_used: str | None = None,
) -> dict[str, Any] | None:
    now_ist = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM applied_jobs WHERE id = ?", (app_id,)).fetchone()
        if not row:
            return None
        cur_item = _hydrate_app_row(row)
        new_stage = default_pipeline_stage(cur_item["status"], pipeline_stage) if pipeline_stage else cur_item["pipeline_stage"]
        new_status = new_stage if pipeline_stage in ("APPLIED", "INTERVIEW", "SHORTLISTED", "OFFER", "REJECTED") else cur_item["status"]
        new_notes = notes if notes is not None else (cur_item.get("notes") or "")
        new_resume = resume_used if resume_used is not None else (cur_item.get("resume_used") or "")

        conn.execute(
            """
            UPDATE applied_jobs
            SET pipeline_stage = ?, status = ?, notes = ?, resume_used = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_stage, new_status, new_notes, new_resume, now_ist, app_id),
        )
        conn.execute(
            """
            INSERT INTO application_events (
                application_id, event_type, portal, company, job_title, message, payload_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                app_id,
                "PIPELINE_UPDATED",
                cur_item["portal"],
                cur_item.get("company") or "",
                cur_item.get("job_title") or "",
                f"Stage changed to {new_stage}",
                json.dumps({"pipeline_stage": new_stage, "notes": new_notes}),
                now_ist,
            ),
        )
        conn.commit()
    return get_application_detail(app_id)


def record_event(
    event_type: str,
    message: str,
    *,
    application_id: int | None = None,
    portal: str = "",
    company: str = "",
    job_title: str = "",
    question_id: str = "",
    request_id: str = "",
    payload: dict | None = None,
) -> int:
    now_ist = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    with closing(sqlite3.connect(DB_PATH)) as conn:
        cur = conn.execute(
            """
            INSERT INTO application_events (
                application_id, event_type, portal, company, job_title,
                question_id, request_id, message, payload_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                application_id,
                event_type,
                portal,
                company,
                job_title,
                question_id,
                request_id,
                message,
                json.dumps(payload or {}),
                now_ist,
            ),
        )
        conn.commit()
        return cur.lastrowid


def list_events(limit: int = 80) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM application_events ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def record_pending_question(
    question_text: str,
    *,
    field_type: str = "text",
    available_options: list[str] | None = None,
    portal: str = "",
    company: str = "",
    job_title: str = "",
    job_url: str = "",
    suggested_answer: str = "",
    reason: str = "",
) -> int | None:
    norm = _normalize(question_text)
    if not norm:
        return None
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute(
            """
            INSERT INTO pending_questions (
                question_text, normalized_question, field_type, available_options,
                portal, company, job_title, job_url, suggested_answer, reason,
                status, resolved_answer, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', '', ?, ?)
            ON CONFLICT(normalized_question) DO UPDATE SET
                portal = excluded.portal,
                company = excluded.company,
                job_title = excluded.job_title,
                job_url = excluded.job_url,
                suggested_answer = CASE WHEN excluded.suggested_answer != '' THEN excluded.suggested_answer ELSE pending_questions.suggested_answer END,
                reason = excluded.reason,
                status = 'pending',
                updated_at = excluded.updated_at
            """,
            (
                question_text.strip(),
                norm,
                field_type,
                json.dumps(available_options or []),
                portal,
                company,
                job_title,
                job_url,
                suggested_answer,
                reason,
                now,
                now,
            ),
        )
        row = conn.execute("SELECT id FROM pending_questions WHERE normalized_question = ?", (norm,)).fetchone()
        conn.commit()
        return row[0] if row else None


def list_pending_questions(status: str = "pending", limit: int = 50) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        if status == "all":
            rows = conn.execute("SELECT * FROM pending_questions ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM pending_questions WHERE status = ? ORDER BY updated_at DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["options"] = json.loads(d.get("available_options") or "[]")
            except Exception:
                d["options"] = []
            out.append(d)
        return out


def resolve_pending_question(pq_id: int, answer: str, category: str = "custom_screening") -> dict[str, Any] | None:
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM pending_questions WHERE id = ?", (pq_id,)).fetchone()
        if not row:
            return None
        conn.execute(
            "UPDATE pending_questions SET status = 'resolved', resolved_answer = ?, updated_at = ? WHERE id = ?",
            (answer.strip(), now, pq_id),
        )
        conn.commit()
        item = dict(row)

    save_qa(
        item["question_text"],
        answer.strip(),
        source="user_approved",
        category=category,
        company=item.get("company") or "",
        job_title=item.get("job_title") or "",
        answer_source="user_approved",
        verification_status="verified",
    )
    record_event(
        "PENDING_QUESTION_RESOLVED",
        f"Resolved pending question '{item['question_text'][:60]}' -> '{answer.strip()[:40]}'",
        portal=item.get("portal") or "",
        company=item.get("company") or "",
        job_title=item.get("job_title") or "",
    )
    return {"status": "resolved", "id": pq_id, "question": item["question_text"], "answer": answer.strip()}


def dismiss_pending_question(pq_id: int) -> bool:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        cur = conn.execute("DELETE FROM pending_questions WHERE id = ?", (pq_id,))
        conn.commit()
        return cur.rowcount > 0


def start_automation_run(run_id: str, mode: str, portal: str, total_jobs: int = 0, metadata: dict | None = None) -> None:
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute(
            """
            INSERT INTO automation_runs (run_id, mode, portal, status, total_jobs, started_at, metadata_json)
            VALUES (?, ?, ?, 'running', ?, ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET status = 'running', started_at = excluded.started_at
            """,
            (run_id, mode, portal, total_jobs, now, json.dumps(metadata or {})),
        )
        conn.commit()


def finish_automation_run(
    run_id: str,
    status: str,
    *,
    applied_count: int = 0,
    skipped_count: int = 0,
    failed_count: int = 0,
) -> None:
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute(
            """
            UPDATE automation_runs
            SET status = ?, applied_count = ?, skipped_count = ?, failed_count = ?, ended_at = ?
            WHERE run_id = ?
            """,
            (status, applied_count, skipped_count, failed_count, now, run_id),
        )
        conn.commit()


def list_automation_runs(limit: int = 20) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM automation_runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]


def get_dashboard_metrics() -> dict[str, Any]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        all_rows = conn.execute("SELECT * FROM applied_jobs ORDER BY id DESC").fetchall()
        qa_rows = conn.execute("SELECT verification_status, answer_source FROM qa_bank").fetchall()
        pq_count = conn.execute("SELECT COUNT(*) FROM pending_questions WHERE status = 'pending'").fetchone()[0]
        events_count = conn.execute("SELECT COUNT(*) FROM application_events").fetchone()[0]

    hydrated = [_hydrate_app_row(r) for r in all_rows]
    stage_counts: dict[str, int] = {}
    portal_counts: dict[str, int] = {}
    date_buckets: dict[str, dict[str, Any]] = {}

    for item in hydrated:
        st = item["pipeline_stage"]
        stage_counts[st] = stage_counts.get(st, 0) + 1

        pt = item["portal"]
        portal_counts[pt] = portal_counts.get(pt, 0) + 1

        raw_dt = (item.get("applied_at") or "").strip()
        day_key = raw_dt[:10] if len(raw_dt) >= 10 else "Unknown"
        if day_key not in date_buckets:
            date_buckets[day_key] = {"date": day_key, "applied": 0, "skipped": 0, "pending": 0, "total": 0}
        b = date_buckets[day_key]
        b["total"] += 1
        if st in ("APPLIED", "INTERVIEW", "SHORTLISTED", "OFFER"):
            b["applied"] += 1
        elif st == "PENDING":
            b["pending"] += 1
        else:
            b["skipped"] += 1

    timeline = sorted(date_buckets.values(), key=lambda x: x["date"])[-14:]
    verified_qa = sum(1 for q in qa_rows if (q["verification_status"] == "verified" or q["answer_source"] == "user_approved"))

    return {
        "metrics": {
            "total_records": len(hydrated),
            "applied_count": stage_counts.get("APPLIED", 0),
            "interview_count": stage_counts.get("INTERVIEW", 0),
            "shortlisted_count": stage_counts.get("SHORTLISTED", 0),
            "offer_count": stage_counts.get("OFFER", 0),
            "rejected_count": stage_counts.get("REJECTED", 0),
            "pending_count": stage_counts.get("PENDING", 0),
            "skipped_count": stage_counts.get("SKIPPED", 0),
            "qa_total": len(qa_rows),
            "qa_verified": verified_qa,
            "pending_questions": pq_count,
            "events_total": events_count,
        },
        "stage_breakdown": [{"stage": k, "count": v} for k, v in stage_counts.items()],
        "portal_breakdown": [{"portal": k, "count": v} for k, v in portal_counts.items()],
        "activity_timeline": timeline,
        "recent_applications": hydrated[:10],
    }


def save_portal_recipe(portal: str, field_type: str, winning_step: int) -> None:
    p = (portal or "generic").strip().lower() or "generic"
    ft = (field_type or "text").strip().lower() or "text"
    step = int(winning_step)
    if step not in (1, 2, 3):
        return
    init_db()
    now = datetime.now().isoformat()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute(
            """
            INSERT INTO portal_recipes (portal, field_type, winning_step, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(portal, field_type) DO UPDATE SET
                winning_step = excluded.winning_step,
                updated_at = excluded.updated_at
            """,
            (p, ft, step, now),
        )
        conn.commit()


def get_portal_recipe(portal: str, field_type: str) -> int | None:
    p = (portal or "generic").strip().lower() or "generic"
    ft = (field_type or "text").strip().lower() or "text"
    init_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        row = conn.execute(
            "SELECT winning_step FROM portal_recipes WHERE portal = ? AND field_type = ?",
            (p, ft),
        ).fetchone()
        return int(row[0]) if row else None


def list_portal_recipes(portal: str = "") -> list[dict[str, Any]]:
    init_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        if portal:
            rows = conn.execute(
                "SELECT portal, field_type, winning_step, updated_at FROM portal_recipes WHERE portal = ? ORDER BY updated_at DESC",
                (portal.strip().lower(),),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT portal, field_type, winning_step, updated_at FROM portal_recipes ORDER BY updated_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]


def _parse_iso_date_str(raw: str) -> str:
    txt = str(raw or "").strip()
    if not txt:
        return ""
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d %B %Y", "%d %b %Y"):
        try:
            return datetime.strptime(txt, fmt).strftime("%Y-%m-%d")
        except Exception:
            continue
    return txt


def _parse_ctc_lpa_str(raw: Any) -> str:
    txt = str(raw or "").strip()
    if not txt:
        return ""
    m = re.search(r"(\d+(?:\.\d+)?)", txt)
    if not m:
        return txt
    num = float(m.group(1))
    if num >= 100000:
        num = num / 100000.0
    if num.is_integer():
        return str(int(num))
    return f"{num:.2f}".rstrip("0").rstrip(".")


SENSITIVE_FACT_KEYS = {
    "pan",
    "pan_number",
    "pan_card",
    "aadhaar",
    "aadhar",
    "aadhaar_number",
    "aadhar_number",
    "uan",
    "epfo_uan",
    "pf_uan",
}


def is_sensitive_statutory_field(key_or_question: str) -> bool:
    low = re.sub(r"[^a-z0-9]+", " ", (key_or_question or "").lower()).strip()
    if not low:
        return False
    tokens = set(low.split())
    if tokens & {"pan", "aadhaar", "aadhar", "uan"}:
        return True
    return "epfo uan" in low or "pan card" in low or "pan number" in low or "aadhaar number" in low


def upsert_candidate_fact(
    fact_key: str,
    fact_value: Any,
    *,
    data_type: str = "text",
    unit: str = "",
    category: str = "personal",
    verified: bool = True,
    source: str = "profile_import",
    resolve_conflict: bool = False,
) -> dict[str, Any]:
    fk = re.sub(r"[^a-z0-9_]", "_", (fact_key or "").strip().lower()).strip("_")
    if not fk:
        raise ValueError("fact_key is required")
    if fk in SENSITIVE_FACT_KEYS or is_sensitive_statutory_field(fk):
        raise ValueError("Sensitive statutory identifiers (PAN, Aadhaar, EPFO UAN) are excluded from candidate profile")
    if isinstance(fact_value, (dict, list)):
        val_str = json.dumps(fact_value, ensure_ascii=False)
        if data_type == "text":
            data_type = "structured"
    else:
        val_str = str(fact_value).strip()
    if data_type == "date" and val_str:
        val_str = _parse_iso_date_str(val_str)

    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    init_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        existing = conn.execute("SELECT * FROM candidate_facts WHERE fact_key = ?", (fk,)).fetchone()
        if existing:
            ex_val = (existing["fact_value"] or "").strip()
            ex_src = (existing["source"] or "").strip()
            ex_ver = int(existing["verified"] or 0)
            if (
                not resolve_conflict
                and source in ("profile_import", "ai_generated")
                and ex_ver == 1
                and ex_src in ("manual", "user_approved", "confirmed_fact")
                and ex_val
                and val_str
                and ex_val != val_str
            ):
                note = f"Profile import '{val_str}' differs from verified SQLite fact '{ex_val}' (source={ex_src})"
                conn.execute(
                    "UPDATE candidate_facts SET conflict_status = 'review_conflict', conflict_note = ?, updated_at = ? WHERE fact_key = ?",
                    (note, now, fk),
                )
                conn.execute(
                    "INSERT INTO answer_provenance (target_type, target_key, answer_value, source, verification_status, confidence, note, created_at) VALUES ('candidate_fact', ?, ?, ?, 'conflict', 0.5, ?, ?)",
                    (fk, val_str, source, note, now),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM candidate_facts WHERE fact_key = ?", (fk,)).fetchone()
                return dict(row)

        conn.execute(
            """
            INSERT INTO candidate_facts (fact_id, fact_key, fact_value, data_type, unit, category, verified, source, conflict_status, conflict_note, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', '', ?)
            ON CONFLICT(fact_key) DO UPDATE SET
                fact_value = excluded.fact_value,
                data_type = excluded.data_type,
                unit = excluded.unit,
                category = excluded.category,
                verified = excluded.verified,
                source = excluded.source,
                conflict_status = '',
                conflict_note = '',
                updated_at = excluded.updated_at
            """,
            (f"fact_{fk}", fk, val_str, data_type, unit, category, 1 if verified else 0, source, now),
        )
        conn.execute(
            "INSERT INTO answer_provenance (target_type, target_key, answer_value, source, verification_status, confidence, note, created_at) VALUES ('candidate_fact', ?, ?, ?, ?, ?, ?, ?)",
            (fk, val_str, source, "verified" if verified else "unverified", 1.0 if verified else 0.5, f"type={data_type}", now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM candidate_facts WHERE fact_key = ?", (fk,)).fetchone()
        return dict(row)


def get_candidate_fact(fact_key: str) -> dict[str, Any] | None:
    fk = re.sub(r"[^a-z0-9_]", "_", (fact_key or "").strip().lower()).strip("_")
    if not fk:
        return None
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM candidate_facts WHERE fact_key = ?", (fk,)).fetchone()
        return dict(row) if row else None


def list_candidate_facts(category: str = "", search: str = "") -> list[dict[str, Any]]:
    query = "SELECT * FROM candidate_facts WHERE 1=1"
    params: list[Any] = []
    if category and category.lower() != "all":
        query += " AND LOWER(category) = ?"
        params.append(category.lower())
    if search:
        query += " AND (LOWER(fact_key) LIKE ? OR LOWER(fact_value) LIKE ? OR LOWER(category) LIKE ?)"
        pat = f"%{search.lower()}%"
        params.extend([pat, pat, pat])
    query += " ORDER BY category ASC, fact_key ASC"
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(query, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["verified"] = bool(d.get("verified"))
            out.append(d)
        return out


def delete_candidate_fact(fact_key: str) -> bool:
    fk = re.sub(r"[^a-z0-9_]", "_", (fact_key or "").strip().lower()).strip("_")
    if not fk:
        return False
    with closing(sqlite3.connect(DB_PATH)) as conn:
        cur = conn.execute("DELETE FROM candidate_facts WHERE fact_key = ?", (fk,))
        conn.commit()
        return cur.rowcount > 0


def sync_candidate_facts_from_profile(
    profile_data: dict[str, Any] | None = None,
    *,
    profile_path: Path = PROFILE_PATH,
    source: str = "profile_import",
    resolve_conflicts: bool = False,
) -> dict[str, Any]:
    init_db()
    if profile_data is None:
        if not profile_path.exists():
            return {"imported": 0, "conflicts": []}
        profile_data = json.loads(profile_path.read_text(encoding="utf-8"))

    p = (profile_data or {}).get("personal", {}) or {}
    fact_specs = [
        ("first_name", p.get("first_name"), "text", "", "identity"),
        ("middle_name", p.get("middle_name"), "text", "", "identity"),
        ("last_name", p.get("last_name"), "text", "", "identity"),
        ("full_name", p.get("full_name"), "text", "", "identity"),
        ("date_of_birth", p.get("date_of_birth"), "date", "ISO-8601", "identity"),
        ("gender", p.get("gender"), "text", "", "identity"),
        ("salary_currency", p.get("salary_currency"), "text", "", "compensation"),
        ("salary_bank_statements_available", p.get("salary_bank_statements_available"), "boolean", "", "documents"),
        ("form_16_available", p.get("form_16_available"), "boolean", "", "documents"),
        ("email", p.get("email"), "text", "", "contact"),
        ("alt_email", p.get("alt_email"), "text", "", "contact"),
        ("phone", p.get("phone"), "text", "", "contact"),
        ("phone_country_code", p.get("phone_country_code"), "text", "", "contact"),
        ("phone_with_code", p.get("phone_with_code"), "text", "", "contact"),
        ("address", p.get("address"), "text", "", "location"),
        ("city", p.get("city"), "text", "", "location"),
        ("state", p.get("state"), "text", "", "location"),
        ("country", p.get("country"), "text", "", "location"),
        ("postal_code", p.get("postal_code"), "text", "", "location"),
        ("current_location", p.get("current_location"), "text", "", "location"),
        ("preferred_locations", p.get("preferred_locations"), "structured", "", "location"),
        ("linkedin", p.get("linkedin"), "text", "", "links"),
        ("github", p.get("github"), "text", "", "links"),
        ("portfolio", p.get("portfolio"), "text", "", "links"),
        ("total_experience_years", p.get("total_experience_years"), "integer", "years", "experience"),
        ("employment_status", p.get("employment_status"), "text", "", "employment"),
        ("last_employer", p.get("last_employer") or p.get("current_company"), "text", "", "employment"),
        ("current_company", p.get("current_company") or p.get("last_employer"), "text", "", "employment"),
        ("last_designation", p.get("last_designation") or p.get("current_title"), "text", "", "employment"),
        ("current_title", p.get("current_title") or p.get("last_designation"), "text", "", "employment"),
        ("last_working_day", p.get("last_working_day"), "date", "ISO-8601", "employment"),
        ("notice_period_days", p.get("notice_period_days"), "integer", "days", "employment"),
        ("immediate_joiner", p.get("immediate_joiner"), "boolean", "", "employment"),
        ("work_authorization", p.get("work_authorization"), "text", "", "eligibility"),
        ("require_sponsorship", p.get("require_sponsorship"), "boolean", "", "eligibility"),
        ("willing_to_relocate", p.get("willing_to_relocate"), "boolean", "", "eligibility"),
        ("highest_degree", p.get("highest_degree"), "text", "", "education"),
        ("major", p.get("major"), "text", "", "education"),
        ("university", p.get("university"), "text", "", "education"),
        ("school_location", p.get("school_location"), "text", "", "education"),
        ("graduation_year", p.get("graduation_year"), "integer", "year", "education"),
        ("gpa", p.get("gpa"), "decimal", "", "education"),
        ("certifications", p.get("certifications"), "text", "", "skills"),
        ("skills_summary", p.get("skills_summary"), "text", "", "skills"),
        ("previous_company_locations", p.get("previous_company_locations"), "structured", "", "employment"),
    ]
    ctc_cur_raw = p.get("last_drawn_ctc") or p.get("current_ctc")
    if ctc_cur_raw:
        fact_specs.append(("last_drawn_ctc", _parse_ctc_lpa_str(ctc_cur_raw), "currency", "INR_LPA", "compensation"))
    ctc_exp_raw = p.get("expected_ctc")
    if ctc_exp_raw:
        fact_specs.append(("expected_ctc", _parse_ctc_lpa_str(ctc_exp_raw), "currency", "INR_LPA", "compensation"))

    if (profile_data or {}).get("work_history"):
        fact_specs.append(("work_history", profile_data["work_history"], "structured", "", "employment"))

    imported = 0
    conflicts: list[dict[str, Any]] = []
    for fk, val, dtype, unit, cat in fact_specs:
        if val is None or val == "" or val == []:
            continue
        row = upsert_candidate_fact(
            fk,
            val,
            data_type=dtype,
            unit=unit,
            category=cat,
            verified=True,
            source=source,
            resolve_conflict=resolve_conflicts,
        )
        imported += 1
        if row.get("conflict_status") == "review_conflict":
            conflicts.append(row)

    # Also detect conflicting manually-approved answers in qa_bank (flag, never overwrite)
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        exp_fact = conn.execute("SELECT fact_value FROM candidate_facts WHERE fact_key = 'expected_ctc'").fetchone()
        if exp_fact and exp_fact["fact_value"]:
            for qrow in conn.execute("SELECT id, original_question, answer FROM qa_bank WHERE LOWER(normalized_question) LIKE '%expected%ctc%' OR LOWER(normalized_question) LIKE '%annual salary%expecting%'"):
                q_lpa = _parse_ctc_lpa_str(qrow["answer"])
                if q_lpa and q_lpa != exp_fact["fact_value"]:
                    note = f"QA Bank entry #{qrow['id']} ('{qrow['answer']}') conflicts with candidate_facts.expected_ctc ('{exp_fact['fact_value']} LPA')"
                    conn.execute(
                        "UPDATE qa_bank SET verification_status = 'conflict' WHERE id = ?",
                        (qrow["id"],),
                    )
                    conflicts.append({"fact_key": "expected_ctc", "qa_id": qrow["id"], "note": note})
        conn.commit()

    return {"imported": imported, "conflicts": conflicts}


def export_profile_json_from_facts(profile_path: Path = PROFILE_PATH) -> dict[str, Any]:
    existing: dict[str, Any] = {}
    if profile_path.exists():
        try:
            existing = json.loads(profile_path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}

    facts = list_candidate_facts()
    if not facts:
        return existing

    personal: dict[str, Any] = dict(existing.get("personal", {}) or {})
    work_history = existing.get("work_history", [])
    for f in facts:
        fk = f["fact_key"]
        fv = f["fact_value"]
        dt = f["data_type"]
        if dt == "structured":
            try:
                parsed = json.loads(fv)
            except Exception:
                parsed = fv
            if fk == "work_history":
                work_history = parsed
            else:
                personal[fk] = parsed
        elif fk == "last_drawn_ctc":
            lpa = _parse_ctc_lpa_str(fv)
            personal["current_ctc"] = f"{lpa} LPA" if lpa else fv
        elif fk == "expected_ctc":
            lpa = _parse_ctc_lpa_str(fv)
            personal["expected_ctc"] = f"{lpa} LPA" if lpa else fv
        else:
            personal[fk] = fv

    out = {
        **existing,
        "personal": personal,
        "work_history": work_history,
    }
    profile_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    return out


def get_runtime_profile_data(profile_path: Path = PROFILE_PATH) -> dict[str, Any]:
    """
    SQLite candidate_facts is the central runtime source of truth.
    Wait: when a custom non-default test profile_path is supplied, honor that file
    without pulling unrelated global facts.
    """
    init_db()
    is_default = profile_path.resolve() == PROFILE_PATH.resolve()
    if not is_default:
        if profile_path.exists():
            return json.loads(profile_path.read_text(encoding="utf-8"))
        return {"personal": {}}

    facts = list_candidate_facts()
    if not facts and profile_path.exists():
        sync_candidate_facts_from_profile(profile_path=profile_path, source="profile_import")
        facts = list_candidate_facts()

    base: dict[str, Any] = {}
    if profile_path.exists():
        try:
            base = json.loads(profile_path.read_text(encoding="utf-8"))
        except Exception:
            base = {}

    if not facts:
        return base or {"personal": {}}

    personal: dict[str, Any] = {}
    work_history: list[dict[str, Any]] = []
    for f in facts:
        fk = f["fact_key"]
        fv = f["fact_value"]
        dt = f["data_type"]
        if dt == "structured":
            try:
                parsed = json.loads(fv)
            except Exception:
                parsed = fv
            if fk == "work_history":
                work_history = parsed
            else:
                personal[fk] = parsed
        elif fk == "last_drawn_ctc":
            lpa = _parse_ctc_lpa_str(fv)
            personal["last_drawn_ctc"] = lpa
            personal["current_ctc"] = f"{lpa} LPA" if lpa else fv
        elif fk == "expected_ctc":
            lpa = _parse_ctc_lpa_str(fv)
            personal["expected_ctc"] = f"{lpa} LPA" if lpa else fv
            personal["expected_ctc_lpa"] = lpa
        else:
            personal[fk] = fv

    if "last_employer" in personal and "current_company" not in personal:
        personal["current_company"] = personal["last_employer"]
    if "last_designation" in personal and "current_title" not in personal:
        personal["current_title"] = personal["last_designation"]

    return {
        **base,
        "personal": personal,
        "work_history": work_history or base.get("work_history", []),
    }


def record_application_field_result(
    *,
    original_question: str,
    answer_value: str,
    dom_readback_value: str = "",
    canonical_fact_key: str = "",
    field_type: str = "text",
    applied_format: str = "",
    answer_source: str = "",
    verification_status: str = "",
    confidence: float = 0.0,
    portal: str = "",
    company: str = "",
    job_title: str = "",
    job_url: str = "",
    question_id: str = "",
    request_id: str = "",
    application_id: int | None = None,
) -> int:
    init_db()
    if is_sensitive_statutory_field(original_question) or is_sensitive_statutory_field(canonical_fact_key):
        answer_value = "[REDACTED_SENSITIVE_ID]"
        dom_readback_value = "[REDACTED_SENSITIVE_ID]"
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    with closing(sqlite3.connect(DB_PATH)) as conn:
        cur = conn.execute(
            """
            INSERT INTO application_field_results (
                application_id, job_url, portal, company, job_title, question_id, request_id,
                original_question, canonical_fact_key, field_type, applied_format, answer_value,
                dom_readback_value, answer_source, verification_status, confidence, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                application_id,
                job_url,
                portal,
                company,
                job_title,
                question_id,
                request_id,
                original_question,
                canonical_fact_key,
                field_type,
                applied_format,
                answer_value,
                dom_readback_value,
                answer_source,
                verification_status,
                float(confidence or 0.0),
                now,
            ),
        )
        conn.commit()
        return cur.lastrowid


def list_application_field_results(limit: int = 100) -> list[dict[str, Any]]:
    init_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM application_field_results ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def list_question_aliases(canonical_fact_key: str = "") -> list[dict[str, Any]]:
    init_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        if canonical_fact_key:
            rows = conn.execute(
                "SELECT * FROM question_aliases WHERE canonical_fact_key = ? ORDER BY id ASC",
                (canonical_fact_key,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM question_aliases ORDER BY id ASC").fetchall()
        return [dict(r) for r in rows]


def list_question_keywords(canonical_fact_key: str = "") -> list[dict[str, Any]]:
    init_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        if canonical_fact_key:
            rows = conn.execute(
                "SELECT * FROM question_keywords WHERE canonical_fact_key = ? ORDER BY weight DESC",
                (canonical_fact_key,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM question_keywords ORDER BY id ASC").fetchall()
        return [dict(r) for r in rows]


def list_answer_formats() -> list[dict[str, Any]]:
    init_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute("SELECT * FROM answer_formats ORDER BY format_key ASC").fetchall()]


def list_field_format_rules() -> list[dict[str, Any]]:
    init_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute("SELECT * FROM field_format_rules ORDER BY priority ASC, id ASC").fetchall()]


def seed_canonical_knowledge(*, seed_qa_bank: bool = False) -> dict[str, Any]:
    """
    Initialize confirmed candidate facts from Section 3 & profile_data.json,
    clean/audit legacy corrupt qa_bank entries, and optionally enrich qa_bank
    with canonical questions (used for production DB migration).
    """
    init_db()
    confirmed = [
        ("date_of_birth", "1994-01-08", "date", "ISO-8601", "identity"),
        ("last_working_day", "2025-12-10", "date", "ISO-8601", "employment"),
        ("employment_status", "Not employed", "text", "", "employment"),
        ("last_employer", "WhiteOak Capital Asset Management Limited", "text", "", "employment"),
        ("current_company", "WhiteOak Capital Asset Management Limited", "text", "", "employment"),
        ("last_designation", "Cloud Engineer - Assistant Manager", "text", "", "employment"),
        ("current_title", "Cloud Engineer - Assistant Manager", "text", "", "employment"),
        ("last_drawn_ctc", "16", "currency", "INR_LPA", "compensation"),
        ("expected_ctc", "18", "currency", "INR_LPA", "compensation"),
    ]
    for fk, val, dtype, unit, cat in confirmed:
        upsert_candidate_fact(
            fk,
            val,
            data_type=dtype,
            unit=unit,
            category=cat,
            verified=True,
            source="confirmed_fact",
            resolve_conflict=True,
        )

    sync_res = sync_candidate_facts_from_profile(profile_path=PROFILE_PATH, source="profile_import", resolve_conflicts=False)

    # Mark legacy corrupt '>>' qa_bank captures unverified without deleting history
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute(
            "UPDATE qa_bank SET verification_status = 'unverified', execution_status = 'corrupt_legacy' WHERE TRIM(answer) IN ('>>', '<<')"
        )
        conn.commit()

    if seed_qa_bank:
        facts_map = {f["fact_key"]: f["fact_value"] for f in list_candidate_facts()}
        for concept in CANONICAL_CONCEPTS_SEED:
            fk = concept["fact_key"]
            ans = facts_map.get(fk, "")
            if fk == "last_drawn_ctc" and ans:
                ans = f"{ans} LPA"
            elif fk == "expected_ctc" and ans:
                ans = f"{ans} LPA"
            elif fk == "last_working_day" and ans == "2025-12-10":
                ans = "10 December 2025"
            elif fk == "notice_period_days":
                ans = "Immediate"
            elif fk == "preferred_locations":
                ans = "Mumbai, Navi Mumbai, Thane and Pune. Open to suitable remote and hybrid opportunities."
            elif fk == "age" and facts_map.get("date_of_birth"):
                ans = "Calculated dynamically from DOB (1994-01-08)"
            if not ans:
                continue
            save_qa(
                concept["canonical_question"],
                ans,
                source="profile_verified",
                category=concept["category"],
                answer_source="profile_verified",
                verification_status="verified",
                canonical_question=concept["canonical_question"],
                canonical_fact_key=fk,
                keywords=concept["keywords"],
                alternative_phrasings=concept["aliases"],
                expected_answer_type=concept["expected_answer_type"],
                confidence=0.98,
                question_id=f"canon_{fk}",
            )

    return sync_res


SKILL_PROFILE_PATH = Path(r"c:\Users\opcode\Downloads\AI_Job_Requirement\candidate-profile\profile.json")


def import_personal_profile_from_skill(skill_profile_path: Path = SKILL_PROFILE_PATH) -> dict[str, Any]:
    """
    Import ONLY verified personal identity, contact details (active personal vs former employer email),
    online profile links, education, and certifications from the Universal Job Application Skill.
    Never imports PAN, Aadhaar, EPFO UAN, or instruction text. Flags location conflicts for review.
    """
    if not skill_profile_path.exists():
        raise FileNotFoundError(f"Skill profile not found: {skill_profile_path}")
    raw = json.loads(skill_profile_path.read_text(encoding="utf-8"))
    identity = raw.get("identity", {}) or {}
    contact = raw.get("contact", {}) or {}
    links = contact.get("links", {}) or {}
    education_list = raw.get("education", []) or []
    certs_list = raw.get("certifications", []) or []

    be_edu = next((e for e in education_list if "bachelor" in str(e.get("degree", "")).lower() or "b.e." in str(e.get("degree", "")).lower()), {})
    highest_degree = ""
    if be_edu:
        deg = str(be_edu.get("degree") or "").strip()
        spec = str(be_edu.get("specialization") or "").strip()
        highest_degree = f"{deg} in {spec}" if deg and spec else (deg or spec)

    cert_parts = []
    for c in certs_list:
        name = str(c.get("name") or "").strip()
        if not name:
            continue
        if c.get("valid_from") and c.get("valid_to"):
            cert_parts.append(f"{name} (Valid {c['valid_from']} to {c['valid_to']})")
        elif c.get("year"):
            cert_parts.append(f"{name} ({c['year']})")
        else:
            cert_parts.append(name)

    personal_emails = [str(e).strip() for e in (contact.get("emails") or []) if str(e).strip()]
    primary_email = personal_emails[0] if personal_emails else ""
    secondary_email = personal_emails[1] if len(personal_emails) > 1 else ""
    former_work_email = str(contact.get("former_work_email") or "").strip()

    phone_full = str(contact.get("phone") or "").strip()
    phone_digits = re.sub(r"^\+91\s*", "", phone_full).strip()

    import_specs: list[tuple[str, Any, str, str, str]] = [
        ("first_name", identity.get("first_name"), "text", "", "personal"),
        ("last_name", identity.get("last_name"), "text", "", "personal"),
        ("full_name", identity.get("full_name"), "text", "", "personal"),
        ("preferred_full_name", identity.get("preferred_full_name"), "text", "", "personal"),
        ("date_of_birth", identity.get("dob"), "date", "ISO-8601", "personal"),
        ("place_of_birth", identity.get("place_of_birth"), "text", "", "personal"),
        ("nationality", identity.get("nationality"), "text", "", "personal"),
        ("country", identity.get("country_of_residence"), "text", "", "location"),
        ("country_of_residence", identity.get("country_of_residence"), "text", "", "location"),
        ("languages", ", ".join(str(x) for x in (identity.get("languages") or [])), "text", "", "personal"),
        ("valid_indian_passport", "Yes" if identity.get("valid_indian_passport") else "No", "boolean", "", "personal"),
        ("email", primary_email, "text", "active_personal_primary", "contact"),
        ("primary_email", primary_email, "text", "active_personal_primary", "contact"),
        ("alt_email", secondary_email, "text", "active_personal_secondary", "contact"),
        ("active_personal_emails", ", ".join(personal_emails), "text", "active_personal", "contact"),
        ("former_work_email", former_work_email, "text", "former_employer_email", "contact"),
        ("phone", phone_digits, "text", "10_digit_in", "contact"),
        ("phone_with_code", phone_full, "text", "E164_IN", "contact"),
        ("linkedin", str(links.get("linkedin") or "").rstrip("/"), "text", "url", "links"),
        ("github", str(links.get("github") or "").strip(), "text", "url", "links"),
        ("portfolio", str(links.get("portfolio") or "").strip(), "text", "url", "links"),
        ("medium", str(links.get("medium") or "").strip(), "text", "url", "links"),
        ("highest_degree", highest_degree, "text", "", "education"),
        ("college", str(be_edu.get("college") or "").strip(), "text", "", "education"),
        ("university", str(be_edu.get("university") or "").strip(), "text", "", "education"),
        ("graduation_year", str(be_edu.get("completion_year") or "").strip(), "integer", "year", "education"),
        ("certifications", ", ".join(cert_parts), "text", "", "skills"),
    ]

    imported: list[dict[str, str]] = []
    skipped: list[str] = []
    conflicts: list[dict[str, str]] = []
    src = "universal_job_application_skill"

    for fk, val, dtype, unit, cat in import_specs:
        if val is None or str(val).strip() == "":
            skipped.append(fk)
            continue
        if is_sensitive_statutory_field(fk) or is_sensitive_statutory_field(str(val)):
            skipped.append(fk)
            continue
        row = upsert_candidate_fact(
            fk,
            val,
            data_type=dtype,
            unit=unit,
            category=cat,
            verified=True,
            source=src,
            resolve_conflict=True,
        )
        imported.append({"fact_key": fk, "fact_value": row["fact_value"], "category": cat, "unit": unit})

    # Location conflict detection: keep latest verified location, flag outdated value for review
    loc_obj = identity.get("current_location", {}) or {}
    loc_checks = [
        ("city", str(loc_obj.get("city") or "").strip()),
        ("current_location", str(loc_obj.get("display") or "").strip()),
    ]
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    skill_updated = str(raw.get("last_updated") or "unknown")
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        for loc_key, skill_val in loc_checks:
            if not skill_val:
                continue
            existing = conn.execute("SELECT * FROM candidate_facts WHERE fact_key = ?", (loc_key,)).fetchone()
            if existing and (existing["fact_value"] or "").strip():
                ex_val = existing["fact_value"].strip()
                if ex_val.lower() != skill_val.lower():
                    note = f"Skill profile.json ({skill_updated}: '{skill_val}') conflicts with latest verified SQLite fact ('{ex_val}')"
                    conn.execute(
                        "UPDATE candidate_facts SET conflict_status = 'review_conflict', conflict_note = ?, updated_at = ? WHERE fact_key = ?",
                        (note, now, loc_key),
                    )
                    conn.execute(
                        "INSERT INTO answer_provenance (target_type, target_key, answer_value, source, verification_status, confidence, note, created_at) VALUES ('candidate_fact', ?, ?, ?, 'conflict', 0.5, ?, ?)",
                        (loc_key, skill_val, src, note, now),
                    )
                    conflicts.append({"fact_key": loc_key, "existing_latest": ex_val, "skill_value": skill_val, "note": note})
            else:
                upsert_candidate_fact(loc_key, skill_val, data_type="text", category="location", verified=True, source=src, resolve_conflict=True)
                imported.append({"fact_key": loc_key, "fact_value": skill_val, "category": "location", "unit": ""})
        conn.commit()

    return {"imported": imported, "skipped": skipped, "conflicts": conflicts}


ALLOWED_SKILL_LEVELS = {"production", "development", "testing", "lab", "theoretical", "unknown"}


def _hydrate_skill_row(d: dict[str, Any]) -> dict[str, Any]:
    d["evidence_sources"] = json.loads(d.get("evidence_sources_json") or "[]")
    d["evidence_ids"] = json.loads(d.get("evidence_ids_json") or "[]")
    d["aliases"] = json.loads(d.get("aliases_json") or "[]")
    d["employment_periods"] = json.loads(d.get("employment_periods_json") or "[]")
    d["candidate_approved"] = bool(d.get("candidate_approved"))
    d["technology"] = d.get("skill", "")
    d["experience_type"] = d.get("experience_level", "unknown")
    d["verification_status"] = d.get("evidence_status", "pending")
    return d


def upsert_skill_evidence(
    skill: str,
    *,
    experience_level: str = "production",
    experience_years: float | None = None,
    experience_months: int | None = None,
    evidence_status: str = "verified",
    candidate_approved: bool | None = None,
    evidence_sources: list[str] | None = None,
    evidence_ids: list[str] | None = None,
    aliases: list[str] | None = None,
    employment_periods: list[str] | None = None,
    last_verified_at: str | None = None,
    evidence_id: str | None = None,
    changed_by: str = "system",
    reason: str = "",
) -> dict[str, Any]:
    """Store explicit technology-specific experience evidence without inventing durations."""
    clean_skill = (skill or "").strip()
    if not clean_skill:
        raise ValueError("skill is required")
    norm_skill = re.sub(r"[^a-z0-9.+#]+", " ", clean_skill.lower()).strip()
    level = (experience_level or "unknown").strip().lower()
    if level not in ALLOWED_SKILL_LEVELS:
        raise ValueError(f"Unsupported experience_level '{experience_level}'")
    ev_id = (evidence_id or f"ev_skill_{re.sub(r'[^a-z0-9]+', '_', norm_skill).strip('_')}").strip()
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    init_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        prev = conn.execute("SELECT * FROM candidate_skill_evidence WHERE evidence_id = ?", (ev_id,)).fetchone()
        prev_d = dict(prev) if prev else None
        approved_flag = (
            (1 if candidate_approved else 0)
            if candidate_approved is not None
            else (int(prev_d.get("candidate_approved") or 0) if prev_d else 0)
        )
        approved_at = now if (candidate_approved is True and not (prev_d and prev_d.get("candidate_approved"))) else (prev_d.get("approved_at") if prev_d else None)
        conn.execute(
            """
            INSERT INTO candidate_skill_evidence (
                evidence_id, skill, normalized_skill, experience_level, experience_years,
                experience_months, evidence_status, candidate_approved,
                evidence_sources_json, evidence_ids_json, aliases_json, employment_periods_json,
                last_verified_at, approved_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(evidence_id) DO UPDATE SET
                skill = excluded.skill,
                normalized_skill = excluded.normalized_skill,
                experience_level = excluded.experience_level,
                experience_years = excluded.experience_years,
                experience_months = excluded.experience_months,
                evidence_status = excluded.evidence_status,
                candidate_approved = excluded.candidate_approved,
                evidence_sources_json = excluded.evidence_sources_json,
                evidence_ids_json = excluded.evidence_ids_json,
                aliases_json = excluded.aliases_json,
                employment_periods_json = excluded.employment_periods_json,
                last_verified_at = excluded.last_verified_at,
                approved_at = excluded.approved_at,
                updated_at = excluded.updated_at
            """,
            (
                ev_id,
                clean_skill,
                norm_skill,
                level,
                experience_years,
                experience_months,
                evidence_status,
                approved_flag,
                json.dumps(evidence_sources or []),
                json.dumps(evidence_ids or []),
                json.dumps(aliases or []),
                json.dumps(employment_periods or []),
                last_verified_at,
                approved_at,
                now,
            ),
        )
        if prev_d is None or (
            prev_d.get("experience_years") != experience_years
            or prev_d.get("experience_months") != experience_months
            or prev_d.get("experience_level") != level
            or bool(prev_d.get("candidate_approved")) != bool(approved_flag)
        ):
            conn.execute(
                """
                INSERT INTO experience_approval_log (
                    evidence_id, technology, previous_years, new_years,
                    previous_months, new_months, previous_level, new_level,
                    candidate_approved, changed_by, reason, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ev_id,
                    clean_skill,
                    prev_d.get("experience_years") if prev_d else None,
                    experience_years,
                    prev_d.get("experience_months") if prev_d else None,
                    experience_months,
                    prev_d.get("experience_level", "") if prev_d else "",
                    level,
                    approved_flag,
                    changed_by,
                    reason,
                    now,
                ),
            )
        conn.commit()
        row = dict(conn.execute("SELECT * FROM candidate_skill_evidence WHERE evidence_id = ?", (ev_id,)).fetchone())
        return _hydrate_skill_row(row)


def approve_skill_evidence(
    skill: str,
    *,
    experience_years: float | None = None,
    experience_months: int | None = None,
    experience_level: str = "production",
    aliases: list[str] | None = None,
    evidence_ids: list[str] | None = None,
    reason: str = "candidate_approved",
) -> dict[str, Any]:
    """Candidate approval endpoint helper: marks duration reusable & verified."""
    existing = get_skill_evidence(skill)
    merged_aliases = list(dict.fromkeys((existing.get("aliases", []) if existing else []) + (aliases or [])))
    merged_ev_ids = list(dict.fromkeys((existing.get("evidence_ids", []) if existing else []) + (evidence_ids or [])))
    merged_sources = list(dict.fromkeys((existing.get("evidence_sources", []) if existing else []) + ["candidate_approved"]))
    return upsert_skill_evidence(
        skill,
        experience_level=experience_level,
        experience_years=experience_years,
        experience_months=experience_months,
        evidence_status="verified",
        candidate_approved=True,
        evidence_sources=merged_sources,
        evidence_ids=merged_ev_ids,
        aliases=merged_aliases,
        last_verified_at=datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"),
        changed_by="candidate",
        reason=reason,
    )


def get_skill_evidence(skill: str) -> dict[str, Any] | None:
    norm_skill = re.sub(r"[^a-z0-9.+#]+", " ", (skill or "").lower()).strip()
    if not norm_skill:
        return None
    init_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM candidate_skill_evidence WHERE normalized_skill = ? ORDER BY updated_at DESC LIMIT 1",
            (norm_skill,),
        ).fetchone()
        if row:
            return _hydrate_skill_row(dict(row))
        for r in conn.execute("SELECT * FROM candidate_skill_evidence ORDER BY updated_at DESC").fetchall():
            d = _hydrate_skill_row(dict(r))
            for alias in d.get("aliases", []):
                norm_alias = re.sub(r"[^a-z0-9.+#]+", " ", str(alias).lower()).strip()
                if norm_alias and norm_alias == norm_skill:
                    return d
        return None


def list_skill_evidence() -> list[dict[str, Any]]:
    init_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        return [_hydrate_skill_row(dict(r)) for r in conn.execute("SELECT * FROM candidate_skill_evidence ORDER BY skill ASC").fetchall()]


def list_experience_approval_log(limit: int = 100) -> list[dict[str, Any]]:
    init_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        return [
            dict(r)
            for r in conn.execute("SELECT * FROM experience_approval_log ORDER BY id DESC LIMIT ?", (max(1, limit),)).fetchall()
        ]


def upsert_candidate_preference(
    pref_key: str,
    pref_value: str,
    *,
    confirmed: bool = True,
    source: str = "manual",
) -> dict[str, Any]:
    pk = re.sub(r"[^a-z0-9_]+", "_", (pref_key or "").strip().lower()).strip("_")
    if not pk:
        raise ValueError("pref_key is required")
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    init_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute(
            """
            INSERT INTO candidate_preferences (pref_key, pref_value, confirmed, source, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(pref_key) DO UPDATE SET
                pref_value = excluded.pref_value,
                confirmed = excluded.confirmed,
                source = excluded.source,
                updated_at = excluded.updated_at
            """,
            (pk, (pref_value or "").strip(), 1 if confirmed else 0, source, now),
        )
        conn.commit()
        return dict(conn.execute("SELECT * FROM candidate_preferences WHERE pref_key = ?", (pk,)).fetchone())


def get_candidate_preference(pref_key: str) -> dict[str, Any] | None:
    pk = re.sub(r"[^a-z0-9_]+", "_", (pref_key or "").strip().lower()).strip("_")
    if not pk:
        return None
    init_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM candidate_preferences WHERE pref_key = ?", (pk,)).fetchone()
        return dict(row) if row else None


def list_candidate_preferences() -> list[dict[str, Any]]:
    init_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute("SELECT * FROM candidate_preferences ORDER BY pref_key ASC").fetchall()]


def migrate_phase3_knowledge_cleanup() -> dict[str, Any]:
    """
    Remove global default_tool_experience_years fallback from SQLite,
    update canonical expected_ctc to 18 LPA (flagging stale 22 LPA conflicts),
    and seed explicit confirmed interview availability preferences.
    """
    init_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        deleted = conn.execute("DELETE FROM candidate_facts WHERE fact_key = 'default_tool_experience_years'").rowcount
        conn.commit()
    upsert_candidate_fact("expected_ctc", "18", data_type="currency", unit="INR_LPA", category="compensation", verified=True, source="manual", resolve_conflict=True)
    sync_res = sync_candidate_facts_from_profile(resolve_conflicts=True)
    export_profile_json_from_facts()
    upsert_candidate_preference("virtual_interview_availability", "Yes", confirmed=True, source="candidate_confirmed")
    upsert_candidate_preference("evening_interview_availability", "Yes", confirmed=True, source="candidate_confirmed")
    return {"removed_default_tool_facts": deleted, "expected_ctc": "18", "sync": sync_res}


_SNAPSHOT_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "during",
    "ensure", "for", "from", "have", "how", "if", "in", "is", "it", "many", "much",
    "of", "on", "or", "please", "provide", "the", "this", "to", "us", "what", "when",
    "where", "which", "who", "will", "with", "would", "you", "your",
}

_SNAPSHOT_SYNONYMS: list[tuple[str, list[str]]] = [
    ("background verification", ["bgv", "background check", "employment verification", "verification process"]),
    ("bgv", ["background verification", "background check", "employment verification"]),
    ("notice period", ["joining availability", "earliest joining", "coordinate during notice"]),
    ("coordinating", ["verification coordination", "coordinate during notice"]),
    ("salary", ["ctc", "compensation", "package"]),
    ("ctc", ["salary", "compensation"]),
    ("relocate", ["relocation", "willing to relocate"]),
    ("work authorization", ["visa sponsorship", "legally authorized"]),
    ("virtual interview", ["interview availability", "online interview"]),
]


def generate_snapshot_keywords_and_aliases(question: str) -> tuple[str, list[str], list[str]]:
    """Deterministically generate canonical_question, keywords, and meaning-preserving aliases."""
    q_clean = re.sub(r"\s+", " ", (question or "").strip())
    q_low = q_clean.lower()
    raw_tokens = re.findall(r"[a-z0-9\+\#\.]{2,}", q_low)
    content_tokens = [t for t in raw_tokens if t not in _SNAPSHOT_STOPWORDS]

    keywords: list[str] = []
    aliases: list[str] = []

    for i in range(len(content_tokens) - 1):
        bigram = f"{content_tokens[i]} {content_tokens[i + 1]}"
        if bigram not in keywords:
            keywords.append(bigram)
    for t in content_tokens:
        if t not in keywords:
            keywords.append(t)

    for trigger, expansions in _SNAPSHOT_SYNONYMS:
        if trigger in q_low:
            if trigger not in keywords:
                keywords.append(trigger)
            for exp in expansions:
                if exp not in keywords:
                    keywords.append(exp)
                if len(exp.split()) >= 2 and exp not in aliases:
                    aliases.append(exp)

    canon_q = q_clean.rstrip("* ").strip()
    if len(content_tokens) >= 2:
        short_phrase = " ".join(content_tokens[:6])
        if short_phrase not in aliases and short_phrase.lower() != canon_q.lower():
            aliases.append(short_phrase)

    return canon_q, keywords[:16], aliases[:8]


def classify_semantic_answer_type(control_type: str, question: str, answer: str, options: list[Any] | None = None) -> str:
    ct = (control_type or "").lower()
    q_low = (question or "").lower()
    a_low = (answer or "").strip().lower()
    if ct == "checkbox" or re.search(r"\b(consent|privacy|terms|gdpr|acknowledge|certify|declaration)\b", q_low):
        return "consent"
    if ct == "date" or re.fullmatch(r"\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4}", a_low):
        return "date"
    if ct == "number" or re.fullmatch(r"-?\d+(?:\.\d+)?", a_low):
        return "number"
    if a_low in ("yes", "no", "true", "false"):
        return "boolean"
    if ct == "checkbox_group":
        return "multiple_choice"
    if ct in ("radio_group", "select", "combobox"):
        return "single_choice"
    return "text"


_SENSITIVE_SNAPSHOT_RE = re.compile(
    r"\b(?:pan\s*(?:card|number)?|aadhaar|aadhar|epfo|uan|ssn|social\s*security|"
    r"bank\s*account|ifsc|routing\s*number|credit\s*card|debit\s*card|cvv|otp|password|passcode|pin\s*code)\b",
    re.I,
)
_CONSENT_SNAPSHOT_RE = re.compile(
    r"\b(?:consent|privacy\s*policy|terms\s*(?:and|&)\s*conditions|gdpr|acknowledge|certify|legal\s*declaration|i\s*agree)\b",
    re.I,
)
_OPAQUE_SNAPSHOT_RE = re.compile(r"^(?:(?:ca|q|field|input|ctrl|auto)[_-]?\d+|[a-z0-9]{14,}|[a-f0-9-]{16,})$", re.I)


def save_snapshot_batch(
    *,
    snapshot_id: str,
    portal: str = "",
    company: str = "",
    job_title: str = "",
    job_url: str = "",
    items: list[dict[str, Any]],
    dry_run: bool = False,
) -> dict[str, Any]:
    """
    Idempotently capture and save eligible user-completed Q&A pairs from a portal snapshot
    into qa_bank with duplicate/conflict protection, keyword/alias generation, and safety filtering.
    When dry_run=True, classifies and checks duplicates/conflicts without writing to SQLite.
    """
    init_db()
    sid = (snapshot_id or "").strip() or f"snap_{int(datetime.now(IST).timestamp())}"
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")

    if not dry_run:
        with closing(sqlite3.connect(DB_PATH)) as conn:
            conn.row_factory = sqlite3.Row
            prev = conn.execute("SELECT summary_json FROM snapshot_history WHERE snapshot_id = ?", (sid,)).fetchone()
            if prev:
                cached = json.loads(prev["summary_json"] or "{}")
                cached["idempotent"] = True
                return cached

    totals = {
        "detected": len(items),
        "answered": 0,
        "saved": 0,
        "duplicate_skipped": 0,
        "alias_updated": 0,
        "review_required": 0,
        "protected_skipped": 0,
        "unanswered_skipped": 0,
        "invalid": 0,
        "failed": 0,
    }
    results: list[dict[str, Any]] = []

    for idx, item in enumerate(items):
        try:
            q_text = re.sub(r"\s+", " ", str(item.get("original_question") or item.get("question_text") or "").strip())
            ans = str(item.get("answer") or item.get("current_value") or "").strip()
            ct = str(item.get("control_type") or "short_text").strip().lower()
            qid = str(item.get("question_id") or item.get("field_id") or f"snap_q_{idx + 1}").strip()
            opts = list(item.get("available_options") or [])
            hidden = bool(item.get("hidden"))
            disabled = bool(item.get("disabled"))
            committed = item.get("committed", True)
            dom_verified = item.get("dom_verified", True)

            # 1. Protected / hidden / disabled / file / password / sensitive
            if hidden or disabled or ct in ("file", "password", "hidden"):
                totals["protected_skipped"] += 1
                results.append({"question_id": qid, "original_question": q_text, "status": "protected_skipped", "reason": "Hidden, disabled, file, or password control"})
                continue

            if _SENSITIVE_SNAPSHOT_RE.search(f"{q_text} {qid}"):
                totals["protected_skipped"] += 1
                results.append({"question_id": qid, "original_question": q_text, "status": "protected_skipped", "reason": "Sensitive statutory/financial/auth identifier excluded"})
                continue

            # 2. Unanswered
            if not ans:
                totals["unanswered_skipped"] += 1
                results.append({"question_id": qid, "original_question": q_text, "status": "unanswered_skipped", "reason": "Empty answer"})
                continue

            totals["answered"] += 1

            # 3. Missing or opaque question text
            if not q_text or _OPAQUE_SNAPSHOT_RE.match(q_text):
                totals["invalid"] += 1
                results.append({"question_id": qid, "original_question": q_text, "status": "invalid", "reason": "Missing meaningful question text"})
                continue

            # 4. Consent / legal declarations -> never store as reusable automatic Yes/No
            if ct == "checkbox" or _CONSENT_SNAPSHOT_RE.search(q_text):
                totals["review_required"] += 1
                results.append({"question_id": qid, "original_question": q_text, "status": "review_required", "reason": "Consent/legal declaration is protected and not stored as reusable Yes/No"})
                continue

            # 5. Uncommitted autocomplete / combobox -> REVIEW
            if ct == "combobox" and committed is False:
                totals["review_required"] += 1
                results.append({"question_id": qid, "original_question": q_text, "status": "review_required", "reason": "Autocomplete text not committed to a selected option"})
                continue

            sem_type = str(item.get("semantic_answer_type") or "").strip() or classify_semantic_answer_type(ct, q_text, ans, opts)
            canon_q, gen_kws, gen_aliases = generate_snapshot_keywords_and_aliases(q_text)
            if item.get("keywords"):
                gen_kws = list(dict.fromkeys([str(k).lower() for k in item["keywords"]] + gen_kws))[:16]
            if item.get("alternative_phrasings"):
                gen_aliases = list(dict.fromkeys([str(a) for a in item["alternative_phrasings"]] + gen_aliases))[:8]

            norm_q = _normalize(q_text)
            ans_norm = _normalize(ans)

            # 6. Duplicate & conflict detection against existing qa_bank + aliases
            with closing(sqlite3.connect(DB_PATH)) as conn:
                conn.row_factory = sqlite3.Row
                exact_row = conn.execute("SELECT * FROM qa_bank WHERE normalized_question = ?", (norm_q,)).fetchone()
                if exact_row:
                    existing_ans = str(exact_row["answer"] or "").strip()
                    if _normalize(existing_ans) == ans_norm:
                        totals["duplicate_skipped"] += 1
                        results.append({"question_id": qid, "original_question": q_text, "status": "duplicate_skipped", "qa_id": exact_row["id"], "reason": "Exact duplicate with same answer"})
                        continue
                    # Different answer -> preserve existing verified answer, mark REVIEW
                    totals["review_required"] += 1
                    results.append({"question_id": qid, "original_question": q_text, "status": "review_required", "qa_id": exact_row["id"], "reason": f"Conflicting answer ('{ans}' vs existing '{existing_ans}'); preserved existing entry"})
                    continue

                # Check alias / high token-overlap similarity
                alias_hit = conn.execute(
                    "SELECT q.* FROM question_aliases a JOIN qa_bank q ON a.qa_id = q.id WHERE a.normalized_alias = ? LIMIT 1",
                    (norm_q,),
                ).fetchone()
                similar_row = alias_hit
                if not similar_row:
                    q_toks = set(re.findall(r"[a-z0-9]{2,}", norm_q)) - _SNAPSHOT_STOPWORDS
                    best_sim = 0.0
                    for cand in conn.execute("SELECT * FROM qa_bank WHERE verification_status = 'verified' ORDER BY updated_at DESC LIMIT 200").fetchall():
                        c_toks = set(re.findall(r"[a-z0-9]{2,}", _normalize(cand["original_question"]))) - _SNAPSHOT_STOPWORDS
                        if not q_toks or not c_toks:
                            continue
                        jacc = len(q_toks & c_toks) / len(q_toks | c_toks)
                        if jacc >= 0.72 and jacc > best_sim:
                            best_sim = jacc
                            similar_row = cand

                if similar_row:
                    sim_ans = str(similar_row["answer"] or "").strip()
                    if _normalize(sim_ans) == ans_norm:
                        if not dry_run:
                            # Same verified answer & meaning -> add alias/keywords without creating duplicate row
                            conn.execute(
                                "INSERT OR IGNORE INTO question_aliases (qa_id, canonical_fact_key, alias_text, normalized_alias, created_at) VALUES (?, ?, ?, ?, ?)",
                                (similar_row["id"], similar_row["canonical_fact_key"] or "", q_text, norm_q, now),
                            )
                            for kw in gen_kws:
                                conn.execute(
                                    "INSERT OR IGNORE INTO question_keywords (qa_id, canonical_fact_key, keyword, weight) VALUES (?, ?, ?, 1.0)",
                                    (similar_row["id"], similar_row["canonical_fact_key"] or "", kw),
                                )
                            conn.commit()
                        totals["alias_updated"] += 1
                        results.append({"question_id": qid, "original_question": q_text, "answer": ans, "control_type": ct, "status": "alias_updated", "qa_id": similar_row["id"], "keywords": gen_kws, "reason": "Added alias/keywords to existing verified entry"})
                        continue
                    totals["review_required"] += 1
                    results.append({"question_id": qid, "original_question": q_text, "answer": ans, "control_type": ct, "status": "review_required", "qa_id": similar_row["id"], "reason": f"Similar question has conflicting answer ('{ans}' vs '{sim_ans}')"})
                    continue

            # 7. Save new verified snapshot entry
            ver_status = "verified" if dom_verified else "unverified"
            if not dry_run:
                save_qa(
                    q_text,
                    ans,
                    source="manual_snapshot",
                    category=str(item.get("category") or "custom_screening"),
                    company=company,
                    job_title=job_title,
                    answer_source="user_approved",
                    execution_status="snapshot_saved",
                    verification_status=ver_status,
                    canonical_question=canon_q,
                    keywords=gen_kws,
                    alternative_phrasings=gen_aliases,
                    expected_answer_type=sem_type,
                    confidence=1.0 if dom_verified else 0.7,
                    question_id=qid,
                    portal=portal,
                    job_url=job_url,
                    control_type=ct,
                    semantic_answer_type=sem_type,
                    available_options=opts,
                    capture_source="manual_snapshot",
                    snapshot_id=sid,
                )
            totals["saved"] += 1
            results.append({"question_id": qid, "original_question": q_text, "answer": ans, "control_type": ct, "status": "saved", "keywords": gen_kws})
        except Exception as exc:
            totals["failed"] += 1
            results.append({"question_id": str(item.get("question_id") or idx), "original_question": str(item.get("original_question") or ""), "status": "failed", "reason": str(exc)})

    summary = {"snapshot_id": sid, "idempotent": False, "dry_run": dry_run, "portal": portal, "totals": totals, "results": results}
    if not dry_run:
        with closing(sqlite3.connect(DB_PATH)) as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO snapshot_history (snapshot_id, portal, company, job_title, job_url, summary_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (sid, portal, company, job_title, job_url, json.dumps(summary), now),
            )
            conn.commit()
    return summary


# ---------------------------------------------------------------------------
# Control Room Observability & Diagnostics Persistence
# ---------------------------------------------------------------------------
_SENSITIVE_DIAG_KEY_RE = re.compile(
    r"(password|passcode|otp|pin\b|secret|token|bearer|api[_-]?key|pan\b|aadhaar|aadhar|ssn|social\s*security|bank\s*account|ifsc|cvv|card\s*number|credit\s*card|debit\s*card)",
    re.I,
)
_SENSITIVE_PAN_RE = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
_SENSITIVE_AADHAAR_RE = re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b")
_SENSITIVE_TOKEN_RE = re.compile(r"\b(?:sk-[A-Za-z0-9]{12,}|Bearer\s+[A-Za-z0-9._-]{10,})\b", re.I)


def redact_sensitive_text(val: Any, *, field_hint: str = "") -> str:
    s = str(val or "").strip()
    if not s:
        return ""
    if field_hint and _SENSITIVE_DIAG_KEY_RE.search(field_hint):
        return "[REDACTED_SENSITIVE]"
    s = _SENSITIVE_PAN_RE.sub("[REDACTED_PAN]", s)
    s = _SENSITIVE_AADHAAR_RE.sub("[REDACTED_ID]", s)
    s = _SENSITIVE_TOKEN_RE.sub("[REDACTED_TOKEN]", s)
    if len(s) > 400:
        s = s[:397] + "..."
    return s


def sanitize_url_for_diag(url: str) -> str:
    u = str(url or "").strip()
    if not u:
        return ""
    if "?" in u:
        base, qs = u.split("?", 1)
        safe_params = []
        for part in qs.split("&"):
            k = part.split("=", 1)[0].lower()
            if any(s in k for s in ("token", "auth", "secret", "key", "password", "code", "session")):
                safe_params.append(f"{k}=[REDACTED]")
            else:
                safe_params.append(part)
        return base + "?" + "&".join(safe_params)
    return u


def record_diagnostic_event(
    event_name: str,
    message: str = "",
    *,
    event_id: str = "",
    correlation_id: str = "",
    application_run_id: str = "",
    request_id: str = "",
    snapshot_id: str = "",
    level: str = "INFO",
    component: str = "backend",
    feature: str = "autofill",
    portal: str = "",
    company: str = "",
    job_title: str = "",
    tab_id: str = "",
    tab_url: str = "",
    question_id: str = "",
    field_id: str = "",
    step: str = "",
    status: str = "",
    error_code: str = "",
    technical_details: str = "",
    expected_value_safe: str = "",
    actual_value_safe: str = "",
    recovery_action: str = "",
    recovery_result: str = "",
    user_action_required: str = "",
    max_retention: int = 2000,
) -> dict[str, Any]:
    import uuid as _uuid

    eid = (event_id or "").strip() or f"evt_{_uuid.uuid4().hex[:14]}"
    now_iso = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    lvl = (level or "INFO").upper()
    if lvl not in ("INFO", "WARNING", "ERROR", "CRITICAL", "SUCCESS"):
        lvl = "INFO"

    field_hint = f"{question_id} {field_id} {message}"
    row_dict = {
        "event_id": eid,
        "correlation_id": str(correlation_id or ""),
        "application_run_id": str(application_run_id or ""),
        "request_id": str(request_id or ""),
        "snapshot_id": str(snapshot_id or ""),
        "timestamp": now_iso,
        "level": lvl,
        "component": str(component or "backend"),
        "feature": str(feature or "autofill"),
        "event_name": str(event_name or "EVENT"),
        "portal": str(portal or ""),
        "company": str(company or ""),
        "job_title": str(job_title or ""),
        "tab_id": str(tab_id or ""),
        "tab_url": sanitize_url_for_diag(tab_url),
        "question_id": str(question_id or ""),
        "field_id": str(field_id or ""),
        "step": str(step or ""),
        "status": str(status or ""),
        "error_code": str(error_code or ""),
        "message": redact_sensitive_text(message),
        "technical_details": redact_sensitive_text(technical_details),
        "expected_value_safe": redact_sensitive_text(expected_value_safe, field_hint=field_hint),
        "actual_value_safe": redact_sensitive_text(actual_value_safe, field_hint=field_hint),
        "recovery_action": redact_sensitive_text(recovery_action),
        "recovery_result": redact_sensitive_text(recovery_result),
        "user_action_required": redact_sensitive_text(user_action_required),
    }

    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO diagnostic_events (
                event_id, correlation_id, application_run_id, request_id, snapshot_id,
                timestamp, level, component, feature, event_name, portal, company,
                job_title, tab_id, tab_url, question_id, field_id, step, status,
                error_code, message, technical_details, expected_value_safe,
                actual_value_safe, recovery_action, recovery_result, user_action_required
            )
            VALUES (
                :event_id, :correlation_id, :application_run_id, :request_id, :snapshot_id,
                :timestamp, :level, :component, :feature, :event_name, :portal, :company,
                :job_title, :tab_id, :tab_url, :question_id, :field_id, :step, :status,
                :error_code, :message, :technical_details, :expected_value_safe,
                :actual_value_safe, :recovery_action, :recovery_result, :user_action_required
            )
            """,
            row_dict,
        )
        if max_retention > 0:
            conn.execute(
                """
                DELETE FROM diagnostic_events
                WHERE id NOT IN (SELECT id FROM diagnostic_events ORDER BY id DESC LIMIT ?)
                """,
                (max_retention,),
            )
        conn.commit()
    return row_dict


def list_diagnostic_events(
    *,
    level: str = "",
    component: str = "",
    portal: str = "",
    application_run_id: str = "",
    error_code: str = "",
    search: str = "",
    date_from: str = "",
    date_to: str = "",
    limit: int = 120,
    offset: int = 0,
) -> list[dict[str, Any]]:
    where = ["1=1"]
    params: list[Any] = []
    if level and level.upper() != "ALL":
        where.append("UPPER(level) = ?")
        params.append(level.upper())
    if component and component.lower() != "all":
        where.append("LOWER(component) = ?")
        params.append(component.lower())
    if portal and portal.lower() != "all":
        where.append("LOWER(portal) = ?")
        params.append(portal.lower())
    if application_run_id:
        where.append("application_run_id = ?")
        params.append(application_run_id)
    if error_code:
        where.append("UPPER(error_code) LIKE ?")
        params.append(f"%{error_code.upper()}%")
    if date_from:
        where.append("timestamp >= ?")
        params.append(date_from)
    if date_to:
        where.append("timestamp <= ?")
        params.append(date_to + " 23:59:59" if len(date_to) == 10 else date_to)
    if search:
        q = f"%{search.lower()}%"
        where.append(
            "(LOWER(request_id) LIKE ? OR LOWER(field_id) LIKE ? OR LOWER(question_id) LIKE ? "
            "OR LOWER(error_code) LIKE ? OR LOWER(message) LIKE ? OR LOWER(event_name) LIKE ? "
            "OR LOWER(snapshot_id) LIKE ?)"
        )
        params.extend([q, q, q, q, q, q, q])

    sql = f"SELECT * FROM diagnostic_events WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ? OFFSET ?"
    params.extend([max(1, min(limit, 500)), max(0, offset)])
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]


def list_diagnostic_runs(limit: int = 30) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT
                application_run_id,
                MAX(portal) AS portal,
                MAX(company) AS company,
                MAX(job_title) AS job_title,
                MIN(timestamp) AS started_at,
                MAX(timestamp) AS last_event_at,
                COUNT(*) AS event_count,
                SUM(CASE WHEN UPPER(level) IN ('ERROR', 'CRITICAL') THEN 1 ELSE 0 END) AS error_count,
                SUM(CASE WHEN UPPER(level) = 'WARNING' THEN 1 ELSE 0 END) AS warning_count,
                (SELECT d2.event_name FROM diagnostic_events d2 WHERE d2.application_run_id = diagnostic_events.application_run_id ORDER BY d2.id DESC LIMIT 1) AS last_event,
                (SELECT d3.status FROM diagnostic_events d3 WHERE d3.application_run_id = diagnostic_events.application_run_id ORDER BY d3.id DESC LIMIT 1) AS last_status
            FROM diagnostic_events
            WHERE application_run_id != ''
            GROUP BY application_run_id
            ORDER BY MAX(id) DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_diagnostic_run_timeline(application_run_id: str) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM diagnostic_events WHERE application_run_id = ? ORDER BY id ASC",
            (application_run_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def record_snapshot_diagnostic(data: dict[str, Any]) -> dict[str, Any]:
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    sid = str(data.get("snapshot_id") or "")
    if not sid:
        return {}
    row = {
        "snapshot_id": sid,
        "application_run_id": str(data.get("application_run_id") or ""),
        "correlation_id": str(data.get("correlation_id") or ""),
        "target_tab_id": str(data.get("target_tab_id") or ""),
        "target_tab_url": sanitize_url_for_diag(str(data.get("target_tab_url") or "")),
        "portal": str(data.get("portal") or ""),
        "request_time": str(data.get("request_time") or now),
        "content_script_status": str(data.get("content_script_status") or ""),
        "capture_duration_ms": float(data.get("capture_duration_ms") or 0.0),
        "questions_detected": int(data.get("questions_detected") or 0),
        "answered_questions": int(data.get("answered_questions") or 0),
        "unanswered_questions": int(data.get("unanswered_questions") or 0),
        "records_saved": int(data.get("records_saved") or 0),
        "duplicates_skipped": int(data.get("duplicates_skipped") or 0),
        "protected_records": int(data.get("protected_records") or 0),
        "failed_records": int(data.get("failed_records") or 0),
        "status": str(data.get("status") or ""),
        "error_code": str(data.get("error_code") or ""),
        "summary_json": json.dumps(data.get("summary") or {}),
        "updated_at": now,
    }
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute(
            """
            INSERT INTO snapshot_diagnostics (
                snapshot_id, application_run_id, correlation_id, target_tab_id,
                target_tab_url, portal, request_time, content_script_status,
                capture_duration_ms, questions_detected, answered_questions,
                unanswered_questions, records_saved, duplicates_skipped,
                protected_records, failed_records, status, error_code,
                summary_json, updated_at
            )
            VALUES (
                :snapshot_id, :application_run_id, :correlation_id, :target_tab_id,
                :target_tab_url, :portal, :request_time, :content_script_status,
                :capture_duration_ms, :questions_detected, :answered_questions,
                :unanswered_questions, :records_saved, :duplicates_skipped,
                :protected_records, :failed_records, :status, :error_code,
                :summary_json, :updated_at
            )
            ON CONFLICT(snapshot_id) DO UPDATE SET
                application_run_id = COALESCE(NULLIF(excluded.application_run_id, ''), snapshot_diagnostics.application_run_id),
                correlation_id = COALESCE(NULLIF(excluded.correlation_id, ''), snapshot_diagnostics.correlation_id),
                target_tab_id = COALESCE(NULLIF(excluded.target_tab_id, ''), snapshot_diagnostics.target_tab_id),
                target_tab_url = COALESCE(NULLIF(excluded.target_tab_url, ''), snapshot_diagnostics.target_tab_url),
                portal = COALESCE(NULLIF(excluded.portal, ''), snapshot_diagnostics.portal),
                content_script_status = COALESCE(NULLIF(excluded.content_script_status, ''), snapshot_diagnostics.content_script_status),
                capture_duration_ms = CASE WHEN excluded.capture_duration_ms > 0 THEN excluded.capture_duration_ms ELSE snapshot_diagnostics.capture_duration_ms END,
                questions_detected = MAX(excluded.questions_detected, snapshot_diagnostics.questions_detected),
                answered_questions = MAX(excluded.answered_questions, snapshot_diagnostics.answered_questions),
                unanswered_questions = MAX(excluded.unanswered_questions, snapshot_diagnostics.unanswered_questions),
                records_saved = excluded.records_saved,
                duplicates_skipped = excluded.duplicates_skipped,
                protected_records = excluded.protected_records,
                failed_records = excluded.failed_records,
                status = COALESCE(NULLIF(excluded.status, ''), snapshot_diagnostics.status),
                error_code = COALESCE(NULLIF(excluded.error_code, ''), snapshot_diagnostics.error_code),
                summary_json = excluded.summary_json,
                updated_at = excluded.updated_at
            """,
            row,
        )
        conn.commit()
    return row


def list_snapshot_diagnostics(limit: int = 30) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM snapshot_diagnostics ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["summary"] = json.loads(d.get("summary_json") or "{}")
            except Exception:
                d["summary"] = {}
            out.append(d)
        return out


def get_diagnostic_overview() -> dict[str, Any]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        counts = dict(
            conn.execute(
                """
                SELECT
                    COUNT(*) AS total_events,
                    SUM(CASE WHEN UPPER(level) IN ('SUCCESS', 'INFO') AND status IN ('OK', 'PASSED', 'VERIFIED', 'SAVED', 'CONNECTED') THEN 1 ELSE 0 END) AS successful_ops,
                    SUM(CASE WHEN UPPER(level) = 'WARNING' THEN 1 ELSE 0 END) AS warnings,
                    SUM(CASE WHEN UPPER(level) = 'ERROR' THEN 1 ELSE 0 END) AS errors,
                    SUM(CASE WHEN UPPER(level) = 'CRITICAL' THEN 1 ELSE 0 END) AS critical_errors
                FROM diagnostic_events
                """
            ).fetchone()
        )
        active_runs = conn.execute(
            "SELECT COUNT(DISTINCT application_run_id) FROM diagnostic_events WHERE application_run_id != ''"
        ).fetchone()[0]
    return {
        "active_runs": int(active_runs or 0),
        "total_events": int(counts.get("total_events") or 0),
        "successful_ops": int(counts.get("successful_ops") or 0),
        "warnings": int(counts.get("warnings") or 0),
        "errors": int(counts.get("errors") or 0),
        "critical_errors": int(counts.get("critical_errors") or 0),
    }


def clear_diagnostic_events() -> dict[str, int]:
    """Clear only diagnostic telemetry tables; never touch applied_jobs, candidate_facts, or qa_bank."""
    with closing(sqlite3.connect(DB_PATH)) as conn:
        c1 = conn.execute("DELETE FROM diagnostic_events").rowcount
        c2 = conn.execute("DELETE FROM snapshot_diagnostics").rowcount
        conn.commit()
    return {"deleted_events": int(c1 or 0), "deleted_snapshots": int(c2 or 0)}


# ---------------------------------------------------------------------------
# Canonical Employment & Education Records + Chronological Validation
# ---------------------------------------------------------------------------
def _parse_iso_ym_or_ymd(val: str) -> str:
    s = str(val or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})(?:-(\d{2}))?$", s)
    if not m:
        return ""
    return f"{m.group(1)}-{m.group(2)}-{m.group(3) or '01'}"


def validate_employment_records(
    records: list[dict[str, Any]],
    *,
    verified_lwd: str = "2025-12-10",
) -> dict[str, Any]:
    """
    Validate employment records for:
    - duplicate companies
    - overlapping periods
    - future / impossible dates (e.g. > verified_lwd when not currently employed)
    - historical employers marked currently_working=True
    """
    conflicts: list[dict[str, Any]] = []
    seen_companies: dict[str, int] = {}
    normalized_intervals: list[tuple[str, str, str, int]] = []
    lwd_norm = _parse_iso_ym_or_ymd(verified_lwd)

    for idx, rec in enumerate(records):
        comp = str(rec.get("company") or "").strip()
        comp_low = comp.lower()
        cur_work = bool(rec.get("currently_working"))
        s_raw = str(rec.get("start_date") or "").strip()
        e_raw = str(rec.get("end_date") or "").strip()
        s_norm = _parse_iso_ym_or_ymd(s_raw)
        e_norm = _parse_iso_ym_or_ymd(e_raw)

        if comp_low:
            if comp_low in seen_companies:
                conflicts.append({
                    "index": idx,
                    "company": comp,
                    "type": "duplicate_company",
                    "reason": f"Duplicate employment record for '{comp}'",
                })
            seen_companies[comp_low] = idx

        if s_norm and e_norm and e_norm < s_norm:
            conflicts.append({
                "index": idx,
                "company": comp,
                "type": "inverted_dates",
                "reason": f"End date '{e_raw}' is earlier than start date '{s_raw}'",
            })

        if lwd_norm:
            if s_norm and s_norm > lwd_norm:
                conflicts.append({
                    "index": idx,
                    "company": comp,
                    "type": "future_employment_date",
                    "reason": f"Start date '{s_raw}' exceeds verified last working day '{verified_lwd}'",
                })
            if e_norm and e_norm > lwd_norm:
                conflicts.append({
                    "index": idx,
                    "company": comp,
                    "type": "future_employment_date",
                    "reason": f"End date '{e_raw}' exceeds verified last working day '{verified_lwd}'",
                })
            if cur_work:
                conflicts.append({
                    "index": idx,
                    "company": comp,
                    "type": "historical_marked_current",
                    "reason": f"Employer '{comp}' is marked currently_working=True despite verified LWD '{verified_lwd}'",
                })

        if s_norm:
            end_bound = e_norm or lwd_norm or "9999-12-31"
            for prev_comp, prev_s, prev_e, prev_idx in normalized_intervals:
                if s_norm < prev_e and end_bound > prev_s and comp_low != prev_comp.lower():
                    conflicts.append({
                        "index": idx,
                        "company": comp,
                        "type": "overlapping_period",
                        "reason": f"Period {s_raw}..{e_raw or 'present'} overlaps with '{prev_comp}' ({prev_s}..{prev_e})",
                    })
            normalized_intervals.append((comp, s_norm, end_bound, idx))

    return {"valid": len(conflicts) == 0, "conflicts": conflicts}


def upsert_employment_record(
    record_id: str,
    *,
    company: str,
    job_title: str,
    currently_working: bool = False,
    start_date: str = "",
    end_date: str = "",
    location: str = "",
    verified: bool = True,
    source: str = "profile_import",
) -> dict[str, Any]:
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute(
            """
            INSERT INTO employment_records (
                record_id, company, job_title, currently_working, start_date, end_date,
                location, verified, source, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(record_id) DO UPDATE SET
                company = excluded.company,
                job_title = excluded.job_title,
                currently_working = excluded.currently_working,
                start_date = excluded.start_date,
                end_date = excluded.end_date,
                location = excluded.location,
                verified = excluded.verified,
                source = excluded.source,
                updated_at = excluded.updated_at
            """,
            (record_id, company, job_title, 1 if currently_working else 0, start_date, end_date, location, 1 if verified else 0, source, now),
        )
        conn.commit()
    return {"record_id": record_id, "company": company, "job_title": job_title, "currently_working": currently_working, "start_date": start_date, "end_date": end_date, "location": location}


def list_employment_records() -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM employment_records ORDER BY start_date DESC, id ASC").fetchall()
        return [dict(r) for r in rows]


def upsert_education_record(
    record_id: str,
    *,
    course: str,
    branch: str = "",
    university: str,
    start_date: str = "",
    end_date: str = "",
    location: str = "",
    gpa: str = "",
    verified: bool = True,
    source: str = "profile_import",
) -> dict[str, Any]:
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute(
            """
            INSERT INTO education_records (
                record_id, course, branch, university, start_date, end_date,
                location, gpa, verified, source, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(record_id) DO UPDATE SET
                course = excluded.course,
                branch = excluded.branch,
                university = excluded.university,
                start_date = excluded.start_date,
                end_date = excluded.end_date,
                location = excluded.location,
                gpa = excluded.gpa,
                verified = excluded.verified,
                source = excluded.source,
                updated_at = excluded.updated_at
            """,
            (record_id, course, branch, university, start_date, end_date, location, gpa, 1 if verified else 0, source, now),
        )
        conn.commit()
    return {"record_id": record_id, "course": course, "branch": branch, "university": university, "start_date": start_date, "end_date": end_date, "location": location}


def list_education_records() -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM education_records ORDER BY end_date DESC, id ASC").fetchall()
        return [dict(r) for r in rows]


def _derive_currently_working(end_date: str) -> int:
    return 0 if (end_date or "").strip() else 1


def _normalize_company_name(name: str) -> str:
    txt = re.sub(r"[^\w\s]", " ", (name or "").lower())
    tokens = [
        t for t in txt.split()
        if t not in {"ltd", "limited", "pvt", "private", "inc", "llc", "corp", "corporation", "co", "llp"}
    ]
    return " ".join(tokens).strip()


def seed_relational_career_records() -> dict[str, int]:
    """Idempotently seed relational candidate profile, 5 employment records, EDU_001, certifications, languages, and aliases."""
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    seeded = {"employment": 0, "education": 0, "certifications": 0, "languages": 0, "aliases": 0}
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(
            """
            INSERT OR IGNORE INTO candidate_profile (
                candidate_id, first_name, middle_name, last_name, father_name, full_name, preferred_name,
                date_of_birth, primary_nationality, email, alt_email, phone_device_type, phone_country_code,
                phone_number, total_experience_years, last_working_day, notice_period_days, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "cand_001", "Shubham", "Dilipkumar", "Phanse", "Dilip Kumar", "Shubham Dilipkumar Phanse", "",
                "1994-01-08", "India", "shubham.phanse.engineer@gmail.com", "phanases@gmail.com",
                "Mobile", "+91", "8087577789", "5", "2025-12-10", "0", now,
            ),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO candidate_addresses (
                address_id, candidate_id, address_type, address_line_1, city, state, country, postal_code, is_primary, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("addr_001", "cand_001", "current", "Umiya Arcade, Titwala, Kalyan", "Thane", "Maharashtra", "India", "421605", 1, now),
        )

        emp_seed = [
            {
                "record_id": "EMP_001",
                "company": "WhiteOak Capital Asset Management Limited",
                "job_title": "Cloud Infrastructure & DevOps Engineer",
                "designation": "Cloud Infrastructure & DevOps Engineer",
                "start_date": "2024-03",
                "end_date": "2025-12-10",
                "location": "Mumbai, Maharashtra, India",
                "city": "Mumbai",
                "state": "Maharashtra",
                "country": "India",
                "work_mode": "On-site",
                "role_description": "Managed AWS/Azure cloud infrastructure, Kubernetes (EKS/AKS), Terraform IaC, and CI/CD pipelines.",
                "responsibilities": [
                    "Designed and automated multi-account AWS & Azure infrastructure using Terraform and CloudFormation.",
                    "Managed production EKS/AKS clusters, Helm charts, and Prometheus/Grafana observability.",
                    "Built and maintained GitHub Actions & GitLab CI/CD deployment pipelines.",
                ],
                "aliases": ["WhiteOak Capital Asset Management Limited", "WhiteOak Capital", "WhiteOak Capital Asset Management", "WhiteOak"],
            },
            {
                "record_id": "EMP_002",
                "company": "Teleperformance",
                "job_title": "Cloud & DevOps Engineer",
                "designation": "Cloud & DevOps Engineer",
                "start_date": "2023-07",
                "end_date": "2024-02",
                "location": "Thane, Maharashtra, India",
                "city": "Thane",
                "state": "Maharashtra",
                "country": "India",
                "work_mode": "Hybrid",
                "role_description": "Automated cloud provisioning, Docker/Kubernetes workloads, and CI/CD delivery on AWS & Azure.",
                "responsibilities": [
                    "Provisioned AWS EC2, VPC, RDS, IAM, and S3 environments via Terraform and Ansible.",
                    "Containerized microservices with Docker and deployed to Kubernetes with Argo CD.",
                    "Implemented centralized logging and monitoring with ELK Stack and CloudWatch.",
                ],
                "aliases": ["Teleperformance", "Teleperformance India", "Teleperformance Global Services", "TP"],
            },
            {
                "record_id": "EMP_003",
                "company": "63 moons technologies limited",
                "job_title": "DevOps & Cloud Engineer",
                "designation": "DevOps & Cloud Engineer",
                "start_date": "2022-07",
                "end_date": "2023-07",
                "location": "Navi Mumbai, Maharashtra, India",
                "city": "Navi Mumbai",
                "state": "Maharashtra",
                "country": "India",
                "work_mode": "On-site",
                "role_description": "Managed CI/CD pipelines, Linux servers, Docker deployments, and cloud operations.",
                "responsibilities": [
                    "Maintained Jenkins & GitLab CI/CD pipelines for high-availability trading platforms.",
                    "Automated Linux server configuration and patching using Ansible and Bash.",
                    "Monitored system reliability and incident response with Grafana and Datadog.",
                ],
                "aliases": ["63 moons technologies limited", "63 moons", "63 Moons Technologies"],
            },
            {
                "record_id": "EMP_004",
                "company": "Ixsight Technologies Pvt Ltd",
                "job_title": "Linux & Infrastructure Engineer",
                "designation": "Linux & Infrastructure Engineer",
                "start_date": "2021-10",
                "end_date": "2022-07",
                "location": "Thane, Maharashtra, India",
                "city": "Thane",
                "state": "Maharashtra",
                "country": "India",
                "work_mode": "On-site",
                "role_description": "Administered Linux production servers, networking, backups, and cloud migration tasks.",
                "responsibilities": [
                    "Administered RHEL/Ubuntu servers, shell scripting, and automated health checks.",
                    "Supported AWS infrastructure setup, IAM policies, and backup automation.",
                ],
                "aliases": ["Ixsight Technologies Pvt Ltd", "Ixsight Technologies", "Ixsight"],
            },
            {
                "record_id": "EMP_005",
                "company": "Surya Systems",
                "job_title": "Systems & Infrastructure Engineer",
                "designation": "Systems & Infrastructure Engineer",
                "start_date": "2020-02",
                "end_date": "2021-09",
                "location": "Thane, Maharashtra, India",
                "city": "Thane",
                "state": "Maharashtra",
                "country": "India",
                "work_mode": "On-site",
                "role_description": "Managed Linux/Windows infrastructure, networking, and deployment support.",
                "responsibilities": [
                    "Configured and maintained Linux servers, DNS, firewalls, and routine backups.",
                    "Automated repetitive administration tasks using Bash and Python scripts.",
                ],
                "aliases": ["Surya Systems"],
            },
        ]

        for emp in emp_seed:
            cur_work = _derive_currently_working(emp["end_date"])
            res = conn.execute(
                """
                INSERT OR IGNORE INTO employment_records (
                    record_id, company, job_title, currently_working, start_date, end_date, location,
                    verified, source, updated_at, designation, employment_type, city, state, country, work_mode, role_description
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, 'relational_seed', ?, ?, 'Full-time', ?, ?, ?, ?, ?)
                """,
                (
                    emp["record_id"], emp["company"], emp["job_title"], cur_work, emp["start_date"], emp["end_date"],
                    emp["location"], now, emp["designation"], emp["city"], emp["state"], emp["country"],
                    emp["work_mode"], emp["role_description"],
                ),
            )
            seeded["employment"] += res.rowcount
            conn.execute(
                """
                UPDATE employment_records
                SET designation = CASE WHEN COALESCE(designation, '') = '' THEN ? ELSE designation END,
                    city = CASE WHEN COALESCE(city, '') = '' THEN ? ELSE city END,
                    state = CASE WHEN COALESCE(state, '') = '' THEN ? ELSE state END,
                    country = CASE WHEN COALESCE(country, '') = '' THEN ? ELSE country END,
                    work_mode = CASE WHEN COALESCE(work_mode, '') = '' THEN ? ELSE work_mode END,
                    role_description = CASE WHEN COALESCE(role_description, '') = '' THEN ? ELSE role_description END
                WHERE record_id = ?
                """,
                (emp["designation"], emp["city"], emp["state"], emp["country"], emp["work_mode"], emp["role_description"], emp["record_id"]),
            )
            for idx, resp in enumerate(emp["responsibilities"]):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO employment_responsibilities (employment_id, sort_order, responsibility)
                    VALUES (?, ?, ?)
                    """,
                    (emp["record_id"], idx, resp),
                )
            for alias in emp["aliases"]:
                norm_alias = _normalize_company_name(alias)
                if norm_alias:
                    ares = conn.execute(
                        """
                        INSERT OR IGNORE INTO company_aliases (employment_id, canonical_company, alias_name, normalized_alias)
                        VALUES (?, ?, ?, ?)
                        """,
                        (emp["record_id"], emp["company"], alias, norm_alias),
                    )
                    seeded["aliases"] += ares.rowcount

        eres = conn.execute(
            """
            INSERT OR IGNORE INTO education_records (
                record_id, course, branch, university, start_date, end_date, location, gpa,
                verified, source, updated_at, college, degree_level, graduation_year
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 'relational_seed', ?, ?, ?, ?)
            """,
            (
                "EDU_001", "Bachelor of Engineering (B.E.)", "Mechanical Engineering", "University of Mumbai",
                "2013-08", "2017-05", "Mumbai, Maharashtra, India", "", now,
                "University of Mumbai", "Bachelor's", "2017",
            ),
        )
        seeded["education"] += eres.rowcount

        certs = [
            ("CERT_001", "AWS Certified Solutions Architect - Associate", "Amazon Web Services (AWS)", "", "", ""),
            ("CERT_002", "AWS Certified Cloud Practitioner", "Amazon Web Services (AWS)", "", "", ""),
        ]
        for cid, cname, issuer, idate, edate, cred in certs:
            cres = conn.execute(
                """
                INSERT OR IGNORE INTO certifications (
                    certification_id, candidate_id, name, issuer, issue_date, expiry_date, credential_id, verified, updated_at
                )
                VALUES (?, 'cand_001', ?, ?, ?, ?, ?, 1, ?)
                """,
                (cid, cname, issuer, idate, edate, cred, now),
            )
            seeded["certifications"] += cres.rowcount

        langs = [
            ("LANG_001", "English", "Advanced", 0, 1),
            ("LANG_002", "Hindi", "Advanced", 0, 0),
            ("LANG_003", "Marathi", "Native", 1, 0),
            ("LANG_004", "German", "Basic / A1", 0, 0),
        ]
        for lid, lname, prof, is_nat, is_pri in langs:
            lres = conn.execute(
                """
                INSERT OR IGNORE INTO languages (
                    language_id, candidate_id, language_name, proficiency, is_native, is_primary, updated_at
                )
                VALUES (?, 'cand_001', ?, ?, ?, ?, ?)
                """,
                (lid, lname, prof, is_nat, is_pri, now),
            )
            seeded["languages"] += lres.rowcount

        conn.commit()
    return seeded


def get_candidate_master_profile() -> dict[str, Any]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        prof = conn.execute("SELECT * FROM candidate_profile WHERE candidate_id = 'cand_001'").fetchone()
        addr = conn.execute(
            "SELECT * FROM candidate_addresses WHERE candidate_id = 'cand_001' ORDER BY is_primary DESC, address_id ASC LIMIT 1"
        ).fetchone()
        data = dict(prof) if prof else {}
        if addr:
            data["address"] = dict(addr)
        return data


def get_employment_record_bundle(employment_id: str) -> dict[str, Any] | None:
    """Retrieve a single employment record strictly correlated by employment_id with its responsibilities and aliases."""
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM employment_records WHERE record_id = ?", (employment_id,)).fetchone()
        if not row:
            return None
        bundle = dict(row)
        bundle["employment_id"] = bundle["record_id"]
        bundle["designation"] = bundle.get("designation") or bundle.get("job_title", "")
        bundle["currently_working"] = bool(_derive_currently_working(bundle.get("end_date", "")))
        resp_rows = conn.execute(
            "SELECT responsibility FROM employment_responsibilities WHERE employment_id = ? ORDER BY sort_order ASC, id ASC",
            (employment_id,),
        ).fetchall()
        bundle["responsibilities"] = [r["responsibility"] for r in resp_rows]
        alias_rows = conn.execute(
            "SELECT alias_name FROM company_aliases WHERE employment_id = ? ORDER BY id ASC",
            (employment_id,),
        ).fetchall()
        bundle["aliases"] = [r["alias_name"] for r in alias_rows]
        return bundle


def list_employment_bundles() -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        ids = [
            r["record_id"]
            for r in conn.execute("SELECT record_id FROM employment_records ORDER BY start_date DESC, id ASC").fetchall()
        ]
    return [b for eid in ids if (b := get_employment_record_bundle(eid)) is not None]


def get_education_record_bundle(education_id: str) -> dict[str, Any] | None:
    """Retrieve a single education record strictly correlated by education_id (separate from certifications)."""
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM education_records WHERE record_id = ?", (education_id,)).fetchone()
        if not row:
            return None
        bundle = dict(row)
        bundle["education_id"] = bundle["record_id"]
        bundle["college"] = bundle.get("college") or bundle.get("university", "")
        return bundle


def list_education_bundles() -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        ids = [
            r["record_id"]
            for r in conn.execute("SELECT record_id FROM education_records ORDER BY end_date DESC, id ASC").fetchall()
        ]
    return [b for eid in ids if (b := get_education_record_bundle(eid)) is not None]


def list_certifications() -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM certifications ORDER BY certification_id ASC").fetchall()
        return [dict(r) for r in rows]


def list_languages() -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM languages ORDER BY is_primary DESC, language_id ASC").fetchall()
        return [dict(r) for r in rows]


def match_company_in_employment_history(company_name: str) -> dict[str, Any]:
    """Check whether candidate previously worked at or is currently employed by {company_name} using employment_records + company_aliases."""
    target_norm = _normalize_company_name(company_name)
    if not target_norm:
        return {
            "matched": False,
            "previously_worked": False,
            "currently_employed": False,
            "employment_id": None,
            "matched_company": None,
            "record": None,
        }
    for bundle in list_employment_bundles():
        candidates = [bundle.get("company", "")] + list(bundle.get("aliases", []))
        for cand in candidates:
            cand_norm = _normalize_company_name(cand)
            if not cand_norm:
                continue
            if cand_norm == target_norm or (len(cand_norm) >= 4 and (cand_norm in target_norm or target_norm in cand_norm)):
                is_current = bool(bundle.get("currently_working"))
                return {
                    "matched": True,
                    "previously_worked": True,
                    "currently_employed": is_current,
                    "employment_id": bundle["employment_id"],
                    "matched_company": bundle["company"],
                    "record": bundle,
                }
    return {
        "matched": False,
        "previously_worked": False,
        "currently_employed": False,
        "employment_id": None,
        "matched_company": None,
        "record": None,
    }


def upsert_copilot_session(
    *,
    session_id: str,
    user_id: str,
    application_id: str,
    portal: str,
    page_url: str,
    job_title: str,
    company: str,
    workflow_state: str,
    fields_json: str = "[]",
    decisions_json: str = "[]",
    execution_results_json: str = "{}",
) -> dict[str, Any]:
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute(
            """
            INSERT INTO copilot_sessions (
                session_id, user_id, application_id, portal, page_url, job_title, company,
                workflow_state, fields_json, decisions_json, execution_results_json, updated_at, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                portal = excluded.portal,
                page_url = excluded.page_url,
                job_title = excluded.job_title,
                company = excluded.company,
                workflow_state = excluded.workflow_state,
                fields_json = excluded.fields_json,
                decisions_json = excluded.decisions_json,
                execution_results_json = excluded.execution_results_json,
                updated_at = excluded.updated_at
            WHERE copilot_sessions.user_id = excluded.user_id
            """,
            (
                session_id, user_id, application_id, portal, page_url, job_title, company,
                workflow_state, fields_json, decisions_json, execution_results_json, now, now,
            ),
        )
        conn.commit()
    return {"session_id": session_id, "user_id": user_id, "application_id": application_id, "workflow_state": workflow_state}


def get_copilot_session(session_id: str, *, user_id: str) -> dict[str, Any] | None:
    """Tenant-isolated Copilot session lookup: returns None unless owned by user_id."""
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM copilot_sessions WHERE session_id = ? AND user_id = ?",
            (session_id, user_id),
        ).fetchone()
        return dict(row) if row else None


def list_user_copilot_sessions(user_id: str, limit: int = 30) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT session_id, user_id, application_id, portal, page_url, job_title, company, workflow_state, updated_at FROM copilot_sessions WHERE user_id = ? ORDER BY updated_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]


def register_extension_session(*, session_id: str, user_id: str, browser_info: str = "") -> dict[str, Any]:
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute(
            """
            INSERT INTO extension_sessions (session_id, user_id, browser_info, active, last_seen, created_at)
            VALUES (?, ?, ?, 1, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                user_id = excluded.user_id,
                browser_info = excluded.browser_info,
                active = 1,
                last_seen = excluded.last_seen
            """,
            (session_id, user_id, browser_info, now, now),
        )
        conn.commit()
    return {"session_id": session_id, "user_id": user_id, "active": True, "last_seen": now}


def list_user_extension_sessions(user_id: str) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT session_id, user_id, browser_info, active, last_seen, created_at FROM extension_sessions WHERE user_id = ? ORDER BY last_seen DESC",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def list_user_candidate_facts(user_id: str) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM candidate_facts WHERE COALESCE(user_id, 'user_owner') = ? ORDER BY category, fact_key",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def upsert_user_candidate_fact(user_id: str, *, fact_key: str, fact_value: str, category: str = "personal") -> dict[str, Any]:
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    scoped_key = f"{user_id}:{fact_key}" if user_id != "user_owner" else fact_key
    fact_id = f"fact_{scoped_key}"
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute(
            """
            INSERT INTO candidate_facts (fact_id, fact_key, fact_value, data_type, unit, category, verified, source, updated_at, user_id)
            VALUES (?, ?, ?, 'text', '', ?, 1, 'manual', ?, ?)
            ON CONFLICT(fact_key) DO UPDATE SET
                fact_value = excluded.fact_value,
                category = excluded.category,
                updated_at = excluded.updated_at
            WHERE COALESCE(candidate_facts.user_id, 'user_owner') = excluded.user_id
            """,
            (fact_id, scoped_key, fact_value, category, now, user_id),
        )
        conn.commit()
    return {"user_id": user_id, "fact_key": fact_key, "fact_value": fact_value, "category": category}


def list_user_applied_jobs(user_id: str, limit: int = 100) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM applied_jobs WHERE COALESCE(user_id, 'user_owner') = ? ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]


# ------------------------------------------------------------------
# Universal Website-Independent Form Intelligence Repository Helpers
# ------------------------------------------------------------------

def upsert_fact_representation(
    *,
    user_id: str = "user_owner",
    fact_key: str,
    representation_key: str,
    control_type: str,
    formatted_value: str,
    format_spec: str = "",
    verified: bool = True,
    source: str = "formatter",
) -> dict[str, Any]:
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute(
            """
            INSERT INTO fact_representations (
                user_id, fact_key, representation_key, control_type, formatted_value,
                format_spec, verified, source, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, fact_key, representation_key) DO UPDATE SET
                control_type = excluded.control_type,
                formatted_value = excluded.formatted_value,
                format_spec = excluded.format_spec,
                verified = excluded.verified,
                source = excluded.source,
                updated_at = excluded.updated_at
            """,
            (
                user_id, fact_key, representation_key, control_type, formatted_value,
                format_spec, 1 if verified else 0, source, now,
            ),
        )
        conn.commit()
    return {
        "user_id": user_id,
        "fact_key": fact_key,
        "representation_key": representation_key,
        "control_type": control_type,
        "formatted_value": formatted_value,
        "format_spec": format_spec,
        "verified": verified,
        "source": source,
    }


def list_fact_representations(*, user_id: str = "user_owner", fact_key: str = "") -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        if fact_key:
            rows = conn.execute(
                "SELECT * FROM fact_representations WHERE user_id = ? AND fact_key = ? ORDER BY representation_key ASC",
                (user_id, fact_key),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM fact_representations WHERE user_id = ? ORDER BY fact_key ASC, representation_key ASC",
                (user_id,),
            ).fetchall()
        return [dict(r) for r in rows]


def record_verified_semantic_mapping(
    *,
    user_id: str = "user_owner",
    question_text: str,
    semantic_intent: str,
    fact_key: str,
    expected_answer_type: str,
    compatible_controls: list[str] | None = None,
    confidence: float = 0.9,
    verification_status: str = "VERIFIED",
    portal: str = "",
    selector_hint: str = "",
) -> dict[str, Any]:
    """Learn a website-independent semantic mapping ONLY when verification succeeded. Never stores DOM selectors."""
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    norm_q = _normalize(question_text)
    v_norm = (verification_status or "").strip().lower()
    if selector_hint:
        # Enforce architectural rule: DOM selectors must never be stored in reusable cross-site mappings
        selector_hint = ""
    if not norm_q:
        with closing(sqlite3.connect(DB_PATH)) as conn:
            conn.execute(
                "INSERT INTO learning_history (user_id, normalized_question, fact_key, portal, verification_status, learned, reason, created_at) VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
                (user_id, "", fact_key, portal, verification_status, "Empty question text", now),
            )
            conn.commit()
        return {"learned": False, "reason": "Empty question text"}
    if v_norm != "verified":
        reason = f"Refused to learn from unverified status '{verification_status}'"
        with closing(sqlite3.connect(DB_PATH)) as conn:
            conn.execute(
                "INSERT INTO learning_history (user_id, normalized_question, fact_key, portal, verification_status, learned, reason, created_at) VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
                (user_id, norm_q, fact_key, portal, verification_status, reason, now),
            )
            conn.commit()
        return {"learned": False, "reason": reason, "normalized_question": norm_q}
    if not fact_key and not semantic_intent:
        reason = "Missing both fact_key and semantic_intent"
        with closing(sqlite3.connect(DB_PATH)) as conn:
            conn.execute(
                "INSERT INTO learning_history (user_id, normalized_question, fact_key, portal, verification_status, learned, reason, created_at) VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
                (user_id, norm_q, fact_key, portal, verification_status, reason, now),
            )
            conn.commit()
        return {"learned": False, "reason": reason, "normalized_question": norm_q}

    compat_list = sorted({str(c).upper() for c in (compatible_controls or []) if str(c).strip()})
    with closing(sqlite3.connect(DB_PATH)) as conn:
        existing = conn.execute(
            "SELECT compatible_controls_json, usage_count FROM semantic_question_mappings WHERE user_id = ? AND normalized_question = ?",
            (user_id, norm_q),
        ).fetchone()
        if existing:
            try:
                old_compat = json.loads(existing[0] or "[]")
            except Exception:
                old_compat = []
            compat_list = sorted(set(old_compat) | set(compat_list))
            usage = int(existing[1] or 1) + 1
            conn.execute(
                """
                UPDATE semantic_question_mappings
                SET semantic_intent = ?, fact_key = ?, expected_answer_type = ?,
                    compatible_controls_json = ?, confidence = ?, verification_status = 'verified',
                    usage_count = ?, updated_at = ?
                WHERE user_id = ? AND normalized_question = ?
                """,
                (semantic_intent, fact_key, expected_answer_type, json.dumps(compat_list), float(confidence), usage, now, user_id, norm_q),
            )
        else:
            usage = 1
            conn.execute(
                """
                INSERT INTO semantic_question_mappings (
                    user_id, normalized_question, semantic_intent, fact_key, expected_answer_type,
                    compatible_controls_json, confidence, verification_status, usage_count,
                    portal_first_seen, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'verified', 1, ?, ?, ?)
                """,
                (user_id, norm_q, semantic_intent, fact_key, expected_answer_type, json.dumps(compat_list), float(confidence), portal, now, now),
            )
        conn.execute(
            "INSERT INTO learning_history (user_id, normalized_question, fact_key, portal, verification_status, learned, reason, created_at) VALUES (?, ?, ?, ?, 'verified', 1, ?, ?)",
            (user_id, norm_q, fact_key, portal, f"Stored verified semantic mapping ({semantic_intent} -> {fact_key})", now),
        )
        conn.commit()
    return {
        "learned": True,
        "normalized_question": norm_q,
        "semantic_intent": semantic_intent,
        "fact_key": fact_key,
        "expected_answer_type": expected_answer_type,
        "compatible_controls": compat_list,
        "usage_count": usage,
    }


def lookup_semantic_mapping(question_text: str, *, user_id: str = "user_owner") -> dict[str, Any] | None:
    norm_q = _normalize(question_text)
    if not norm_q:
        return None
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM semantic_question_mappings WHERE user_id = ? AND normalized_question = ? AND verification_status = 'verified'",
            (user_id, norm_q),
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["compatible_controls"] = json.loads(d.get("compatible_controls_json") or "[]")
        return d


def list_semantic_mappings(*, user_id: str = "user_owner", limit: int = 100) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM semantic_question_mappings WHERE user_id = ? ORDER BY usage_count DESC, updated_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["compatible_controls"] = json.loads(d.get("compatible_controls_json") or "[]")
            out.append(d)
        return out


def record_control_metadata_snapshot(
    *,
    user_id: str = "user_owner",
    snapshot_id: str,
    page_url: str,
    field_id: str,
    control_type: str,
    input_type: str = "",
    accessible_label: str = "",
    question_text: str = "",
    section_context: str = "",
    required: bool = False,
    options: list[str] | None = None,
    constraints: dict[str, Any] | None = None,
    selector_hint: str = "",
) -> dict[str, Any]:
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute(
            """
            INSERT INTO control_metadata_snapshots (
                user_id, snapshot_id, page_url, field_id, control_type, input_type,
                accessible_label, question_text, section_context, required,
                options_json, constraints_json, selector_hint, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id, snapshot_id, page_url, field_id, control_type, input_type,
                accessible_label, question_text, section_context, 1 if required else 0,
                json.dumps(options or []), json.dumps(constraints or {}), selector_hint, now,
            ),
        )
        conn.commit()
    return {"snapshot_id": snapshot_id, "page_url": page_url, "field_id": field_id, "control_type": control_type}


def list_control_metadata_snapshots(*, user_id: str = "user_owner", snapshot_id: str = "", page_url: str = "", limit: int = 100) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if snapshot_id:
            clauses.append("snapshot_id = ?")
            params.append(snapshot_id)
        if page_url:
            clauses.append("page_url = ?")
            params.append(page_url)
        params.append(limit)
        sql = f"SELECT * FROM control_metadata_snapshots WHERE {' AND '.join(clauses)} ORDER BY id DESC LIMIT ?"
        rows = conn.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]


def list_learning_history(*, user_id: str = "user_owner", limit: int = 100) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM learning_history WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]


def upsert_document_reference(
    *,
    doc_id: str,
    user_id: str = "user_owner",
    doc_type: str = "resume",
    role_track: str = "DevOps",
    filename: str,
    file_path: str,
    mime_type: str = "application/pdf",
    verified: bool = True,
) -> dict[str, Any]:
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute(
            """
            INSERT INTO document_references (doc_id, user_id, doc_type, role_track, filename, file_path, mime_type, verified, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(doc_id) DO UPDATE SET
                doc_type = excluded.doc_type,
                role_track = excluded.role_track,
                filename = excluded.filename,
                file_path = excluded.file_path,
                mime_type = excluded.mime_type,
                verified = excluded.verified,
                updated_at = excluded.updated_at
            WHERE document_references.user_id = excluded.user_id
            """,
            (doc_id, user_id, doc_type, role_track, filename, file_path, mime_type, 1 if verified else 0, now),
        )
        conn.commit()
    return {"doc_id": doc_id, "user_id": user_id, "doc_type": doc_type, "role_track": role_track, "filename": filename, "file_path": file_path}


def list_document_references(*, user_id: str = "user_owner") -> list[dict[str, Any]]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM document_references WHERE user_id = ? ORDER BY doc_type ASC, role_track ASC",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]
