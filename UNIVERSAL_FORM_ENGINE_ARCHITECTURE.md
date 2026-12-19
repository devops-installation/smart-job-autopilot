# Smart Job Autopilot — Universal Website-Independent Form Engine

## Architecture Overview

Smart Job Autopilot processes any job application form through **7 independent layers** built strictly over the existing FastAPI backend, SQLite database, and Playwright/extension execution modules—with **zero paid AI inference APIs**:

```text
Layer D: UniversalDOMIntelligence (control taxonomy + snapshot-scoped metadata)
    │
    ▼
Layer B: SemanticQuestionEngine (cross-site mapping reuse + hybrid_match + ambiguity check)
    │
    ▼
Layer A: CandidateFactRepository (single canonical fact per concept, user-scoped)
    │
    ▼
Layer C: AnswerRepresentationEngine (compatibility gate + format conversion, fact never mutated)
    │
    ▼
Layer E: Injection Engine (BasePlatformAdapter control-specific + idempotent fill)
    │
    ▼
Layer F: Verification Engine (typed DOM read-back + normalized comparison)
    │
    ▼
Layer G: ReviewAndLearningEngine (learns semantic mappings ONLY after VERIFIED read-back)
```

## Key Design Guarantees

1. **Single Canonical Fact, Multiple Representations:** Canonical facts live in `candidate_facts`; website/control-specific formatted outputs live in `fact_representations` keyed by `(user_id, fact_key, representation_key)`.
2. **Cross-Site Semantic Reuse Without Selector Reuse:** Verified question phrasings are stored in `semantic_question_mappings` (without DOM selectors). Runtime selectors live strictly in `control_metadata_snapshots` scoped to `(snapshot_id, page_url, field_id)`.
3. **20-Type Control Taxonomy & Protected Controls:** Classifies `TEXT_INPUT`, `EMAIL_INPUT`, `PHONE_INPUT`, `NUMBER_INPUT`, `DATE_INPUT`, `TEXTAREA`, `SELECT`, `CUSTOM_DROPDOWN`, `RADIO_GROUP`, `CHECKBOX`, `MULTI_SELECT`, `AUTOCOMPLETE`, `FILE_UPLOAD`, `CUSTOM_UPLOAD_WIDGET`, `HIDDEN_INPUT`, `DISABLED_INPUT`, `CAPTCHA`, `PASSWORD`, `OTP`, `DYNAMIC_WIDGET`. Protected controls (`HIDDEN_INPUT`, `DISABLED_INPUT`, `CAPTCHA`, `PASSWORD`, `OTP`) always return `PROTECTED_SKIP`.
4. **Strict Answer-Control Compatibility:** Rejects text paths into text fields for `FILE_UPLOAD`, booleans into `NUMBER_INPUT`, arbitrary numbers into `CHECKBOX`, invalid dates/emails, and unmatched options in `RADIO_GROUP`/`SELECT`/`CUSTOM_DROPDOWN`.
5. **Safe Learning:** `ReviewAndLearningEngine.record_verification_outcome()` refuses to learn from `FAILED`, `NEEDS_REVIEW`, or unverified injections and logs every accepted/rejected decision in `learning_history`.
6. **Zero Paid AI API Requirement:** Deterministic rules, canonical facts, formatting, and validation handle all ordinary fields locally; the browser ChatGPT bridge remains optional for unknown natural-language questions only.

## New SQLite Tables (`backend/db.py`)
- `fact_representations`
- `semantic_question_mappings`
- `control_metadata_snapshots`
- `learning_history`
- `document_references`

## New API Endpoints (`backend/routers/copilot.py`)
- `POST /api/v1/universal/analyze-field`
- `POST /api/v1/universal/learn`
- `GET /api/v1/universal/representations`
- `GET /api/v1/universal/mappings`
- `GET /api/v1/universal/learning-history`
