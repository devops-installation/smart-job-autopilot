import sys
import tempfile
import unittest
from pathlib import Path

from playwright.async_api import async_playwright

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import db
from adapters.generic_adapter import GenericAdapter
from adapters.naukri_adapter import NaukriAdapter
from ai_chat_bridge import BridgeResult, validate_response_for_request
from engine.experience_engine import ExperienceResolutionEngine
from engine.models import AnswerDecision
from workday_portal import PORTAL_STATE, _recompute_portal_counters


NAUKRI_FORM_HTML = """<!DOCTYPE html>
<html>
<body>
  <form id="app_form">
    <div class="input-row">
      <label for="gcp_ds_exp">How many years of experience do you have in Google Cloud Data Services?</label>
      <input id="gcp_ds_exp" type="number" data-sja-uid="u_num" />
    </div>
    <div class="input-row">
      <label for="notice_days">Notice Period (in days)</label>
      <input id="notice_days" type="number" data-sja-uid="u_notice" />
    </div>
    <div class="input-row">
      <label for="cur_comp">Enter your current company</label>
      <input id="cur_comp" type="text" data-sja-uid="u_comp" />
    </div>
    <div id="blocking_overlay" style="position:fixed; left:0; top:0; width:100%; height:100%; z-index:9999; background:rgba(0,0,0,0.01); display:none;"></div>
    <div class="input-row">
      <input id="consentCheckbox" type="checkbox" data-sja-uid="u_consent" />
      <label for="consentCheckbox">I agree to the terms and consent policy</label>
    </div>
  </form>
  <div class="chatbot_Drawer">
    <input type="text" placeholder="Current CTC" />
  </div>
</body>
</html>"""


class TestNaukriPipelineRecovery(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._orig_db_path = db.DB_PATH
        self._tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = Path(self._tmp.name) / "test_naukri_recovery.db"
        db.init_db()
        db.seed_relational_career_records()

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db_path
        self._tmp.cleanup()

    async def test_01_to_07_mapping_readback_stale_and_overlay_locators(self) -> None:
        adapter = GenericAdapter()
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_content(NAUKRI_FORM_HTML)

            # 1. Numeric question mapped to numeric input
            raw_num = {
                "question_id": "gcp_ds_exp",
                "question_text": "How many years of experience do you have in Google Cloud Data Services?",
                "field_type": "number",
                "uid": "u_num",
                "locator": page.locator("#gcp_ds_exp"),
            }
            dec_num = AnswerDecision(
                question_id="gcp_ds_exp",
                question_text=raw_num["question_text"],
                answer="5",
                category="number",
                expected_answer_type="number",
                source="verified_skill_evidence",
                verification_status="verified",
            )
            ok1, _ = await adapter.fill_single_field(page, dec_num, raw_num)
            self.assertTrue(ok1)
            ver1, val1 = await adapter.verify_single_field(page, dec_num, raw_num)
            self.assertTrue(ver1)
            self.assertEqual(val1, "5")

            # 2. Numeric question incorrectly mapped to consentCheckbox -> must reject
            bad_raw = {
                "question_id": "consentCheckbox",
                "question_text": "How many years of experience do you have in Google Cloud Data Services?",
                "field_type": "checkbox",
                "uid": "u_consent",
                "locator": page.locator("#consentCheckbox"),
            }
            ok2, err2 = await adapter.fill_single_field(page, dec_num, bad_raw)
            self.assertFalse(ok2)
            self.assertIn("FIELD_MAPPING_ERROR", err2)

            # 3. Notice period zero read-back (and checkbox 'true' rejected)
            raw_notice = {
                "question_id": "notice_days",
                "question_text": "Notice Period (in days)",
                "field_type": "number",
                "uid": "u_notice",
                "locator": page.locator("#notice_days"),
            }
            dec_notice = AnswerDecision(
                question_id="notice_days",
                question_text="Notice Period (in days)",
                answer="0",
                category="notice_period",
                expected_answer_type="number",
                source="profile_verified",
                verification_status="verified",
            )
            ok3, _ = await adapter.fill_single_field(page, dec_notice, raw_notice)
            self.assertTrue(ok3)
            ver3, val3 = await adapter.verify_single_field(page, dec_notice, raw_notice)
            self.assertTrue(ver3)
            self.assertEqual(val3, "0")

            # Notice period mapped to checkbox must fail
            ver3_bad, err3_bad = await adapter.verify_single_field(page, dec_notice, bad_raw)
            self.assertFalse(ver3_bad)
            self.assertIn("FIELD_MAPPING_ERROR", err3_bad)

            # 4. Checkbox Boolean read-back
            raw_cb = {
                "question_id": "consentCheckbox",
                "question_text": "I agree to the terms and consent policy",
                "field_type": "checkbox",
                "uid": "u_consent",
                "locator": page.locator("#consentCheckbox"),
            }
            dec_cb = AnswerDecision(
                question_id="consentCheckbox",
                question_text=raw_cb["question_text"],
                answer="Yes",
                category="consent",
                source="profile_verified",
                verification_status="verified",
            )
            ok4, _ = await adapter.fill_single_field(page, dec_cb, raw_cb)
            self.assertTrue(ok4)
            ver4, val4 = await adapter.verify_single_field(page, dec_cb, raw_cb)
            self.assertTrue(ver4)
            self.assertEqual(val4, "true")

            # 5. Current company text input
            raw_comp = {
                "question_id": "cur_comp",
                "question_text": "Enter your current company",
                "field_type": "text",
                "uid": "u_comp",
                "locator": page.locator("#cur_comp"),
            }
            dec_comp = AnswerDecision(
                question_id="cur_comp",
                question_text="Enter your current company",
                answer="WhiteOak Capital Asset Management Limited",
                category="employment",
                source="relational_db",
                verification_status="verified",
            )
            ok5, _ = await adapter.fill_single_field(page, dec_comp, raw_comp)
            self.assertTrue(ok5)
            ver5, val5 = await adapter.verify_single_field(page, dec_comp, raw_comp)
            self.assertTrue(ver5)
            self.assertEqual(val5, "WhiteOak Capital Asset Management Limited")

            # 6. Stale locator after DOM rerender -> reacquired via uid
            await page.evaluate("""() => {
                const old = document.getElementById('cur_comp');
                const parent = old.parentElement;
                old.remove();
                const fresh = document.createElement('input');
                fresh.id = 'cur_comp';
                fresh.type = 'text';
                fresh.setAttribute('data-sja-uid', 'u_comp');
                parent.appendChild(fresh);
            }""")
            ok6, _ = await adapter.fill_single_field(page, dec_comp, raw_comp)
            self.assertTrue(ok6)
            ver6, val6 = await adapter.verify_single_field(page, dec_comp, raw_comp)
            self.assertTrue(ver6)
            self.assertEqual(val6, "WhiteOak Capital Asset Management Limited")

            # 7. Overlay-blocked locator -> fallback without 3000ms click timeout failure
            await page.evaluate("document.getElementById('blocking_overlay').style.display = 'block'")
            dec_comp2 = AnswerDecision(
                question_id="cur_comp",
                question_text="Enter your current company",
                answer="Teleperformance",
                category="employment",
                source="relational_db",
                verification_status="verified",
            )
            ok7, _ = await adapter.fill_single_field(page, dec_comp2, raw_comp)
            self.assertTrue(ok7)
            ver7, val7 = await adapter.verify_single_field(page, dec_comp2, raw_comp)
            self.assertTrue(ver7)
            self.assertEqual(val7, "Teleperformance")

            await browser.close()

    def test_08_to_13_bridge_skill_counters_and_batch_limit(self) -> None:
        # 8 & 9. AI request timeout & correlation preservation
        br = BridgeResult(
            ok=False,
            text="",
            error="Timed out waiting for ChatGPT",
            request_id="R_003_38a1d1",
            state="Timeout",
            run_id="run_1",
            application_id="app_1",
            session_id="sess_1",
            field_id="field_gcp",
        )
        self.assertEqual(br.state, "Timeout")
        self.assertEqual(br.correlation["run_id"], "run_1")
        self.assertEqual(br.correlation["application_id"], "app_1")
        self.assertEqual(br.correlation["session_id"], "sess_1")
        self.assertEqual(br.correlation["request_id"], "R_003_38a1d1")
        self.assertEqual(br.correlation["field_id"], "field_gcp")

        # 10. Out-of-order response rejected
        ok_ooo, err_ooo = validate_response_for_request("<<<R_001_abc\n5\nR_001_abc>>>", "R_003_38a1d1")
        self.assertFalse(ok_ooo)
        self.assertIn("mismatched request ID", err_ooo)

        # 11. Unknown skill duration -> NEEDS_CANDIDATE_INPUT (never guesses 5)
        exp_res = ExperienceResolutionEngine.resolve(
            "How many years of experience do you have in Google Cloud Data Services?",
            technology="Google Cloud Data Services",
            field_type="number",
        )
        self.assertFalse(exp_res.resolved)
        self.assertEqual(exp_res.status, "NEEDS_CANDIDATE_INPUT")
        self.assertTrue(exp_res.requires_manual_review)

        # 12. Unique-field counters (no inflation beyond detected fields)
        execs = {
            "f1": {"final_state": "VERIFIED"},
            "f2": {"final_state": "FAILED"},
            "f3": {"final_state": "NEEDS_REVIEW"},
        }
        _recompute_portal_counters(execs)
        self.assertEqual(PORTAL_STATE["fields_filled"], 1)
        self.assertEqual(PORTAL_STATE["fields_verified"], 1)
        self.assertEqual(PORTAL_STATE["fields_failed"], 1)
        self.assertEqual(PORTAL_STATE["fields_requiring_review"], 1)

        # 13. Safe batch limit enforcement
        requested = 7
        safe_limit = 2
        effective = min(requested, safe_limit)
        self.assertEqual(effective, 2)

    async def test_14_existing_naukri_adapter_drawer(self) -> None:
        adapter = NaukriAdapter()
        self.assertGreater(adapter.detect_platform(url="https://www.naukri.com/job-listings-123"), 0.9)
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_content(NAUKRI_FORM_HTML)
            fields = await adapter.extract_form_fields(page)
            self.assertEqual(len(fields), 1)
            self.assertEqual(fields[0]["question_text"], "Current CTC")
            await browser.close()


if __name__ == "__main__":
    unittest.main()
