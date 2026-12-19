# Smart Job Autopilot — Phase 4 & Global Experience Default Test Report

## Summary
- **Backend Python Syntax Check (`py_compile`):** Passed (`PY_COMPILE_EXIT=0`).
- **Frontend Production Build (`npm run build` in `frontend/`):** Passed (`tsc -b && vite build`, `✓ 1585 modules transformed`, `✓ built in 12.89s`).
- **Full Backend Unit & Playwright DOM Suite (`.\.venv\Scripts\python.exe -m unittest discover -s tests -v`):**
  - **Total tests discovered & run:** `86`
  - **Passed:** `84`
  - **Failed:** `0`
  - **Errors:** `0`
  - **Skipped:** `2` (opt-in live signed-in Chrome CDP / ChatGPT tab tests requiring `RUN_LIVE_CHATGPT_TEST=1`):
    1. `test_chatgpt_structured_bridge.TestChatGPTStructuredBridge.test_09_optional_live_signed_in_chatgpt_session`
    2. `test_live_chatgpt_bridge.TestLiveChatGPTBridge.test_live_chatgpt_sequential_requests_do_not_repeat`

## Key Test Suites Verified
- `tests/test_global_experience_default.py` (4/4 passed):
  - Known & unfamiliar technology duration questions (`AWS`, `VMware`, `Microsoft 365`, `HashiCorp Vault`, `ZorgonDB`) resolve dynamically to `DEFAULT_EXPERIENCE_YEARS = 5` (`"5"` for `number`, `"5 years"` for `text`/`textarea`).
  - Non-duration questions (`Have you used ...?`, `Have you deployed ... in production?`, `Are you an expert ...?`, `Have you led a team?`, `Do you have a certification ...?`) never blindly receive `5`.
  - Range dropdowns (`5–7 years`), radio groups (`4-6 years`), and unsupported dropdown options (`["0-1 years", "1-2 years"]` -> `incompatible_format` for REVIEW) behave deterministically.
  - Works with `use_ai=False` (no ChatGPT) and validates structured JSON interpretation with mocked ChatGPT.
- `tests/test_phase4_intelligence.py` (5/5 passed):
  - Overall vs technology experience, candidate-approved Terraform override + alias lookup + approval audit log, lab vs production separation, numeric/text/range formatting, Playwright native `<select>`, highlighted-but-uncommitted `[role="combobox"]` rejection, single radio selection, and ChatGPT anti-fabrication validation.
- `tests/test_phase3_intelligence.py` (4/4 passed):
  - 18 LPA salary expectations across text/LPA/annual INR/monthly INR, Playwright Greenhouse DOM extraction (`tel`, country-code split, `select`, `combobox`, `radio`, strict consent checkbox), snapshot reconciliation, and portal detection.
- Existing regression suites: `test_adapters`, `test_chat_turn_engine`, `test_chatgpt_structured_bridge`, `test_hirist_dom`, `test_milestone1_knowledge`, `test_reliable_filling_and_verification`, `test_shared_engine`, and `test_unified_architecture` all passed.
