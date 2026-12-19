# Snapshot & Save to Knowledge Bank — Test Report

## 1. Syntax & Compilation Check
Command:
```powershell
cd d:\shubham\AiDevopsAgent\extensioncrome\backend
.\.venv\Scripts\python.exe -m py_compile db.py routers\knowledge.py engine\question_matcher.py
```
Result: Exit code `0`.

## 2. Targeted Snapshot & Knowledge Bank Tests
Command:
```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_snapshot_knowledge -v
```
Result: `Ran 5 tests in 4.742s — OK` (`0` failures, `0` skipped):
1. `test_01_all_control_types_and_eligibility_safety_rules` — **ok**
2. `test_02_duplicates_aliases_conflicts_idempotency_and_bad_record_isolation` — **ok**
3. `test_03_legacy_db_migration_preserves_existing_records` — **ok**
4. `test_04_playwright_e2e_capture_save_and_future_reuse_with_readback` — **ok** (Playwright E2E capture from Portal 1 via `/knowledge/snapshot/batch` followed by `SharedAnswerEngine.decide_batch()` + `GenericAdapter.fill_single_field()` / `verify_single_field()` DOM readback on Portal 2)
5. `test_05_preview_dry_run_and_selective_batch` — **ok** (Verifies `POST /knowledge/snapshot/preview` performs dry-run classification with zero `qa_bank` writes, followed by selective commit via `POST /knowledge/snapshot/batch`)

## 3. Full Backend Regression Suite
Command:
```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
Result: `Ran 99 tests in 314.858s — OK (skipped=2)` (`0` failures, `0` errors).
Skipped tests (opt-in live Chrome CDP / ChatGPT session tests):
- `test_09_optional_live_signed_in_chatgpt_session` (`Opt-in live signed-in ChatGPT CDP test`)
- `test_live_chatgpt_sequential_requests_do_not_repeat` (`Set RUN_LIVE_CHATGPT_TEST=1 with Chrome --remote-debugging-port=9222 and chatgpt.com open to run live bridge test.`)

## 4. Live Server Verification
Restarted `uvicorn main:app --host 127.0.0.1 --port 8765` and verified `GET http://127.0.0.1:8765/status` returned HTTP `200`.
