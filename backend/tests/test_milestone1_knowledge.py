import asyncio
from datetime import date
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import db
import main
from adapters.generic_adapter import GenericAdapter
from engine.answer_engine import SharedAnswerEngine
from engine.answer_formatter import compute_age_years, format_fact_for_field
from engine.models import NormalizedQuestion
from engine.question_matcher import hybrid_match

CHROME_EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


class TestMilestone1KnowledgeEngine(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db_path = db.DB_PATH
        self._old_main_db_path = main.DB_PATH
        db.DB_PATH = Path(self._tmp.name) / "test_milestone1.db"
        main.DB_PATH = db.DB_PATH
        db.init_db()
        db.seed_canonical_knowledge(seed_qa_bank=True)
        self.facts = {f["fact_key"]: f for f in db.list_candidate_facts()}
        self.qa_rows = db.list_qa(limit=500)
        self.aliases = db.list_question_aliases()
        self.keywords = db.list_question_keywords()
        self.profile = db.get_runtime_profile_data()

    def tearDown(self):
        db.DB_PATH = self._old_db_path
        main.DB_PATH = self._old_main_db_path
        self._tmp.cleanup()

    def _match(self, **kwargs):
        ref = kwargs.pop("reference_date", date(2026, 12, 15))
        kwargs.setdefault("platform", "generic")
        kwargs.setdefault("company", "TestCorp")
        kwargs.setdefault("job_title", "DevOps Engineer")
        kwargs.setdefault("job_description", "")
        q = NormalizedQuestion(**kwargs)
        return hybrid_match(
            q,
            facts_by_key=self.facts,
            qa_rows=self.qa_rows,
            alias_rows=self.aliases,
            keyword_rows=self.keywords,
            profile=self.profile,
            confidence_threshold=0.72,
            reference_date=ref,
        )

    def test_01_salary_format_conversions_and_foreign_currency_rejection(self):
        # Numeric-only input -> 16
        r_num = self._match(question_id="q1", question_text="What is your current CTC in Lacs?", field_label="Current CTC", field_type="number")
        self.assertTrue(r_num.matched)
        self.assertEqual(r_num.answer, "16")

        # Text input -> 16 LPA
        r_txt = self._match(question_id="q2", question_text="What is your current CTC?", field_label="Current CTC", field_type="text")
        self.assertTrue(r_txt.matched)
        self.assertEqual(r_txt.answer, "16 LPA")

        # Exact annual INR -> 1600000
        r_ann = self._match(question_id="q3", question_text="Current CTC (exact annual INR in figures)", field_label="Annual CTC", field_type="number")
        self.assertTrue(r_ann.matched)
        self.assertEqual(r_ann.answer, "1600000")

        # Monthly salary -> 150000 for 18 LPA
        r_mon = self._match(question_id="q4", question_text="Expected monthly salary in INR", field_label="Monthly Expected Salary", field_type="number")
        self.assertTrue(r_mon.matched)
        self.assertEqual(r_mon.answer, "150000")

        # Foreign currency explicitly requested -> must reject
        r_usd = self._match(question_id="q5", question_text="What is your expected annual salary in USD ($)?", field_label="Expected Salary USD", field_type="number")
        self.assertFalse(r_usd.matched)
        self.assertEqual(r_usd.status, "incompatible_format")

    def test_02_last_working_day_phrasings_and_date_formats(self):
        for phrasing in [
            "What is your last working day?",
            "What is your LWD?",
            "When did you leave your previous employer?",
            "Please provide your relieving date.",
        ]:
            r_text = self._match(question_id="lwd_txt", question_text=phrasing, field_label=phrasing, field_type="text")
            self.assertTrue(r_text.matched, f"Failed text match for: {phrasing}")
            self.assertEqual(r_text.answer, "10 December 2025")

        r_iso = self._match(question_id="lwd_iso", question_text="Last working day", field_label="LWD", field_type="date")
        self.assertTrue(r_iso.matched)
        self.assertEqual(r_iso.answer, "2025-12-10")

        r_dmy = self._match(question_id="lwd_dmy", question_text="Relieving date", field_label="Relieving date", placeholder="DD/MM/YYYY", field_type="text")
        self.assertTrue(r_dmy.matched)
        self.assertEqual(r_dmy.answer, "10/12/2025")

    def test_03_specific_skill_vs_overall_experience_separation(self):
        db.upsert_skill_evidence("Kubernetes", experience_level="production", experience_years=3, evidence_sources=["resume_verified"])
        r_k8s = self._match(question_id="k8s", question_text="How many years of Kubernetes experience do you have?", field_label="Kubernetes Experience", field_type="number")
        self.assertTrue(r_k8s.matched)
        self.assertNotEqual(r_k8s.canonical_fact_key, "total_experience_years")

        # Global experience default applies 5 to duration questions, but NOT to non-duration questions
        r_qc = self._match(question_id="qc", question_text="How many years of Quantum Computing experience do you have?", field_label="Quantum Computing", field_type="number")
        self.assertTrue(r_qc.matched)
        self.assertEqual(r_qc.answer, "5")

    def test_04_do_not_invent_unsupported_answers(self):
        r_mig = self._match(
            question_id="az_mig",
            question_text="Do you have Azure migration experience?",
            field_label="Azure migration experience",
            field_type="radio",
            available_options=["Yes", "No"],
        )
        self.assertFalse(r_mig.matched)
        self.assertEqual(r_mig.answer, "")

    def test_05_dob_formats_date_parts_and_dynamic_age(self):
        r_iso = self._match(question_id="dob_iso", question_text="What is your date of birth?", field_label="Date of Birth", field_type="date")
        self.assertTrue(r_iso.matched)
        self.assertEqual(r_iso.answer, "1994-01-08")

        r_dmy = self._match(question_id="dob_dmy", question_text="Date of birth", field_label="DOB", placeholder="DD/MM/YYYY", field_type="text")
        self.assertTrue(r_dmy.matched)
        self.assertEqual(r_dmy.answer, "08/01/1994")

        r_day = self._match(question_id="dob_d", question_text="Day", field_label="Day", nearby_context="Date of Birth", field_type="select", available_options=["1", "8", "15"])
        self.assertTrue(r_day.matched)
        self.assertEqual(r_day.answer, "8")

        r_mon = self._match(question_id="dob_m", question_text="Month", field_label="Month", nearby_context="Date of Birth", field_type="select", available_options=["January", "February"])
        self.assertTrue(r_mon.matched)
        self.assertEqual(r_mon.answer, "January")

        r_yr = self._match(question_id="dob_y", question_text="Year", field_label="Year", nearby_context="Date of Birth", field_type="number")
        self.assertTrue(r_yr.matched)
        self.assertEqual(r_yr.answer, "1994")

        self.assertEqual(compute_age_years("1994-01-08", reference_date=date(2026, 12, 15)), 32)
        self.assertEqual(compute_age_years("1994-01-08", reference_date=date(2025, 6, 1)), 31)
        r_age = self._match(question_id="age_q", question_text="What is your current age in years?", field_label="Age", field_type="number", reference_date=date(2026, 12, 15))
        self.assertTrue(r_age.matched)
        self.assertEqual(r_age.answer, "32")

    def test_06_employment_status_employer_and_designation(self):
        r_emp_yn = self._match(question_id="emp_yn", question_text="Are you currently employed?", field_label="Currently employed", field_type="radio", available_options=["Yes", "No"])
        self.assertTrue(r_emp_yn.matched)
        self.assertEqual(r_emp_yn.answer, "No")

        r_emp_st = self._match(question_id="emp_st", question_text="What is your current employment status?", field_label="Employment status", field_type="text")
        self.assertTrue(r_emp_st.matched)
        self.assertEqual(r_emp_st.answer, "Not employed")

        r_co = self._match(question_id="co", question_text="What was your last employer?", field_label="Last employer", field_type="text")
        self.assertTrue(r_co.matched)
        self.assertEqual(r_co.answer, "WhiteOak Capital Asset Management Limited")

        r_des = self._match(question_id="des", question_text="What was your last designation?", field_label="Last designation", field_type="text")
        self.assertTrue(r_des.matched)
        self.assertEqual(r_des.answer, "Cloud Engineer - Assistant Manager")

    def test_07_checkbox_safety_requires_explicit_verified_evidence(self):
        fmt_false = format_fact_for_field(
            "require_sponsorship",
            "No",
            NormalizedQuestion(platform="generic", company="", job_title="", job_description="", question_id="cb1", question_text="I require visa sponsorship", field_label="Require sponsorship", field_type="checkbox"),
            data_type="boolean",
        )
        self.assertTrue(fmt_false.valid)
        self.assertEqual(fmt_false.value, "")

        fmt_locs = format_fact_for_field(
            "preferred_locations",
            "Mumbai, Navi Mumbai, Thane, Pune, Remote",
            NormalizedQuestion(
                platform="generic",
                company="",
                job_title="",
                job_description="",
                question_id="cb2",
                question_text="Preferred Locations",
                field_label="Preferred Locations",
                field_type="checkbox",
                available_options=["Mumbai", "Delhi", "Pune", "Chennai"],
            ),
        )
        self.assertTrue(fmt_locs.valid)
        self.assertEqual(fmt_locs.value, "Mumbai, Pune")

    def test_08_conflict_detection_and_ai_non_authoritative(self):
        # Insert an unverified/conflicting fact without resolve_conflict -> conflict_flag=1
        # Resolve any seeded QA conflict first so expected_ctc starts clean, then trigger a candidate_fact conflict
        db.upsert_candidate_fact("expected_ctc", "18", data_type="currency", unit="INR_LPA", source="manual", resolve_conflict=True)
        res_fact = db.upsert_candidate_fact("expected_ctc", "20", data_type="currency", unit="INR_LPA", source="ai_generated", resolve_conflict=False)
        self.assertEqual(res_fact.get("conflict_status"), "review_conflict")
        self.facts = {f["fact_key"]: f for f in db.list_candidate_facts()}
        r_conf = self._match(question_id="ctc_c", question_text="What is your expected CTC?", field_label="Expected CTC", field_type="text")
        self.assertFalse(r_conf.matched)
        self.assertEqual(r_conf.status, "conflict")

        # Resolve conflict manually back to 18 LPA -> succeeds cleanly
        db.upsert_candidate_fact("expected_ctc", "18", data_type="currency", unit="INR_LPA", source="manual", resolve_conflict=True)
        self.facts = {f["fact_key"]: f for f in db.list_candidate_facts()}
        r_ok = self._match(question_id="ctc_ok", question_text="What is your expected CTC?", field_label="Expected CTC", field_type="text")
        self.assertTrue(r_ok.matched)
        self.assertEqual(r_ok.answer, "18 LPA")

    def test_09_ambiguity_and_opaque_id_rejected(self):
        for prompt in ("CTC?", "Date", "CA_38556"):
            r = self._match(question_id="amb", question_text=prompt, field_label=prompt, field_type="text")
            self.assertFalse(r.matched, f"Expected ambiguity/no-match for '{prompt}'")
            self.assertEqual(r.answer, "")

    def test_10_knowledge_api_endpoints_and_db_preservation(self):
        # Existing applied job remains untouched through migration
        before_apps = len(db.list_applications(limit=100)["items"])
        db.log_job(title="Cloud Engineer", company="Existing Co", location="Mumbai", url="https://example.com/1", portal="Naukri", status="APPLIED", sync_sheet=False)
        db.seed_canonical_knowledge(seed_qa_bank=True)
        self.assertEqual(len(db.list_applications(limit=100)["items"]), before_apps + 1)

        client = TestClient(main.app)
        facts_res = client.get("/knowledge/facts").json()
        self.assertGreaterEqual(len(facts_res["items"]), 10)
        up_res = client.post("/knowledge/facts", json={"fact_key": "custom_notice", "fact_value": "Immediate", "data_type": "text", "category": "availability"}).json()
        self.assertEqual(up_res["fact_value"], "Immediate")
        fmt_res = client.get("/knowledge/formats").json()
        self.assertGreaterEqual(len(fmt_res["answer_formats"]), 5)

    def test_11_no_hardcoded_fallback_on_empty_profile(self):
        empty_db = Path(self._tmp.name) / "empty_isolated.db"
        prev_db = db.DB_PATH
        db.DB_PATH = empty_db
        try:
            db.init_db()
            empty_profile = Path(self._tmp.name) / "empty_profile.json"
            empty_profile.write_text(json.dumps({"personal": {}, "exclude_title_keywords": []}), encoding="utf-8")
            engine = SharedAnswerEngine(profile_path=empty_profile)
            q = NormalizedQuestion(platform="generic", company="", job_title="", job_description="", question_id="q_dob", question_text="What is your date of birth?", field_label="Date of birth", field_type="date", required=True)
            dec = asyncio.run(engine.decide(q, use_ai=False))
            self.assertFalse(dec.valid)
            self.assertEqual(dec.answer, "")
        finally:
            db.DB_PATH = prev_db

    @unittest.skipUnless(Path(CHROME_EXE).exists(), "Chrome executable not found")
    def test_12_playwright_date_picker_custom_dropdown_and_field_logging(self):
        html = """
        <!DOCTYPE html>
        <html>
        <head><title>Portal Milestone 1 Controls</title></head>
        <body>
          <form>
            <div class="q-block"><label for="dob_in">Date of Birth</label><input id="dob_in" type="date" /></div>
            <div class="q-block"><label for="ctc_in">Expected CTC in Lacs</label><input id="ctc_in" type="number" /></div>
            <div class="q-block">
              <label for="emp_combo">Current Employment Status</label>
              <input id="emp_combo" role="combobox" readonly value="" />
              <ul id="emp_opts" style="display:none">
                <li role="option" data-val="Employed">Employed</li>
                <li role="option" data-val="Not employed">Not employed</li>
              </ul>
            </div>
          </form>
          <script>
            const combo = document.getElementById('emp_combo');
            const list = document.getElementById('emp_opts');
            combo.addEventListener('click', () => { list.style.display = 'block'; });
            list.querySelectorAll('[role="option"]').forEach(opt => {
              opt.addEventListener('click', () => {
                combo.value = opt.dataset.val;
                list.style.display = 'none';
              });
            });
          </script>
        </body>
        </html>
        """

        async def _run():
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(executable_path=CHROME_EXE, headless=True)
                page = await browser.new_page()
                await page.set_content(html)

                adapter = GenericAdapter()
                raw_fields = await adapter.extract_form_fields(page)
                norms = adapter.normalize_questions(raw_fields, {"company": "TestCorp", "job_title": "DevOps Engineer"})

                for nq, raw in zip(norms, raw_fields):
                    m = hybrid_match(
                        nq,
                        facts_by_key=self.facts,
                        qa_rows=self.qa_rows,
                        alias_rows=self.aliases,
                        keyword_rows=self.keywords,
                        profile=self.profile,
                    )
                    self.assertTrue(m.matched, f"Expected match for {nq.question_text}, got {m.status}: {m.reason}")
                    from engine.models import AnswerDecision
                    dec = AnswerDecision(
                        question_id=nq.question_id,
                        question_text=nq.question_text,
                        answer=m.answer,
                        canonical_fact_key=m.canonical_fact_key,
                        applied_format=m.applied_format,
                        source=m.source,
                        answer_source=m.source,
                        confidence=m.confidence,
                        valid=True,
                        target=raw.get("selector_metadata"),
                    )
                    ok_fill, err = await adapter.fill_single_field(page, dec, raw)
                    self.assertTrue(ok_fill, err)
                    ok_ver, ver_val = await adapter.verify_single_field(page, dec, raw)
                    self.assertTrue(ok_ver, ver_val)
                    db.record_application_field_result(
                        original_question=nq.question_text,
                        answer_value=dec.answer,
                        dom_readback_value=ver_val,
                        canonical_fact_key=dec.canonical_fact_key,
                        field_type=nq.field_type,
                        applied_format=dec.applied_format,
                        answer_source=dec.answer_source,
                        verification_status="verified",
                        confidence=dec.confidence,
                        portal="generic",
                        company="TestCorp",
                    )

                self.assertEqual(await page.locator("#dob_in").input_value(), "1994-01-08")
                self.assertEqual(await page.locator("#ctc_in").input_value(), "18")
                self.assertEqual(await page.locator("#emp_combo").input_value(), "Not employed")
                logged = db.list_application_field_results(limit=10)
                self.assertEqual(len(logged), 3)
                await browser.close()

        asyncio.run(_run())

    def test_13_skill_personal_import_email_distinction_and_location_conflict(self):
        # Seed newer verified city/current_location first
        db.upsert_candidate_fact("city", "Thane", data_type="text", category="location", source="manual", resolve_conflict=True)
        db.upsert_candidate_fact("current_location", "Titwala, Kalyan, Thane", data_type="text", category="location", source="manual", resolve_conflict=True)

        skill_profile = Path(r"c:\Users\opcode\Downloads\AI_Job_Requirement\candidate-profile\profile.json")
        if not skill_profile.exists():
            self.skipTest("Skill profile.json not present on disk")

        res = db.import_personal_profile_from_skill(skill_profile)
        self.assertGreaterEqual(len(res["imported"]), 20)
        conflict_keys = {c["fact_key"] for c in res["conflicts"]}
        self.assertIn("city", conflict_keys)
        self.assertIn("current_location", conflict_keys)

        # Latest verified location preserved while flagged
        city_fact = db.get_candidate_fact("city")
        self.assertEqual(city_fact["fact_value"], "Thane")
        self.assertEqual(city_fact["conflict_status"], "review_conflict")

        # Active personal email vs former work email distinction
        self.assertEqual(db.get_candidate_fact("primary_email")["fact_value"], "shubham.phanse.engineer@gmail.com")
        self.assertEqual(db.get_candidate_fact("alt_email")["fact_value"], "phanases@gmail.com")
        self.assertEqual(db.get_candidate_fact("former_work_email")["fact_value"], "shubham.phanse@whiteoakinvestors.com")

        self.facts = {f["fact_key"]: f for f in db.list_candidate_facts()}
        r_email = self._match(question_id="em", question_text="What is your email address?", field_label="Email", field_type="text")
        self.assertTrue(r_email.matched)
        self.assertEqual(r_email.answer, "shubham.phanse.engineer@gmail.com")

    def test_14_sensitive_statutory_ids_excluded_and_needs_candidate_input(self):
        for bad_key in ("pan", "aadhaar", "epfo_uan"):
            with self.assertRaises(ValueError):
                db.upsert_candidate_fact(bad_key, "ABCDE1234F", source="manual")

        engine = SharedAnswerEngine()
        for qtxt in ("Please enter your PAN number", "Aadhaar Number", "EPFO UAN"):
            q = NormalizedQuestion(platform="generic", company="TestCo", job_title="Cloud", job_description="", question_id="sens", question_text=qtxt, field_label=qtxt, field_type="text", required=True)
            dec = asyncio.run(engine.decide(q, use_ai=True))
            self.assertFalse(dec.valid)
            self.assertTrue(dec.unresolved)
            self.assertEqual(dec.answer, "")
            self.assertEqual(dec.verification_status, "NEEDS_CANDIDATE_INPUT")
            self.assertFalse(dec.ai_requested)

        db.record_application_field_result(original_question="PAN Card Number", answer_value="ABCDE1234F", verification_status="NEEDS_CANDIDATE_INPUT")
        logged = db.list_application_field_results(limit=5)
        self.assertEqual(logged[0]["answer_value"], "[REDACTED_SENSITIVE_ID]")


if __name__ == "__main__":
    unittest.main()
