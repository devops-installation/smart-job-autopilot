# Snapshot & Save to Knowledge Bank — Implementation Report

## 1. Overview
Implemented the **Snapshot & Save Answered Questions** feature with an interactive **Review Gate** across the Chrome Extension (`chrome-extension/`) and FastAPI/SQLite backend (`backend/`), enabling candidates to capture manually answered questions from any supported portal (`naukri`, `indeed`, `linkedin`, `workday`, `hirist`, `instahyre`, `greenhouse`, `lever`, `generic`), review eligibility/duplicate/protected classifications, and persist approved entries into SQLite `qa_bank` for future reuse.

## 2. Modified Files & Key Functions

### Chrome Extension
- [chrome-extension/content.js](file:///d:/shubham/AiDevopsAgent/extensioncrome/chrome-extension/content.js)
  - `buildPageSnapshot()` (`GET_PAGE_SNAPSHOT` handler): Emits `control_type` (`select`, `combobox`, `radio_group`, `checkbox_group`, `checkbox`, `short_text`, `long_text`, `number`, `date`, `contenteditable`), `committed` flag on comboboxes, `hidden`, `disabled`, `options`, and `current_value` (including React-Select `.select__single-value`).
- [chrome-extension/popup.html](file:///d:/shubham/AiDevopsAgent/extensioncrome/chrome-extension/popup.html)
  - Added `#snapshotSaveBtn` (`Snapshot & Save Answered Questions`), `#snapshotSaveStatus`, and `#snapshotReviewBox` inside `#snapshotBar`.
- [chrome-extension/popup.js](file:///d:/shubham/AiDevopsAgent/extensioncrome/chrome-extension/popup.js)
  - `#snapshotSaveBtn` click handler: Requests a fresh `GET_PAGE_SNAPSHOT` from the active tab, calls `POST /knowledge/snapshot/preview`, renders `#snapshotReviewBox` with status badges (`New`, `Alias`, `Duplicate`, `Protected`, `Review`, `Unanswered`) and selectable checkboxes (enabled and pre-checked only for `saved` / `alias_updated`; disabled for `duplicate_skipped`, `protected_skipped`, `review_required`, `unanswered_skipped`, `invalid`), plus `#snapshotSelectAll`, `#snapshotConfirmSaveBtn`, and `#snapshotCancelReviewBtn`.
  - `#snapshotConfirmSaveBtn` click handler: Sends user-selected eligible items to `POST /knowledge/snapshot/batch`, updates `#snapshotSaveStatus` with totals, and refreshes `loadQABank()`.
  - `loadQABank()`: Displays `portal`, `control_type`, `verification_status`, `Manual Snapshot` label, `usage_count`, and `keywords`.

### Backend & Knowledge Engine
- [backend/db.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/db.py)
  - Extended `QA_EXTRA_COLUMNS` (`portal`, `job_url`, `control_type`, `semantic_answer_type`, `available_options_json`, `capture_source`, `snapshot_id`) and added the `snapshot_history` table in `init_db()` with backwards-compatible migration via `save_qa()`, `_hydrate_qa_row()`, and `list_qa()`.
  - Added `generate_snapshot_keywords_and_aliases()`, `classify_semantic_answer_type()`, and `save_snapshot_batch(..., dry_run: bool = False)` for deterministic keyword/alias generation, safety filtering (skipping unanswered, hidden, disabled, password, OTP, file-upload, statutory/financial IDs like `PAN`, `Aadhaar`, `SSN`, `bank account`, `card`, `cvv`), consent/legal protection (`review_required`), duplicate/alias detection, conflict preservation, and idempotent `snapshot_id` tracking.
- [backend/routers/knowledge.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/routers/knowledge.py)
  - Added `SnapshotBatchRequest`, `POST /knowledge/snapshot/preview` (`dry_run=True`), and `POST /knowledge/snapshot/batch` (persists approved entries and broadcasts WebSocket `"snapshot_saved"`).
- [backend/engine/question_matcher.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/engine/question_matcher.py)
  - Updated Stage 2/3 matching so `user_approved` + `verified` `qa_bank` entries (such as Snapshot & Save non-checkbox answers) can be reused on future applications.

## 3. API Contract Examples

### Preview (`POST /knowledge/snapshot/preview`)
```json
{
  "snapshot_id": "preview_snap_1",
  "portal": "linkedin",
  "company": "PreviewCorp",
  "job_title": "Platform Engineer",
  "items": [
    {
      "field_id": "p1",
      "original_question": "Are you comfortable working in rotational shifts?",
      "answer": "Yes",
      "control_type": "radio_group",
      "available_options": ["Yes", "No"]
    }
  ]
}
```
Response includes `"dry_run": true`, per-item classification in `"results"`, and `"totals"` without writing to `qa_bank`.

### Batch Save (`POST /knowledge/snapshot/batch`)
Accepts the same `SnapshotBatchRequest` schema containing the user-selected eligible items, persists them to `qa_bank` and `snapshot_history`, broadcasts `"snapshot_saved"`, and returns `"totals"` (`detected`, `answered`, `saved`, `alias_updated`, `duplicate_skipped`, `review_required`, `protected_skipped`, `unanswered_skipped`).

## 4. Deliverables Generated
- [SNAPSHOT_KNOWLEDGE_CHANGES.diff](file:///d:/shubham/AiDevopsAgent/extensioncrome/SNAPSHOT_KNOWLEDGE_CHANGES.diff) (`107,607` bytes)
- [smart-job-autopilot-snapshot.zip](file:///d:/shubham/AiDevopsAgent/extensioncrome/smart-job-autopilot-snapshot.zip) (`378,118` bytes, `99` files)
- Extension UI screenshot: [snapshot_extension_ui.png](file:///C:/Users/opcode/.gemini/antigravity/brain/026276b2-9b2f-421f-b82b-91593b13af1f/snapshot_extension_ui.png)
