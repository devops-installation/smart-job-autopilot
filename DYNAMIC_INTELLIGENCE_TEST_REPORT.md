# Dynamic Form Intelligence — Test Report

## 1. Targeted Dynamic Form Intelligence & Playwright E2E Tests
Command: `.\.venv\Scripts\python.exe -m unittest tests.test_dynamic_form_intelligence -v`
Result: `Ran 2 tests in 7.183s — OK` (`0` failures, `0` skipped):
- `test_01_unseen_wordings_and_false_positive_guards` — **ok** (verifies `"How many years have you worked professionally?"`, `"Please mention your overall work experience."`, `"What is your current joining availability?"`, `"Are you available to join immediately?"`, `"Mention your core technical competencies."` within `max_chars=60`, `"List technologies you have hands-on experience with."`, and rejects bare `"Experience"` and `"How much experience do you have relevant to this position?"` -> `unresolved` / `REVIEW_REQUIRED`).
- `test_02_playwright_direct_execution_and_dom_readback_across_controls` — **ok** (verifies direct Playwright filling & DOM read-back across `text`, `number`, `select`, `radio`, `textarea`, while keeping the legal/privacy consent `checkbox` unchecked for manual review).

## 2. Full Backend Regression Suite
Command: `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`
Result: `Ran 104 tests in 320.016s — OK (skipped=2)` (`0` failures, `0` errors).
Skipped (opt-in live Chrome CDP / ChatGPT session tests):
- `test_09_optional_live_signed_in_chatgpt_session`
- `test_live_chatgpt_sequential_requests_do_not_repeat`
