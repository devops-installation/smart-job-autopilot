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
from workday_portal import PROFILE_PATH

COMPLEX_FORM_HTML = """
<!doctype html>
<html>
<head><title>AWS Administrator / Cloud Engineer - Enterprise Portal</title></head>
<body style="font-family: sans-serif; max-width: 780px; margin: 20px auto;">
  <h1>AWS Administrator / Cloud Engineer</h1>
  <p>Job Location: Bengaluru, Karnataka, India</p>
  <form id="complex-form">
    <section id="sec_personal" class="form-section">
      <h2>Personal Information</h2>
      <div><label for="first_name">First Name *</label><input id="first_name" type="text" required /></div>
      <div><label for="middle_name">Middle Name</label><input id="middle_name" type="text" /></div>
      <div><label for="last_name">Last Name *</label><input id="last_name" type="text" required /></div>
      <div><label for="dob">Date of Birth *</label><input id="dob" type="date" required /></div>
      <div>
        <label for="gender">Gender *</label>
        <select id="gender" required><option value="">Select</option><option value="Male">Male</option><option value="Female">Female</option></select>
      </div>
    </section>

    <section id="sec_contact" class="form-section">
      <h2>Contact Information</h2>
      <div>
        <label for="country-codes">Country Code *</label>
        <select id="country-codes" autocomplete="tel-country-code" required>
          <option value="+354">Iceland +354</option>
          <option value="+91">India +91</option>
          <option value="+1">United States +1</option>
        </select>
      </div>
      <div><label for="phone">Mobile Number *</label><input id="phone" type="tel" required /></div>
      <div><label for="current_location">Current Location *</label><input id="current_location" type="text" required /></div>
      <div><label for="preferred_location">Preferred Location</label><input id="preferred_location" type="text" /></div>
    </section>

    <section id="sec_comp" class="form-section">
      <h2>Compensation &amp; Availability</h2>
      <div>
        <label for="sal_currency">Salary Currency *</label>
        <select id="sal_currency" required><option value="">Select</option><option value="USD">USD</option><option value="INR">INR</option></select>
      </div>
      <div><label for="curr_sal">Current Annual Salary (INR) *</label><input id="curr_sal" type="number" required /></div>
      <div><label for="exp_sal">Expected Annual Salary (INR) *</label><input id="exp_sal" type="number" required /></div>
      <div><label for="avail_days">Available to join (in days) *</label><input id="avail_days" type="number" required /></div>
    </section>

    <section id="sec_exp" class="form-section">
      <h2>Experience Details</h2>
      <div class="experience-card" data-record-id="exp_1">
        <div><label for="exp1_comp">Company Name</label><input id="exp1_comp" type="text" /></div>
        <div><label for="exp1_title">Job Title</label><input id="exp1_title" type="text" /></div>
      </div>
      <div class="experience-card" data-record-id="exp_2">
        <div><label for="exp2_comp">Company Name</label><input id="exp2_comp" type="text" /></div>
        <div><label for="exp2_title">Job Title</label><input id="exp2_title" type="text" /></div>
      </div>
      <div class="experience-card" data-record-id="exp_3">
        <div><label for="exp3_comp">Company Name</label><input id="exp3_comp" type="text" /></div>
        <div><label for="exp3_title">Job Title</label><input id="exp3_title" type="text" /></div>
      </div>
      <div class="experience-card" data-record-id="exp_4">
        <div><label for="exp4_comp">Company Name</label><input id="exp4_comp" type="text" /></div>
        <div><label for="exp4_title">Job Title</label><input id="exp4_title" type="text" /></div>
      </div>
      <div class="experience-card" data-record-id="exp_5">
        <div><label for="exp5_comp">Company Name</label><input id="exp5_comp" type="text" /></div>
        <div><label for="exp5_title">Job Title</label><input id="exp5_title" type="text" /></div>
      </div>
      <div class="experience-card" data-record-id="exp_6">
        <div><label for="exp6_comp">Company Name</label><input id="exp6_comp" type="text" /></div>
        <div><label for="exp6_title">Job Title</label><input id="exp6_title" type="text" /></div>
      </div>
      <button type="button" id="add_exp_btn">Add Experience Details</button>
    </section>

    <section id="sec_edu" class="form-section">
      <h2>Education Details</h2>
      <div class="education-card" data-record-id="edu_1">
        <div><label for="edu1_course">Course</label><input id="edu1_course" type="text" /></div>
        <div><label for="edu1_univ">University / College</label><input id="edu1_univ" type="text" /></div>
      </div>
      <button type="button" id="add_edu_btn">Add Education Details</button>
    </section>

    <section id="sec_skills" class="form-section">
      <h2>Skills</h2>
      <div><label for="skills_tag_input">Technical Skills</label><input id="skills_tag_input" type="text" /></div>
      <div id="skill-chips"></div>
      <script>
        document.getElementById('skills_tag_input').addEventListener('keydown', (e) => {
          if (e.key === 'Enter' && e.target.value.trim()) {
            e.preventDefault();
            const span = document.createElement('span');
            span.className = 'skill-chip';
            span.textContent = e.target.value.trim();
            document.getElementById('skill-chips').appendChild(span);
            e.target.value = '';
          }
        });
      </script>
    </section>

    <section id="sec_privacy" class="form-section">
      <h2>Privacy &amp; Verification</h2>
      <div class="g-recaptcha captcha-box" id="captcha_widget">CAPTCHA</div>
      <label><input id="privacy_cb" type="checkbox" required /> I agree to the privacy terms.</label>
    </section>
  </form>
</body>
</html>
"""


class TestComplexMultiSectionForms(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self.tmpdir.name) / "test_complex.db"
        db.init_db()
        prof_data = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
        db.sync_candidate_facts_from_profile(prof_data)

    def tearDown(self):
        db.DB_PATH = self.orig_db_path
        self.tmpdir.cleanup()

    def test_01_employment_validation_detects_overlaps_duplicates_and_future_dates(self):
        records = [
            {"company": "WhiteOak Capital Asset Management Limited", "job_title": "Cloud Engineer", "start_date": "2026-01-01", "end_date": "2026-12-31", "currently_working": True},
            {"company": "WhiteOak Capital Asset Management Limited", "job_title": "Cloud Engineer", "start_date": "2024-01-01", "end_date": "2025-12-10", "currently_working": False},
            {"company": "OverlapCo", "job_title": "DevOps", "start_date": "2024-06-01", "end_date": "2025-03-01", "currently_working": False},
        ]
        res = db.validate_employment_records(records, verified_lwd="2025-12-10")
        self.assertFalse(res["valid"])
        types = {c["type"] for c in res["conflicts"]}
        self.assertIn("future_employment_date", types)
        self.assertIn("historical_marked_current", types)
        self.assertIn("duplicate_company", types)
        self.assertIn("overlapping_period", types)

    def test_02_education_and_verification_documents_facts(self):
        db.upsert_education_record(
            "edu_be",
            course="Bachelor of Engineering",
            branch="Mechanical Engineering",
            university="University of Mumbai",
            start_date="2011-06-15",
            end_date="2017-05-24",
            location="Karjat, Maharashtra, India",
        )
        edus = db.list_education_records()
        self.assertEqual(len(edus), 1)
        self.assertEqual(edus[0]["course"], "Bachelor of Engineering")
        self.assertEqual(edus[0]["branch"], "Mechanical Engineering")

        engine = SharedAnswerEngine(profile_path=PROFILE_PATH)

        async def _run():
            q_bank = NormalizedQuestion(
                platform="generic", company="Co", job_title="Cloud", job_description="",
                question_id="doc_bank", question_text="Do you have salary bank statements available?",
                field_label="Salary bank statements", field_type="radio", available_options=["Yes", "No"],
            )
            q_f16 = NormalizedQuestion(
                platform="generic", company="Co", job_title="Cloud", job_description="",
                question_id="doc_f16", question_text="Do you have Form 16?",
                field_label="Form 16", field_type="radio", available_options=["Yes", "No"],
            )
            decs = await engine.decide_batch([q_bank, q_f16], context=None, use_ai=False)
            self.assertEqual(decs[0].answer, "Yes")
            self.assertEqual(decs[1].answer, "No")

        asyncio.run(_run())

    def test_03_section_discovery_repeating_cards_and_playwright_readback(self):
        adapter = GenericAdapter()
        engine = SharedAnswerEngine(profile_path=PROFILE_PATH)

        async def _run():
            from playwright.async_api import async_playwright

            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                page = await browser.new_page(viewport={"width": 900, "height": 1100})
                await page.set_content(COMPLEX_FORM_HTML)

                discovered = await adapter.extract_sections_and_records(page)
                self.assertTrue(discovered["captcha_detected"])
                secs = {s["semantic_type"]: s for s in discovered["sections"]}
                self.assertIn("personal_information", secs)
                self.assertIn("contact_information", secs)
                self.assertIn("compensation", secs)
                self.assertIn("employment_history", secs)
                self.assertEqual(len(secs["employment_history"]["records"]), 6)
                self.assertTrue(any(b["kind"] == "add_experience" for b in secs["employment_history"]["action_buttons"]))
                self.assertEqual(len(secs["education_details"]["records"]), 1)

                # Fill personal, contact, and compensation sections via SharedAnswerEngine + Playwright
                target_ids = {
                    "first_name", "middle_name", "last_name", "dob", "gender",
                    "country-codes", "phone", "current_location",
                    "sal_currency", "curr_sal", "exp_sal", "avail_days",
                }
                raws = [f for f in discovered["fields"] if f["question_id"] in target_ids]
                raw_by_id = {f["question_id"]: f for f in raws}
                norms = adapter.normalize_questions(raws, {
                    "company": "Enterprise",
                    "job_title": "AWS Administrator / Cloud Engineer",
                    "job_description": "Job Location: Bengaluru, Karnataka, India",
                })
                decs = await engine.decide_batch(norms, context=None, use_ai=False)
                for q, d in zip(norms, decs):
                    self.assertFalse(d.unresolved, f"Unresolved {q.question_id}: {d}")
                    ok_f, err_f = await adapter.fill_single_field(page, d, raw_by_id[q.question_id])
                    self.assertTrue(ok_f, f"Fill failed for {q.question_id}: {err_f}")
                    ok_v, ver_v = await adapter.verify_single_field(page, d, raw_by_id[q.question_id])
                    self.assertTrue(ok_v, f"Verify failed for {q.question_id}: {ver_v}")

                # Multi-select skills tag input
                ok_sk, added_sk = await adapter.fill_multiselect_skills(
                    page,
                    page.locator("#skills_tag_input"),
                    ["AWS", "Kubernetes", "Terraform"],
                    max_items=3,
                )
                self.assertTrue(ok_sk)
                self.assertEqual(added_sk, ["AWS", "Kubernetes", "Terraform"])

                # Exact DOM readback assertions
                self.assertEqual(await page.locator("#first_name").input_value(), "Shubham")
                self.assertEqual(await page.locator("#middle_name").input_value(), "Dilipkumar")
                self.assertEqual(await page.locator("#last_name").input_value(), "Phanse")
                self.assertEqual(await page.locator("#dob").input_value(), "1994-01-08")
                self.assertEqual(await page.locator("#gender").input_value(), "Male")
                self.assertEqual(await page.locator("#country-codes").input_value(), "+91")
                self.assertIn("8087577789", await page.locator("#phone").input_value())
                self.assertEqual(await page.locator("#current_location").input_value(), "Titwala, Kalyan, Thane")
                self.assertEqual(await page.locator("#sal_currency").input_value(), "INR")
                self.assertEqual(await page.locator("#curr_sal").input_value(), "1600000")
                self.assertEqual(await page.locator("#exp_sal").input_value(), "1800000")
                self.assertEqual(await page.locator("#avail_days").input_value(), "0")
                await browser.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
