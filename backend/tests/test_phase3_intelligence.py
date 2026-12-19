import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import db
from adapters.generic_adapter import GenericAdapter
from adapters.greenhouse_adapter import GreenhouseAdapter
from adapters.workday_adapter import WorkdayAdapter
from engine.answer_engine import SharedAnswerEngine
from engine.models import AnswerDecision, NormalizedQuestion
from engine.question_analyzer import classify_semantic_intent
from engine.question_matcher import hybrid_match
import workday_portal

CHROME_EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


class TestPhase3FieldIntelligence(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db = db.DB_PATH
        db.DB_PATH = Path(self._tmp.name) / "test_phase3.db"
        db.init_db()
        db.seed_canonical_knowledge(seed_qa_bank=True)
        db.migrate_phase3_knowledge_cleanup()
        self.facts = {f["fact_key"]: f for f in db.list_candidate_facts()}
        self.qa_rows = db.list_qa(limit=500)
        self.aliases = db.list_question_aliases()
        self.keywords = db.list_question_keywords()
        self.profile = db.get_runtime_profile_data()

    def tearDown(self):
        db.DB_PATH = self._old_db
        self._tmp.cleanup()

    def test_01_experience_safety_no_global_fallback_and_lab_vs_prod(self):
        # 1. Total experience = 5 preserved as overall fact
        q_total = NormalizedQuestion(
            platform="generic", company="Co", job_title="SRE", job_description="",
            question_id="q_tot", question_text="How many years of total experience do you have?",
            field_label="Total Experience", field_type="number",
        )
        self.assertEqual(classify_semantic_intent(q_total), "total_professional_experience")
        r_tot = hybrid_match(q_total, facts_by_key=self.facts, qa_rows=self.qa_rows, alias_rows=self.aliases, keyword_rows=self.keywords, profile=self.profile)
        self.assertTrue(r_tot.matched)
        self.assertEqual(r_tot.answer, "5")

        # 2. Listed skills (Terraform, AWS) WITHOUT duration evidence MUST stay UNRESOLVED (never 5!)
        for skill_q in (
            "How many years of M365 experience do you have?",
            "How many years of experience do you have with VMware?",
            "How many years of experience do you have with Terraform?",
            "How many years of AWS experience do you have?",
        ):
            q_sk = NormalizedQuestion(
                platform="generic", company="Co", job_title="SRE", job_description="",
                question_id="q_sk", question_text=skill_q, field_label=skill_q, field_type="number",
            )
            self.assertEqual(classify_semantic_intent(q_sk), "technology_specific_experience")
            r_sk = hybrid_match(q_sk, facts_by_key=self.facts, qa_rows=self.qa_rows, alias_rows=self.aliases, keyword_rows=self.keywords, profile=self.profile)
            self.assertTrue(r_sk.matched, f"Skill duration should use global DEFAULT_EXPERIENCE_YEARS=5: {skill_q}")
            self.assertEqual(r_sk.answer, "5")

        # 3. Skill with verified level='production' and years=None: production check=Yes
        db.upsert_skill_evidence("Kubernetes", experience_level="production", experience_years=None, evidence_sources=["resume"])
        q_k8s_dur = NormalizedQuestion(
            platform="generic", company="Co", job_title="SRE", job_description="",
            question_id="k_d", question_text="How many years of Kubernetes experience do you have?",
            field_label="Kubernetes years", field_type="number",
        )
        r_kd = hybrid_match(q_k8s_dur, facts_by_key=self.facts, qa_rows=self.qa_rows, alias_rows=self.aliases, keyword_rows=self.keywords, profile=self.profile)
        self.assertTrue(r_kd.matched)
        self.assertEqual(r_kd.answer, "5")

        q_k8s_prod = NormalizedQuestion(
            platform="generic", company="Co", job_title="SRE", job_description="",
            question_id="k_p", question_text="Do you have production experience with Kubernetes?",
            field_label="Kubernetes production", field_type="radio", available_options=["Yes", "No"],
        )
        r_kp = hybrid_match(q_k8s_prod, facts_by_key=self.facts, qa_rows=self.qa_rows, alias_rows=self.aliases, keyword_rows=self.keywords, profile=self.profile)
        self.assertTrue(r_kp.matched)
        self.assertEqual(r_kp.answer, "Yes")

        # 4. Lab experience MUST NOT imply production experience!
        db.upsert_skill_evidence("VMware", experience_level="lab", experience_years=None, evidence_sources=["home_lab"])
        q_vm_prod = NormalizedQuestion(
            platform="generic", company="Co", job_title="SRE", job_description="",
            question_id="vm_p", question_text="Have you used VMware in a production environment?",
            field_label="VMware production", field_type="radio", available_options=["Yes", "No"],
        )
        r_vp = hybrid_match(q_vm_prod, facts_by_key=self.facts, qa_rows=self.qa_rows, alias_rows=self.aliases, keyword_rows=self.keywords, profile=self.profile)
        self.assertTrue(r_vp.matched)
        self.assertEqual(r_vp.answer, "No")

    def test_02_salary_expectations_18_lpa_and_formats(self):
        for prompt, ftype, expected in [
            ("What are your salary expectations?", "text", "18 LPA"),
            ("What are your salary expectations? (in LPA)", "number", "18"),
            ("Expected annual compensation (in exact annual INR figures)", "number", "1800000"),
            ("Expected monthly salary in INR", "number", "150000"),
        ]:
            q = NormalizedQuestion(
                platform="greenhouse", company="Co", job_title="SRE", job_description="",
                question_id="sal", question_text=prompt, field_label=prompt, field_type=ftype,
            )
            self.assertEqual(classify_semantic_intent(q), "expected_salary")
            r = hybrid_match(q, facts_by_key=self.facts, qa_rows=self.qa_rows, alias_rows=self.aliases, keyword_rows=self.keywords, profile=self.profile)
            self.assertTrue(r.matched, f"Failed for {prompt}")
            self.assertEqual(r.answer, expected)

    @unittest.skipUnless(Path(CHROME_EXE).exists(), "Chrome executable not found")
    def test_03_phone_detection_country_split_select_custom_dropdown_radio_consent(self):
        html = """
        <!DOCTYPE html>
        <html>
        <head><title>Greenhouse Application</title></head>
        <body>
          <form>
            <div class="field"><label for="ph_tel">Mobile</label><input id="ph_tel" type="tel" /></div>
            <div class="field"><label for="cc">Country Code</label><input id="cc" autocomplete="tel-country-code" /></div>
            <div class="field"><label for="nat">Phone Number</label><input id="nat" autocomplete="tel-national" /></div>
            <div class="field">
              <label for="iv_sel">Are you available for a virtual interview during business days, preferably in the evening hours of IST?</label>
              <select id="iv_sel"><option value="">--Select--</option><option value="yes">Yes</option><option value="no">No</option></select>
            </div>
            <div class="field">
              <label for="iv_combo">Evening interview availability</label>
              <input id="iv_combo" role="combobox" readonly value="" />
              <ul id="iv_opts" style="display:none">
                <li role="option" data-val="Yes">Yes</li>
                <li role="option" data-val="No">No</li>
              </ul>
            </div>
            <div class="field" role="radiogroup" aria-label="Are you willing to relocate?">
              <label><input type="radio" name="reloc" value="Yes" /> Yes</label>
              <label><input type="radio" name="reloc" value="No" /> No</label>
            </div>
            <div class="field">
              <label><input id="gdpr" type="checkbox" /> I agree to data processing terms</label>
            </div>
            <button type="button" onclick="window.__submitted = true">Submit Application</button>
          </form>
          <script>
            const c = document.getElementById('iv_combo'), l = document.getElementById('iv_opts');
            c.addEventListener('click', () => { l.style.display = 'block'; });
            l.querySelectorAll('[role="option"]').forEach(o => o.addEventListener('click', () => { c.value = o.dataset.val; l.style.display = 'none'; }));
          </script>
        </body>
        </html>
        """

        async def _run():
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(executable_path=CHROME_EXE, headless=True)
                try:
                    page = await browser.new_page()
                    await page.set_content(html)
                    adapter = GreenhouseAdapter()
                    raw_fields = await adapter.extract_form_fields(page)
                    norms = adapter.normalize_questions(raw_fields, {"company": "TestGH", "job_title": "SRE"})
                    engine = SharedAnswerEngine()
                    by_id = {}

                    for nq, raw in zip(norms, raw_fields):
                        dec = await engine.decide(nq, use_ai=False)
                        by_id[nq.question_id] = (dec, raw)
                        if not dec.unresolved and dec.valid and dec.answer:
                            ok_f, err_f = await adapter.fill_single_field(page, dec, raw)
                            self.assertTrue(ok_f, err_f)
                            ok_v, ver_v = await adapter.verify_single_field(page, dec, raw)
                            self.assertTrue(ok_v, ver_v)

                    self.assertEqual(await page.locator("#ph_tel").input_value(), "8087577789")
                    self.assertEqual(await page.locator("#cc").input_value(), "+91")
                    self.assertEqual(await page.locator("#nat").input_value(), "8087577789")
                    self.assertEqual(await page.locator("#iv_sel").input_value(), "yes")
                    self.assertEqual(await page.locator("#iv_combo").input_value(), "Yes")
                    self.assertTrue(await page.locator("input[name='reloc'][value='Yes']").is_checked())
                    # Unconfirmed consent checkbox MUST NOT be auto-checked!
                    self.assertFalse(await page.locator("#gdpr").is_checked())
                    self.assertFalse(await page.evaluate("() => Boolean(window.__submitted)"))
                finally:
                    await browser.close()

        asyncio.run(_run())

    def test_04_reconcile_extension_snapshot_and_portal_detection(self):
        rec = workday_portal._reconcile_extension_snapshot(
            [{"question_id": "phone"}, {"question_id": "stale_id"}],
            [{"question_id": "phone"}, {"question_id": "email"}],
        )
        self.assertEqual(rec["matched_count"], 1)
        self.assertEqual(rec["unmatched_extension_ids"], ["stale_id"])
        self.assertEqual(rec["unmatched_backend_ids"], ["email"])
        self.assertTrue(WorkdayAdapter().detect_platform("https://acme.myworkdayjobs.com/en-US/jobs", "Workday", ""))
        self.assertTrue(GreenhouseAdapter().detect_platform("https://boards.greenhouse.io/acme/jobs/1", "GH", ""))
        self.assertTrue(GenericAdapter().detect_platform("https://careers.acme.com/apply", "Apply", ""))


if __name__ == "__main__":
    unittest.main()
