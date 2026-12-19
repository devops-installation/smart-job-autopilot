# Smart Job Autopilot — Phase 4 & Global Experience Default Implementation Report

## Overview
Implemented **Phase 4** and the **Global Experience Default (`DEFAULT_EXPERIENCE_YEARS = 5`)** architectural update in `d:/shubham/AiDevopsAgent/extensioncrome` while preserving the existing FastAPI backend, Chrome Manifest V3 side panel, Playwright CDP integration, `SharedAnswerEngine`, SQLite knowledge base, platform adapters, and semi-automatic submission gating.

## Key Implemented Changes

### 1. Global Experience Default & Dynamic Resolution (`backend/engine/experience_engine.py`)
- Added `DEFAULT_EXPERIENCE_YEARS = 5` and `ExperienceResolutionEngine` (`backend/engine/experience_engine.py`).
- Any experience-duration question (overall professional experience OR technology/platform/tool-specific, whether known or unfamiliar such as AWS, VMware, Microsoft 365, HashiCorp Vault, or ZorgonDB) dynamically resolves to an explicit verified `candidate_skill_evidence` override if configured, or to `DEFAULT_EXPERIENCE_YEARS` (`5`) when a candidate profile is configured.
- Non-duration questions (`"Have you used this tool?"`, `"Have you deployed it in production?"`, `"Are you an expert?"`, `"Have you led a team?"`, `"Do you have a certification?"`) are excluded from receiving the 5-year numeric default (`NON_DURATION_RE` + `asks_production` / `asks_lab`).
- Wired into `hybrid_match()` in `backend/engine/question_matcher.py` (including boolean `Yes/No` handling when `field_type` is `checkbox`/`radio` with `["Yes", "No"]` options, and `incompatible_format` routing to `REVIEW` when dropdown options do not support `5`).

### 2. Candidate Experience Configuration & Audit Log (`backend/db.py`, `backend/routers/knowledge.py`)
- Extended `candidate_skill_evidence` with `experience_months`, `candidate_approved`, `evidence_ids_json`, `aliases_json`, and `approved_at`, plus `experience_approval_log` table for auditing approvals and edits.
- Added `approve_skill_evidence()`, `list_experience_approval_log()`, and alias-aware `get_skill_evidence()`.
- Updated `seed_canonical_knowledge()` in `backend/db.py` to use `expected_ctc = "18"` INR LPA (`18 LPA`).
- Added `GET /knowledge/experiences` and `POST /knowledge/experiences` in `backend/routers/knowledge.py`.

### 3. Question Intelligence & Optional ChatGPT Interpretation (`backend/engine/question_analyzer.py`, `backend/engine/ai_engine.py`)
- Updated `extract_skill_from_question()`, `analyze_question()`, `classify_semantic_intent()`, and added `classify_question_structured()` in `backend/engine/question_analyzer.py`.
- Added `build_interpretation_prompt()`, `validate_interpretation_response()`, and `interpret_question_with_chatgpt()` in `backend/engine/ai_engine.py` supporting `semantic_category`, `technology_detected`, `requested_information`, `answer_type`, `proposed_default_value`, `available_options`, and `interpretation_confidence`, while rejecting fabricated `candidate_evidence_ids`.

### 4. Dynamic Formatting & Actual DOM Control Classification (`backend/engine/answer_formatter.py`, `backend/adapters/generic_adapter.py`, `backend/adapters/base_adapter.py`)
- Updated `_format_experience_fact()` in `backend/engine/answer_formatter.py`:
  - `number` input: `"5"`
  - `text` / `textarea` input: `"5 years"` (or `"5 years of experience"` when placeholder requests it)
  - `select` / `searchable_select` / `combobox` / `radio`: exact match or numeric range match (`Less than 2 years`, `2–4 years`, `5–7 years`, `8+ years`), returning invalid/`incompatible_format` if no option supports `5`.
- Updated `GenericAdapter.extract_form_fields()` in `backend/adapters/generic_adapter.py` to detect `combobox` (`role="combobox"` / `aria-haspopup="listbox"`), `tel`, `email`, `select` (treating `--Select--` placeholders as empty), `radio`, `checkbox`, `number`, `date`, `textarea`, and `text`.

### 5. Field Idempotency & Extension Diagnostics (`backend/workday_portal.py`, `chrome-extension/popup.html`, `chrome-extension/popup.js`)
- `run_portal_autofill()` skips `completed_field_ids`, reconciles extension DOM snapshots (`_reconcile_extension_snapshot`), and emits per-field `diagnostics` counters + `failed_details`.
- Added `#monDiagnostics` in `chrome-extension/popup.html` and live diagnostics rendering in `chrome-extension/popup.js`.
