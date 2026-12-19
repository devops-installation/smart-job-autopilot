# API Contract — Structured Actions & Execution Results

`POST /portal/auto-fill` (`backend/main.py` -> `backend/workday_portal.py:run_portal_autofill()`):

- **Returns:**
  - `run_id`: Unique application run correlation ID (`run_<hex>`).
  - `actions`: List of `FieldAction` dicts (`run_id`, `page_url`, `field_id`, `detected_label`, `semantic_type`, `control_type`, `locator_info`, `value`, `answer_source`, `evidence`, `confidence`, `status` [`READY` | `REVIEW_REQUIRED` | `PREFILLED` | `SKIPPED`], `verification_required`, `review_reason`).
  - `action_results`: List of `ActionExecutionResult` dicts (`field_id`, `attempted`, `filled`, `verified`, `actual_value`, `status` [`VERIFIED` | `FAILED` | `REVIEW_REQUIRED`], `reason`).
  - `diagnostics`: Counts (`total_detected`, `classified`, `answered_from_profile`, `answered_from_sqlite`, `sent_to_chatgpt`, `requiring_manual_review`, `filled_ok`, `verified_ok`, `failed`, `skipped`) + `field_registry`.
