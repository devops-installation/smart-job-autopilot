import sys
import tempfile
import unittest
from pathlib import Path

from playwright.async_api import async_playwright

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import db
from adapters.linkedin_adapter import LINKEDIN_WORKFLOW_STATES, LinkedInAdapter
from engine.answer_formatter import format_fact_for_field
from engine.job_relevance import evaluate_job_relevance
from engine.models import AnswerDecision, NormalizedQuestion
from engine.question_matcher import hybrid_match


LINKEDIN_MODAL_HTML = """<!DOCTYPE html>
<html>
<body>
  <div class="job-details-jobs-unified-top-card__job-title">Cloud DevOps Engineer</div>
  <div class="job-details-jobs-unified-top-card__company-name"><a>Acme Cloud India</a></div>
  <div class="job-details-jobs-unified-top-card__primary-description-container">
    <span class="tvm__text">Mumbai, Maharashtra, India</span>
  </div>
  <div class="jobs-easy-apply-modal artdeco-modal" role="dialog">
    <h3>Additional Questions</h3>
    <fieldset id="fs_bachelor">
      <legend>Have you completed the following level of education: Bachelor's Degree? *</legend>
      <input type="radio" id="edu_yes" name="bachelor" value="Yes" required />
      <label for="edu_yes">Yes</label>
      <input type="radio" id="edu_no" name="bachelor" value="No" required />
      <label for="edu_no">No</label>
    </fieldset>
    <fieldset id="fs_sponsorship">
      <legend>Will you now or in the future require sponsorship for employment visa status? *</legend>
      <input type="radio" id="sp_yes" name="sponsor" value="Yes" required />
      <label for="sp_yes">Yes</label>
      <input type="radio" id="sp_no" name="sponsor" value="No" required />
      <label for="sp_no">No</label>
    </fieldset>
    <div class="fb-dash-form-element">
      <label for="aws_exp">How many years of work experience do you have with Amazon Web Services (AWS)? *</label>
      <input id="aws_exp" type="text" maxlength="20" required value="5 years" aria-invalid="true"
             oninput="const ok=/^\\d+(\\.\\d+)?$/.test(this.value.trim()); this.setAttribute('aria-invalid', ok ? 'false' : 'true'); const e=document.getElementById('aws_err'); if(e) e.style.display=ok?'none':'block';" />
      <div id="aws_err" class="artdeco-inline-feedback--error" role="alert">Invalid input</div>
    </div>
    <button type="button">Submit application</button>
  </div>
</body>
</html>"""


class TestLinkedInEasyApply(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._orig_db_path = db.DB_PATH
        self._tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = Path(self._tmp.name) / "test_linkedin.db"
        db.init_db()
        db.seed_relational_career_records()

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db_path
        self._tmp.cleanup()

    def test_a_numeric_experience_rejects_years_suffix_on_linkedin(self) -> None:
        q = NormalizedQuestion(
            platform="linkedin",
            company="Acme Cloud India",
            job_title="Cloud DevOps Engineer",
            job_description="AWS, Kubernetes, Terraform",
            question_id="aws_exp",
            question_text="How many years of work experience do you have with Amazon Web Services (AWS)?",
            field_label="AWS experience",
            field_type="text",
            required=True,
            selector_metadata={"max_length": 20, "validation_message": "Invalid input"},
        )
        fmt = format_fact_for_field("skill_duration", "5", q, unit="years", data_type="number")
        self.assertTrue(fmt.valid)
        self.assertEqual(fmt.value, "5")
        self.assertNotIn("years", fmt.value)

    def test_b_and_c_bachelor_completion_and_contextual_sponsorship(self) -> None:
        q_edu = NormalizedQuestion(
            platform="linkedin",
            company="Acme Cloud India",
            job_title="Cloud DevOps Engineer",
            job_description="Mumbai, India",
            question_id="fs_bachelor",
            question_text="Have you completed the following level of education: Bachelor's Degree?",
            field_label="Bachelor's Degree",
            field_type="radio",
            available_options=["Yes", "No"],
        )
        res_edu = hybrid_match(q_edu, facts_by_key={}, qa_rows=[], profile={})
        self.assertTrue(res_edu.matched)
        self.assertEqual(res_edu.answer, "Yes")

        q_sp_india = NormalizedQuestion(
            platform="linkedin",
            company="Acme Cloud India",
            job_title="Cloud DevOps Engineer",
            job_description="Location: Mumbai, India",
            question_id="fs_sponsorship",
            question_text="Will you now or in the future require sponsorship for employment visa status?",
            field_label="Visa sponsorship",
            field_type="radio",
            available_options=["Yes", "No"],
            selector_metadata={"job_location": "Mumbai, Maharashtra, India"},
        )
        res_india = hybrid_match(q_sp_india, facts_by_key={}, qa_rows=[], profile={})
        self.assertTrue(res_india.matched)
        self.assertEqual(res_india.answer, "No")

        q_sp_us = NormalizedQuestion(
            platform="linkedin",
            company="US Cloud Corp",
            job_title="Cloud DevOps Engineer",
            job_description="Location: San Francisco, United States",
            question_id="fs_sponsorship_us",
            question_text="Will you now or in the future require sponsorship for employment visa status?",
            field_label="Visa sponsorship",
            field_type="radio",
            available_options=["Yes", "No"],
            selector_metadata={"job_location": "San Francisco, United States"},
        )
        res_us = hybrid_match(q_sp_us, facts_by_key={}, qa_rows=[], profile={})
        self.assertTrue(res_us.matched)
        self.assertEqual(res_us.answer, "Yes")

        q_sp_unk = NormalizedQuestion(
            platform="linkedin",
            company="Mystery Corp",
            job_title="Cloud Engineer",
            job_description="",
            question_id="fs_sponsorship_unk",
            question_text="Will you now or in the future require sponsorship for employment visa status?",
            field_label="Visa sponsorship",
            field_type="radio",
            available_options=["Yes", "No"],
        )
        res_unk = hybrid_match(q_sp_unk, facts_by_key={}, qa_rows=[], profile={})
        self.assertFalse(res_unk.matched)
        self.assertEqual(res_unk.status, "needs_candidate_input")

    def test_e_job_relevance_allowlist_and_exclusions(self) -> None:
        good = evaluate_job_relevance(
            title="Cloud Platform Engineer",
            description="Manage AWS, Kubernetes, Terraform, and CI/CD pipelines.",
            location="Mumbai, India",
        )
        self.assertTrue(good["eligible"])

        bad_sap = evaluate_job_relevance(title="SAP BW IP Consultant-(Immediate To 30 days joiner)")
        self.assertFalse(bad_sap["eligible"])

        bad_qa = evaluate_job_relevance(title="Automation Test Engineer")
        self.assertFalse(bad_qa["eligible"])

    async def test_d_linkedin_modal_inspector_fill_verify_and_submit_protection(self) -> None:
        self.assertEqual(len(LINKEDIN_WORKFLOW_STATES), 18)
        adapter = LinkedInAdapter()
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_content(LINKEDIN_MODAL_HTML)

            job = await adapter.extract_job_details(page)
            self.assertEqual(job["company"], "Acme Cloud India")
            self.assertIn("India", job["location"])

            modal_info = await adapter.inspect_easy_apply_modal(page)
            self.assertEqual(modal_info["workflow_state"], "HANDLE_VALIDATION_ERRORS")
            self.assertEqual(len(modal_info["fields"]), 3)
            self.assertTrue(modal_info["has_submit_button"])

            raw_by_id = {f["question_id"]: f for f in modal_info["fields"]}
            self.assertEqual(raw_by_id["fs_bachelor"]["available_options"], ["Yes", "No"])
            self.assertEqual(raw_by_id["aws_exp"]["max_length"], 20)
            self.assertEqual(raw_by_id["aws_exp"]["validation_message"], "Invalid input")

            # Fill and verify radio + numeric text input
            dec_edu = AnswerDecision(
                question_id="fs_bachelor",
                question_text="Have you completed the following level of education: Bachelor's Degree?",
                answer="Yes",
                selected_option="Yes",
                category="education",
                source="relational_education_records",
                verification_status="verified",
            )
            ok_e, err_e = await adapter.fill_single_field(page, dec_edu, raw_by_id["fs_bachelor"])
            self.assertTrue(ok_e, f"fill radio failed: {err_e}")
            ver_e, read_e = await adapter.verify_single_field(page, dec_edu, raw_by_id["fs_bachelor"])
            self.assertTrue(ver_e)
            self.assertEqual(read_e, "Yes")

            dec_aws = AnswerDecision(
                question_id="aws_exp",
                question_text="How many years of work experience do you have with Amazon Web Services (AWS)?",
                answer="5",
                category="experience",
                source="experience_engine",
                verification_status="verified",
            )
            ok_a, err_a = await adapter.fill_single_field(page, dec_aws, raw_by_id["aws_exp"])
            self.assertTrue(ok_a, f"fill aws_exp failed: {err_a}")
            ver_a, read_a = await adapter.verify_single_field(page, dec_aws, raw_by_id["aws_exp"])
            self.assertTrue(ver_a)
            self.assertEqual(read_a, "5")

            # Clear simulated error node and verify submit button stays protected
            await page.evaluate("document.querySelector('.artdeco-inline-feedback--error').remove()")
            adv = await adapter.advance_or_review_modal(page, allow_submit=False)
            self.assertFalse(adv["advanced"])
            self.assertEqual(adv["state"], "WAIT_FOR_APPROVED_SUBMISSION")
            self.assertTrue(adv["submit_protected"])

            await browser.close()


if __name__ == "__main__":
    unittest.main()
