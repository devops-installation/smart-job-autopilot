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
from resume_selector import select_resume_for_jd
from workday_portal import PROFILE_PATH

ORVERA_HTML = """
<!doctype html>
<html>
<head><title>DevOps Engineer - Orvera AI</title></head>
<body style="font-family: sans-serif; max-width: 640px; margin: 20px auto;">
  <h1>DevOps Engineer — Orvera AI</h1>
  <p>Pune, India · Required: AWS, GCP, Azure, CI/CD, Docker, Kubernetes, Bash, Python</p>
  <form id="apply-form">
    <div><label for="full_name">Full name</label><br/><input id="full_name" name="full_name" type="text" required style="width:100%"/></div><br/>
    <div><label for="email">Email address</label><br/><input id="email" name="email" type="email" required style="width:100%"/></div><br/>
    <div><label for="phone">Phone number</label><br/><input id="phone" name="phone" type="tel" required style="width:100%"/></div><br/>
    <div><label for="current_location">Current location</label><br/><input id="current_location" name="current_location" type="text" required style="width:100%"/></div><br/>
    <div><label for="position">Position</label><br/><input id="position" name="position" type="text" value="DevOps Engineer" style="width:100%"/></div><br/>
    <div><label for="preferred_location">Preferred work location</label><br/><input id="preferred_location" name="preferred_location" type="text" style="width:100%"/></div><br/>
    <div><label for="resume">Resume or CV</label><br/><input id="resume" name="resume" type="file" accept=".pdf,.doc,.docx"/></div><br/>
    <div><label for="linkedin">LinkedIn profile</label><br/><input id="linkedin" name="linkedin" type="url" style="width:100%"/></div><br/>
    <div><label for="portfolio">Portfolio or GitHub</label><br/><input id="portfolio" name="portfolio" type="url" style="width:100%"/></div><br/>
    <fieldset role="radiogroup" aria-label="Are you authorized to work in this location?">
      <legend>Are you authorized to work in this location?</legend>
      <label><input type="radio" name="work_auth" value="Yes" /> Yes</label>
      <label><input type="radio" name="work_auth" value="No" /> No</label>
    </fieldset><br/>
    <fieldset role="radiogroup" aria-label="Do you require visa sponsorship?">
      <legend>Do you require visa sponsorship?</legend>
      <label><input type="radio" name="visa" value="Yes" /> Yes</label>
      <label><input type="radio" name="visa" value="No" /> No</label>
    </fieldset><br/>
    <div><label for="summary">Brief professional summary</label><br/><textarea id="summary" name="summary" rows="3" style="width:100%"></textarea></div><br/>
    <label><input id="consent" name="consent" type="checkbox" required /> I consent to Orvera AI processing my data for this application.</label><br/><br/>
    <label><input id="data_handling" name="data_handling" type="checkbox" required /> By using this form you agree with handling of your data by this website. *</label><br/><br/>
    <button type="submit">Submit application</button>
  </form>
</body>
</html>
"""


class TestOrveraE2ERegression(unittest.TestCase):
    def setUp(self):
        db.init_db()

    def test_01_resume_selection_tracks(self):
        for title, jd, expected_track in [
            ("AWS Cloud Engineer", "AWS EKS ECS CloudFormation IAM", "AWS"),
            ("Azure Cloud Engineer", "Azure AKS Azure DevOps Entra", "Azure"),
            ("GCP Engineer", "GCP GKE Cloud Run BigQuery", "GCP"),
            ("DevOps Engineer", "Kubernetes Terraform Jenkins ArgoCD", "DevOps"),
        ]:
            res = select_resume_for_jd(title, jd)
            self.assertEqual(res["track"], expected_track)
            self.assertTrue(res["exists"], f"Missing resume for {expected_track}")
            self.assertEqual(res["status"], "SELECTED")
            self.assertGreater(res["confidence"], 0.6)

    def test_02_work_authorization_location_guard(self):
        engine = SharedAnswerEngine(profile_path=PROFILE_PATH)

        async def _run():
            q_uk = NormalizedQuestion(
                platform="generic",
                company="GlobalCo",
                job_title="Cloud Engineer",
                job_description="Location: London, United Kingdom. Visa sponsorship available.",
                question_id="work_auth_uk",
                question_text="Are you authorized to work in this location?",
                field_label="Are you authorized to work in this location?",
                field_type="radio",
                available_options=["Yes", "No"],
            )
            dec = await engine.decide(q_uk, context=None, use_ai=False)
            self.assertTrue(dec.unresolved)

        asyncio.run(_run())

    def test_03_orvera_controlled_fixture_playwright_e2e_and_readback(self):
        adapter = GenericAdapter()
        engine = SharedAnswerEngine(profile_path=PROFILE_PATH)
        out_png = Path(r"C:\Users\opcode\.gemini\antigravity\brain\026276b2-9b2f-421f-b82b-91593b13af1f\orvera_e2e_verified.png")

        async def _run():
            from playwright.async_api import async_playwright

            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                page = await browser.new_page(viewport={"width": 800, "height": 1100})
                await page.set_content(ORVERA_HTML)

                resume_info = select_resume_for_jd(
                    "DevOps Engineer",
                    "Orvera AI Pune, India AWS GCP Azure CI/CD Docker Kubernetes Bash Python Terraform",
                )
                self.assertTrue(resume_info["exists"])
                await page.locator("#resume").set_input_files(resume_info["file_path"])

                raws = await adapter.extract_form_fields(page)
                raw_by_id = {f["question_id"]: f for f in raws}
                norms = adapter.normalize_questions(raws, {
                    "company": "Orvera AI",
                    "job_title": "DevOps Engineer",
                    "job_description": "Orvera AI Pune, India DevOps Engineer AWS GCP Azure CI/CD Docker Kubernetes Bash Python Terraform",
                })
                decs = await engine.decide_batch(norms, context=None, use_ai=False)

                for q, d in zip(norms, decs):
                    if d.source == "prefilled":
                        continue
                    self.assertFalse(d.unresolved, f"Unexpected unresolved {q.question_id}: {d}")
                    ok_f, err_f = await adapter.fill_single_field(page, d, raw_by_id[q.question_id])
                    self.assertTrue(ok_f, f"Fill failed for {q.question_id}: {err_f}")
                    ok_v, ver_v = await adapter.verify_single_field(page, d, raw_by_id[q.question_id])
                    self.assertTrue(ok_v, f"Verify failed for {q.question_id}: {ver_v}")

                # Verify exact readback values and zero cross-field contamination
                self.assertEqual(await page.locator("#full_name").input_value(), "Shubham Dilipkumar Phanse")
                self.assertEqual(await page.locator("#email").input_value(), "shubham.phanse.engineer@gmail.com")
                self.assertIn("8087577789", await page.locator("#phone").input_value())
                loc_val = await page.locator("#current_location").input_value()
                self.assertEqual(loc_val, "Titwala, Kalyan, Thane")
                self.assertNotIn("http", loc_val.lower())
                self.assertEqual(await page.locator("#position").input_value(), "DevOps Engineer")
                self.assertEqual(await page.locator("#linkedin").input_value(), "https://www.linkedin.com/in/shubham-phanse-39a56b294")
                self.assertEqual(await page.locator("#portfolio").input_value(), "https://devops-installation.github.io/shubham-phanse-portfolio/")
                self.assertTrue(await page.locator("input[name='work_auth'][value='Yes']").is_checked())
                self.assertTrue(await page.locator("input[name='visa'][value='No']").is_checked())
                self.assertTrue(len(await page.locator("#summary").input_value()) > 20)
                self.assertTrue(await page.locator("#consent").is_checked())
                self.assertTrue(await page.locator("#data_handling").is_checked())
                self.assertIn("Shubham_Phanse_DevOps_Resume.pdf", await page.locator("#resume").input_value())

                await page.screenshot(path=str(out_png), full_page=True)
                await browser.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
