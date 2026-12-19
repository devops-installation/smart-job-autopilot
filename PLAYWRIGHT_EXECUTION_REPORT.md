# Playwright Execution Report

Playwright (`backend/adapters/base_adapter.py` + `backend/workday_portal.py`) is the single authoritative browser writer over CDP (`localhost:9222`):
1. `resolve_verified_locator()` re-queries by `[data-sja-uid]` or `[data-autopilot-qid]` (never array index).
2. `fill_single_field()` executes control-specific interactions (`fill` / prototype setter + events / cleared `execCommand` / `press_sequentially` for text/textarea, `select_option` for native `<select>`, `select_radio_option` for radios, label-safe `check` for authorized non-consent checkboxes, and `set_input_files` for resumes).
3. `verify_single_field()` waits for blur/settle, reads back the live DOM value, checks `aria-invalid`, and only marks `VERIFIED` when readback matches.
4. Privacy/legal consent checkboxes and the final `Submit application` button remain manual.
