# Regression Test Report — Smart Job Autopilot

## 1. Targeted Orvera AI E2E Regression Suite
Command:
```powershell
cd d:\shubham\AiDevopsAgent\extensioncrome\backend
.\.venv\Scripts\python.exe -m unittest tests.test_orvera_e2e_regression -v
```
Result: `Ran 3 tests in 33.201s — OK` (`0` failures, `0` skipped, `0` blocked):
- `test_01_resume_selection_tracks` — **ok** (AWS, Azure, GCP, DevOps tracks select real existing PDFs with `status == "SELECTED"`).
- `test_02_work_authorization_location_guard` — **ok** (Non-India job location returns `unresolved=True` / `REVIEW_REQUIRED` instead of assuming India authorization).
- `test_03_orvera_controlled_fixture_playwright_e2e_and_readback` — **ok** (Full Playwright DOM fill & read-back verification on the Orvera AI controlled fixture: `Full name`, `Email`, `Phone`, `Current location` = `Titwala, Kalyan, Thane` with no URL contamination, `Position` preserved, `LinkedIn`, `Portfolio`, `Work authorization` = `Yes`, `Visa sponsorship` = `No`, `Summary`, `Shubham_Phanse_DevOps_Resume.pdf` attached, and Privacy Consent left unchecked).
- Browser Evidence Screenshot: [orvera_e2e_verified.png](file:///C:/Users/opcode/.gemini/antigravity/brain/026276b2-9b2f-421f-b82b-91593b13af1f/orvera_e2e_verified.png)

## 2. Full Backend Regression Suite
Command:
```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
Result: `Ran 107 tests in 357.584s — OK` (`105` passed, `0` failed, `2` skipped, `0` blocked).
Skipped (opt-in live Chrome CDP / ChatGPT session tests):
- `test_09_optional_live_signed_in_chatgpt_session`
- `test_live_chatgpt_sequential_requests_do_not_repeat`
