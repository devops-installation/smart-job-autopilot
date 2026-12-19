# Smart Job Autopilot — Control Room Observability & Root-Cause Report

## 1. Root-Cause Investigation

### A. Active-Tab & Browser-Context Mismatch (`chatgpt.com | GENERIC` vs Greenhouse)
- **Root Cause:**
  1. `chrome-extension/popup.js` `getActiveHttpTab()` queried `chrome.tabs.query({ active: true, currentWindow: true })` and returned `tabs?.[0]` regardless of whether the active tab was an AI bridge tab (`chatgpt.com`, `gemini.google.com`) or the Control Room (`127.0.0.1:8765`). Meanwhile, `backend/workday_portal.py` and `backend/main.py` (`find_page_by_url`) explicitly skip `chatgpt.com` and `gemini.google.com` and target the Greenhouse tab.
  2. In `#snapshotSaveBtn`, any `chrome.runtime.lastError` or empty response from `chrome.tabs.sendMessage` collapsed into `"Reload the portal tab so the content script is active."` without checking tab role, attempting safe reinjection, or recording telemetry.
- **Fix:**
  - Added `isAiBridgeUrl()`, `isInternalOrDashboardUrl()`, `listEligibleApplicationTabs()`, `emitDiagnosticEvent()`, and `requestSnapshotWithHandshake()` in [popup.js](file:///d:/shubham/AiDevopsAgent/extensioncrome/chrome-extension/popup.js) + correlation echo in [content.js](file:///d:/shubham/AiDevopsAgent/extensioncrome/chrome-extension/content.js).
  - Passive UI (`refreshPageSnapshot`) now labels `AI BRIDGE` / `CONTROL ROOM` tabs instead of treating them as application portals.
  - On Snapshot click, if the active tab is ChatGPT/Gemini/Control Room, the extension emits `SNAPSHOT_TARGET_MISMATCH` to `POST /diagnostics/events`; if a single eligible application tab is open it reroutes safely, otherwise it aborts with explicit guidance. If the content script is missing on a valid tab, it attempts one `chrome.scripting.executeScript` reinjection and records recovery success/failure.

### B. Location vs Salary Field-Mapping Mismatch (`Prefilled value 'Thane' differs from profile '1800000'`)
- **Root Cause:**
  1. In [answer_engine.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/engine/answer_engine.py), when a prefilled DOM value differed from `raw_answer`, the `AnswerDecision(..., source="review")` return omitted `verification_status`, causing `AnswerDecision.verification_status` to default to `"verified"` in `PORTAL_STATE["diagnostics"]["field_registry"]`.
  2. There was no semantic domain mismatch check to detect a non-numeric location string (`Thane`) inside a `ctc_expected` field or a numeric salary (`1800000`) inside a `boolean_yes_no` / `interview_availability` field.
- **Fix:**
  - Explicitly set `verification_status="REVIEW_REQUIRED"` and `valid=False` on `source="review"` decisions in [answer_engine.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/engine/answer_engine.py).
  - Added deterministic domain-mismatch detection emitting `FIELD_VALUE_MISMATCH` events with `expected_value_safe`, `actual_value_safe`, and `recovery_action` in [workday_portal.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/workday_portal.py).

### C. Execution Metrics Consistency
- Separated `fields_detected` (`questions_detected`), `answers_resolved`, `fields_filled`, `fields_verified`, `fields_requiring_review`, `application_submitted`, and `application_completed` in `PORTAL_STATE` and `GET /diagnostics/overview`.

## 2. Observability Architecture
```
Chrome Extension (popup.js / content.js) ──(POST /diagnostics/events)──┐
Playwright / Adapters / AnswerEngine (workday_portal.py) ────────────────┼──► FastAPI + SQLite (diagnostic_events, snapshot_diagnostics)
Knowledge Bank Snapshot (routers/knowledge.py) ──────────────────────────┘          │
                                                                                    ▼ (REST + WebSocket /ws/dashboard: diagnostic_event)
                                                                            React Control Room (DiagnosticsPage.tsx)
```

## 3. Modified Files & Functions
- [backend/db.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/db.py): `diagnostic_events`, `snapshot_diagnostics`, `redact_sensitive_text()`, `sanitize_url_for_diag()`, `record_diagnostic_event()`, `list_diagnostic_events()`, `list_diagnostic_runs()`, `get_diagnostic_run_timeline()`, `record_snapshot_diagnostic()`, `list_snapshot_diagnostics()`, `get_diagnostic_overview()`, `clear_diagnostic_events()`.
- [backend/routers/diagnostics.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/routers/diagnostics.py): `GET /diagnostics/overview`, `GET /diagnostics/runs`, `GET /diagnostics/runs/{run_id}`, `GET /diagnostics/events`, `POST /diagnostics/events`, `GET /diagnostics/snapshots`, `GET /diagnostics/export`, `DELETE /diagnostics/events`.
- [backend/main.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/main.py): Mounted `diagnostics.router`.
- [backend/workday_portal.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/workday_portal.py): Correlated `application_run_id`, `TAB_DETECTED`, `FIELD_VALUE_MISMATCH`, `FIELD_FAILED`.
- [backend/engine/answer_engine.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/engine/answer_engine.py): Domain-mismatch detection & `REVIEW_REQUIRED` status fix.
- [backend/routers/knowledge.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/routers/knowledge.py): Snapshot handshake diagnostic persistence & WebSocket broadcast.
- [chrome-extension/content.js](file:///d:/shubham/AiDevopsAgent/extensioncrome/chrome-extension/content.js) & [chrome-extension/popup.js](file:///d:/shubham/AiDevopsAgent/extensioncrome/chrome-extension/popup.js): Tab-role validation, safe reinjection, correlation check, diagnostic event emission (no diagnostics UI in extension).
- [frontend/src/pages/DiagnosticsPage.tsx](file:///d:/shubham/AiDevopsAgent/extensioncrome/frontend/src/pages/DiagnosticsPage.tsx), [App.tsx](file:///d:/shubham/AiDevopsAgent/extensioncrome/frontend/src/App.tsx), [api.ts](file:///d:/shubham/AiDevopsAgent/extensioncrome/frontend/src/services/api.ts), [types.ts](file:///d:/shubham/AiDevopsAgent/extensioncrome/frontend/src/types.ts): Control Room Diagnostics page, Run Explorer, Timeline, Error Detail Drawer, Component Health, Snapshot Table, Export/Copy/Clear actions.
