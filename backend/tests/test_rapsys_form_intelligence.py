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
from engine.answer_formatter import format_fact_for_field
from engine.models import AnswerDecision, NormalizedQuestion
from engine.question_matcher import hybrid_match
from resume_selector import select_resume_for_jd


RAPSYS_FORM_HTML = """<!DOCTYPE html>
<html>
<body>
  <h1>Cloud Engineer</h1>
  <p>Singapore, Singapore</p>
  <form id="rapsys_form">
    <input id="firstName" type="text" data-sja-uid="u_fn" />
    <input id="lastName" type="text" data-sja-uid="u_ln" />
    <input id="email" type="email" data-sja-uid="u_em" />
    <select id="phoneCountry" data-sja-uid="u_cc">
      <option value="+65">Singapore (+65)</option>
      <option value="+91">India (+91)</option>
    </select>
    <input id="phone" type="tel" data-sja-uid="u_ph" />
    <input id="combinedPhone" type="tel" data-sja-uid="u_ph_comb" />
    <input id="jobTitle" type="text" data-sja-uid="u_jt" />
    <input id="company" type="text" data-sja-uid="u_co" />
    <select id="nationality" data-sja-uid="u_nat">
      <option value="">Select</option>
      <option value="Singaporean">Singaporean</option>
      <option value="Indian">Indian</option>
    </select>
    <input id="dob" type="text" placeholder="DD/MM/YYYY" data-sja-uid="u_dob" />
    <input id="currentCTC" type="number" data-sja-uid="u_cctc" />
    <input id="expectedCTC" type="number" data-sja-uid="u_ectc" />
    <input id="noticePeriod" type="number" data-sja-uid="u_np" />
    <fieldset id="relocate_fs" data-sja-uid="u_rel">
      <legend>Are you willing to relocate (If Applicable)?</legend>
      <input type="radio" id="rel_yes" name="relocate" value="Yes" />
      <label for="rel_yes">Yes</label>
      <input type="radio" id="rel_no" name="relocate" value="No" />
      <label for="rel_no">No</label>
    </fieldset>
    <input id="resumeFile" type="file" accept=".pdf,.docx" data-sja-uid="u_res" />
    <input id="consentBox" type="checkbox" data-sja-uid="u_con" />
    <label for="consentBox">I hereby give my explicit consent to the collection, processing, and use of my personal information, including my phone number and email address, for the purpose of communication and updates related to this job application.</label>
    <button type="submit">Submit Application</button>
  </form>
</body>
</html>"""


class TestRapsysFormIntelligence(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._orig_db_path = db.DB_PATH
        self._tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = Path(self._tmp.name) / "test_rapsys.db"
        db.init_db()
        db.seed_relational_career_records()

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db_path
        self._tmp.cleanup()

    def test_relocation_and_consent_policies(self) -> None:
        # Unconfirmed international relocation (Singapore) -> must ask for review, never guess Yes
        q_rel = NormalizedQuestion(
            platform="generic",
            company="Rapsys Technologies Pte. Ltd.",
            job_title="Cloud Engineer",
            job_description="Singapore, Singapore",
            question_id="relocate_fs",
            question_text="Are you willing to relocate (If Applicable)?",
            field_label="Are you willing to relocate (If Applicable)?",
            field_type="radio",
            available_options=["Yes", "No"],
            selector_metadata={"job_location": "Singapore, Singapore"},
        )
        res_rel = hybrid_match(q_rel, facts_by_key={}, qa_rows=[], profile={})
        self.assertFalse(res_rel.matched)
        self.assertEqual(res_rel.status, "needs_candidate_input")

        # Authorized consent declaration -> matched Yes
        q_con = NormalizedQuestion(
            platform="generic",
            company="Rapsys Technologies Pte. Ltd.",
            job_title="Cloud Engineer",
            job_description="",
            question_id="consentBox",
            question_text="I hereby give my explicit consent to the collection, processing, and use of my personal information, including my phone number and email address, for the purpose of communication and updates related to this job application.",
            field_label="Consent",
            field_type="checkbox",
        )
        res_con = hybrid_match(q_con, facts_by_key={}, qa_rows=[], profile={})
        self.assertTrue(res_con.matched)
        self.assertEqual(res_con.answer, "Yes")

        # Marketing/third-party consent -> NOT authorized automatically
        q_mkt = NormalizedQuestion(
            platform="generic",
            company="Rapsys Technologies Pte. Ltd.",
            job_title="Cloud Engineer",
            job_description="",
            question_id="mktBox",
            question_text="I agree to receive marketing newsletters and third-party promotional offers.",
            field_label="Marketing",
            field_type="checkbox",
        )
        res_mkt = hybrid_match(q_mkt, facts_by_key={}, qa_rows=[], profile={})
        self.assertFalse(res_mkt.matched)

        # Phone formatter: separate selector -> national; combined -> +918087577789
        q_sep = NormalizedQuestion(
            platform="generic", company="Rapsys", job_title="Cloud Engineer", job_description="",
            question_id="phone", question_text="Phone", field_label="Phone", field_type="tel",
            selector_metadata={"has_separate_country_selector": True, "country_code": "+91"},
        )
        self.assertEqual(format_fact_for_field("phone", "8087577789", q_sep).value, "8087577789")

        q_comb = NormalizedQuestion(
            platform="generic", company="Rapsys", job_title="Cloud Engineer", job_description="",
            question_id="combinedPhone", question_text="Phone", field_label="Phone", field_type="tel",
            selector_metadata={"has_separate_country_selector": False, "country_code": "+91"},
        )
        self.assertEqual(format_fact_for_field("phone", "8087577789", q_comb).value, "+918087577789")

    async def test_rapsys_phone_dob_idempotency_resume_and_consent(self) -> None:
        adapter = GenericAdapter()
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_content(RAPSYS_FORM_HTML)

            # 1. Separate country code + national phone number
            raw_cc = {
                "question_id": "phoneCountry", "question_text": "Country code", "field_type": "select",
                "uid": "u_cc", "locator": page.locator("#phoneCountry"),
                "selector_metadata": {"is_country_code": True},
            }
            dec_cc = AnswerDecision(
                question_id="phoneCountry", question_text="Country code", answer="+91", selected_option="India (+91)",
                target={"expected_country": "India", "expected_code": "+91", "uid": "u_cc"},
                category="phone", source="profile_verified", verification_status="verified",
            )
            ok_cc, _ = await adapter.fill_single_field(page, dec_cc, raw_cc)
            self.assertTrue(ok_cc)
            ver_cc, val_cc = await adapter.verify_single_field(page, dec_cc, raw_cc)
            self.assertTrue(ver_cc)
            self.assertIn("+91", val_cc)

            raw_ph = {"question_id": "phone", "question_text": "Phone", "field_type": "tel", "uid": "u_ph", "locator": page.locator("#phone")}
            dec_ph = AnswerDecision(question_id="phone", question_text="Phone", answer="8087577789", category="phone", source="profile_verified", verification_status="verified")
            self.assertTrue((await adapter.fill_single_field(page, dec_ph, raw_ph))[0])
            self.assertTrue((await adapter.verify_single_field(page, dec_ph, raw_ph))[0])

            # Combined phone input (+91 8087577789)
            raw_ph_c = {"question_id": "combinedPhone", "question_text": "Phone", "field_type": "tel", "uid": "u_ph_comb", "locator": page.locator("#combinedPhone")}
            dec_ph_c = AnswerDecision(question_id="combinedPhone", question_text="Phone", answer="+91 8087577789", category="phone", source="profile_verified", verification_status="verified")
            self.assertTrue((await adapter.fill_single_field(page, dec_ph_c, raw_ph_c))[0])
            self.assertTrue((await adapter.verify_single_field(page, dec_ph_c, raw_ph_c))[0])

            # 2. DOB fill + idempotent rescan
            raw_dob = {"question_id": "dob", "question_text": "Date of Birth", "field_type": "text", "uid": "u_dob", "locator": page.locator("#dob")}
            dec_dob = AnswerDecision(question_id="dob", question_text="Date of Birth", answer="08/01/1994", category="date", source="profile_verified", verification_status="verified")
            self.assertTrue((await adapter.fill_single_field(page, dec_dob, raw_dob))[0])
            ok_idem, msg_idem = await adapter.fill_single_field(page, dec_dob, raw_dob)
            self.assertTrue(ok_idem)
            self.assertEqual(msg_idem, "ALREADY_VERIFIED_IDEMPOTENT")

            # 3. Resume auto-selection & verified file upload
            sel = select_resume_for_jd("Cloud Engineer", "AWS Kubernetes Terraform Cloud infrastructure")
            self.assertTrue(sel["exists"])
            up = await adapter.upload_resume(page, sel["file_path"])
            self.assertTrue(up["uploaded"])
            self.assertEqual(up["verified_filename"], sel["filename"])

            # 4. Authorized consent checkbox
            raw_con = {"question_id": "consentBox", "question_text": "Consent", "field_type": "checkbox", "uid": "u_con", "locator": page.locator("#consentBox")}
            dec_con = AnswerDecision(question_id="consentBox", question_text="Consent", answer="Yes", category="consent", source="user_authorized_consent_policy", verification_status="verified")
            self.assertTrue((await adapter.fill_single_field(page, dec_con, raw_con))[0])
            ver_con, val_con = await adapter.verify_single_field(page, dec_con, raw_con)
            self.assertTrue(ver_con)
            self.assertEqual(val_con, "true")

            await browser.close()


if __name__ == "__main__":
    unittest.main()
