import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import db
from adapters.generic_adapter import GenericAdapter
from engine.answer_engine import SharedAnswerEngine
from engine.models import NormalizedQuestion


class TestDynamicFormIntelligence(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self.tmpdir.name) / "test_dyn.db"
        db.init_db()
        self.prof = {
            "personal": {
                "first_name": "Shubham",
                "last_name": "Phanse",
                "full_name": "Shubham Dilipkumar Phanse",
                "email": "shubham.phanse.engineer@gmail.com",
                "phone": "8087577789",
                "city": "Thane",
                "country": "India",
                "total_experience_years": "5",
                "notice_period_days": "0",
                "immediate_joiner": "Yes",
                "skills_summary": "AWS, Kubernetes, Terraform, Docker, Azure, Linux, Python, Jenkins",
            }
        }
        self.prof_path = Path(self.tmpdir.name) / "profile.json"
        self.prof_path.write_text(json.dumps(self.prof), encoding="utf-8")
        db.sync_candidate_facts_from_profile(self.prof)

    def tearDown(self):
        db.DB_PATH = self.orig_db_path
        self.tmpdir.cleanup()

    def test_01_unseen_wordings_and_false_positive_guards(self):
        engine = SharedAnswerEngine(profile_path=self.prof_path)
        jd = "Looking for a Cloud DevOps Engineer with Kubernetes, Terraform, and AWS."

        async def _run():
            qs = [
                NormalizedQuestion(
                    platform="generic", company="Acme", job_title="DevOps", job_description=jd,
                    question_id="q_prof_exp", question_text="How many years have you worked professionally?",
                    field_label="How many years have you worked professionally?", field_type="number",
                ),
                NormalizedQuestion(
                    platform="generic", company="Acme", job_title="DevOps", job_description=jd,
                    question_id="q_overall_exp", question_text="Please mention your overall work experience.",
                    field_label="Please mention your overall work experience.", field_type="text",
                ),
                NormalizedQuestion(
                    platform="generic", company="Acme", job_title="DevOps", job_description=jd,
                    question_id="q_relevant_exp", question_text="How much experience do you have relevant to this position?",
                    field_label="How much experience do you have relevant to this position?", field_type="number",
                ),
                NormalizedQuestion(
                    platform="generic", company="Acme", job_title="DevOps", job_description=jd,
                    question_id="q_bare_exp", question_text="Experience",
                    field_label="Experience", field_type="text",
                ),
                NormalizedQuestion(
                    platform="generic", company="Acme", job_title="DevOps", job_description=jd,
                    question_id="q_avail", question_text="What is your current joining availability?",
                    field_label="What is your current joining availability?", field_type="select",
                    available_options=["Immediate", "15 days", "30 days", "60 days"],
                ),
                NormalizedQuestion(
                    platform="generic", company="Acme", job_title="DevOps", job_description=jd,
                    question_id="q_imm", question_text="Are you available to join immediately?",
                    field_label="Are you available to join immediately?", field_type="radio",
                    available_options=["Yes", "No"],
                ),
                NormalizedQuestion(
                    platform="generic", company="Acme", job_title="DevOps", job_description=jd,
                    question_id="q_skills", question_text="Mention your core technical competencies.",
                    field_label="Mention your core technical competencies.", field_type="textarea",
                    constraints={"max_chars": 60},
                ),
                NormalizedQuestion(
                    platform="generic", company="Acme", job_title="DevOps", job_description=jd,
                    question_id="q_tech_list", question_text="List technologies you have hands-on experience with.",
                    field_label="List technologies you have hands-on experience with.", field_type="text",
                ),
            ]
            decs = await engine.decide_batch(qs, context=None, use_ai=False)
            by_id = {d.question_id: d for d in decs}

            # Total / professional experience grounded in total_experience_years
            self.assertEqual(by_id["q_prof_exp"].answer, "5")
            self.assertTrue(by_id["q_prof_exp"].evidence)
            self.assertIn("5", by_id["q_overall_exp"].answer)

            # Relevant role-specific experience & bare "Experience" must NOT equate to total_experience_years
            self.assertTrue(by_id["q_relevant_exp"].unresolved)
            self.assertTrue(by_id["q_bare_exp"].unresolved)

            # Joining availability & immediate joiner
            self.assertEqual(by_id["q_avail"].answer, "Immediate")
            self.assertEqual(by_id["q_imm"].answer, "Yes")

            # Dynamic JD-prioritized skills within max_chars
            self.assertLessEqual(len(by_id["q_skills"].answer), 60)
            self.assertIn("AWS", by_id["q_skills"].answer)
            self.assertIn("Kubernetes", by_id["q_tech_list"].answer)

        asyncio.run(_run())

    def test_02_playwright_direct_execution_and_dom_readback_across_controls(self):
        adapter = GenericAdapter()
        engine = SharedAnswerEngine(profile_path=self.prof_path)
        html = """
        <form>
          <label for="f_name">Full Name *</label>
          <input id="f_name" type="text" required />

          <label for="f_exp">How many years have you worked professionally? *</label>
          <input id="f_exp" type="number" required />

          <label for="f_avail">What is your current joining availability? *</label>
          <select id="f_avail" required>
            <option value="">Select</option>
            <option value="imm">Immediate</option>
            <option value="30d">30 days</option>
          </select>

          <fieldset role="radiogroup" aria-label="Are you available to join immediately?">
            <legend>Are you available to join immediately?</legend>
            <label><input type="radio" name="imm_join" value="Yes" /> Yes</label>
            <label><input type="radio" name="imm_join" value="No" /> No</label>
          </fieldset>

          <label for="f_skills">Mention your core technical competencies.</label>
          <textarea id="f_skills"></textarea>

          <label><input id="f_consent" type="checkbox" required /> I agree to privacy terms and background check consent.</label>
        </form>
        """

        async def _run():
            from playwright.async_api import async_playwright

            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                page = await browser.new_page()
                await page.set_content(html)

                raws = await adapter.extract_form_fields(page)
                raw_by_id = {f["question_id"]: f for f in raws}
                norms = adapter.normalize_questions(raws, {
                    "company": "DynCorp",
                    "job_title": "Cloud DevOps Engineer",
                    "job_description": "Kubernetes Terraform AWS",
                })
                decs = await engine.decide_batch(norms, context=None, use_ai=False)

                verified_ids = []
                for q, d in zip(norms, decs):
                    if q.question_id == "f_consent":
                        # Legal/privacy consent checkbox must remain manual (unresolved / never auto-checked)
                        self.assertTrue(d.unresolved)
                        continue
                    self.assertFalse(d.unresolved, f"Unexpected unresolved {q.question_id}: {d}")
                    ok_f, err_f = await adapter.fill_single_field(page, d, raw_by_id[q.question_id])
                    self.assertTrue(ok_f, f"Fill failed for {q.question_id}: {err_f}")
                    ok_v, ver_v = await adapter.verify_single_field(page, d, raw_by_id[q.question_id])
                    self.assertTrue(ok_v, f"Verify failed for {q.question_id}: {ver_v}")
                    verified_ids.append(q.question_id)

                self.assertEqual(await page.locator("#f_name").input_value(), "Shubham Dilipkumar Phanse")
                self.assertEqual(await page.locator("#f_exp").input_value(), "5")
                self.assertEqual(await page.locator("#f_avail").input_value(), "imm")
                self.assertTrue(await page.locator("input[name='imm_join'][value='Yes']").is_checked())
                self.assertIn("Kubernetes", await page.locator("#f_skills").input_value())
                self.assertFalse(await page.locator("#f_consent").is_checked())
                self.assertEqual(len(verified_ids), 5)
                await browser.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
