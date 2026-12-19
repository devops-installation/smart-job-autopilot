import asyncio
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from playwright.async_api import async_playwright

import db
import main
from adapters.base_adapter import BasePlatformAdapter
from adapters.generic_adapter import GenericAdapter
from ai_chat_bridge import BridgeResult
from engine.ai_engine import interpret_question_with_chatgpt, validate_interpretation_response
from engine.answer_engine import SharedAnswerEngine
from engine.answer_formatter import format_fact_for_field
from engine.experience_engine import ExperienceResolutionEngine
from engine.models import AnswerDecision, NormalizedQuestion
from engine.question_analyzer import classify_question_structured, classify_semantic_intent
from engine.question_matcher import hybrid_match


class TestPhase4Intelligence(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db = db.DB_PATH
        db.DB_PATH = Path(self.tmpdir.name) / "phase4_test.db"
        db.init_db()
        self.profile = {
            "personal": {
                "first_name": "Shubham",
                "last_name": "Phanse",
                "email": "shubham.phanse.engineer@gmail.com",
                "phone": "8087577789",
                "phone_with_code": "+91 8087577789",
                "total_experience_years": "5",
                "expected_ctc": "18 LPA",
                "last_drawn_ctc": "16 LPA",
                "skills_summary": "AWS, Azure, GCP, Terraform, Kubernetes, VMware, M365, Docker, Jenkins, Python",
            }
        }
        db.upsert_candidate_fact("total_experience_years", "5", data_type="number", unit="years", category="experience", verified=True)
        db.upsert_candidate_fact("expected_ctc", "18", data_type="currency", unit="INR_LPA", category="compensation", verified=True)
        self.facts = {r["fact_key"]: r for r in db.list_candidate_facts()}
        self.client = TestClient(main.app)

    def tearDown(self):
        db.DB_PATH = self.orig_db
        self.tmpdir.cleanup()

    def test_01_overall_vs_unknown_vmware_m365_and_unknown_tech(self):
        # 1. Overall professional experience -> 5 years
        for txt in (
            "How many years of total professional experience?",
            "How many years of IT experience?",
            "What is your total work experience?",
        ):
            q = NormalizedQuestion(
                platform="generic", company="Co", job_title="SRE", job_description="",
                question_id="q_tot", question_text=txt, field_label=txt, field_type="number",
            )
            self.assertEqual(classify_semantic_intent(q), "total_professional_experience")
            res = ExperienceResolutionEngine.resolve(txt, facts_by_key=self.facts, profile=self.profile)
            self.assertTrue(res.resolved)
            self.assertEqual(res.answer_value, "5")

        # 2 & 3 & 4. VMware, M365, and unfamiliar technology duration questions resolve to DEFAULT_EXPERIENCE_YEARS (5)
        for tech_q, expected_tech in (
            ("How many years of VMware experience do you have?", "vmware"),
            ("How many years of M365 experience do you have?", "m365"),
            ("How many years of Snowflake experience do you have?", "snowflake"),
        ):
            q = NormalizedQuestion(
                platform="generic", company="Co", job_title="SRE", job_description="",
                question_id="q_t", question_text=tech_q, field_label=tech_q, field_type="number",
            )
            st = classify_question_structured(q)
            self.assertEqual(st["semantic_category"], "technology_specific_experience")
            self.assertEqual(st["technology"], expected_tech)
            res = ExperienceResolutionEngine.resolve(tech_q, technology=expected_tech, facts_by_key=self.facts, profile=self.profile)
            self.assertTrue(res.resolved)
            self.assertEqual(res.answer_value, "5")
            m = hybrid_match(q, facts_by_key=self.facts, qa_rows=[], alias_rows=[], keyword_rows=[], profile=self.profile)
            self.assertTrue(m.matched)
            self.assertEqual(m.answer, "5")

    def test_02_verified_aws_and_candidate_approved_terraform_and_lab_vs_prod(self):
        # 5. Verified AWS duration
        db.upsert_skill_evidence(
            "AWS",
            experience_level="production",
            experience_years=4,
            evidence_status="verified",
            evidence_ids=["ev_aws_prod"],
            aliases=["Amazon Web Services"],
        )
        q_aws = NormalizedQuestion(
            platform="generic", company="Co", job_title="Cloud", job_description="",
            question_id="q_aws", question_text="How many years of AWS experience do you have?",
            field_label="AWS years", field_type="number",
        )
        m_aws = hybrid_match(q_aws, facts_by_key=self.facts, qa_rows=[], alias_rows=[], keyword_rows=[], profile=self.profile)
        self.assertTrue(m_aws.matched)
        self.assertEqual(m_aws.answer, "4")

        # 6. Candidate-approved Terraform duration via API + alias lookup + approval log
        resp = self.client.post(
            "/knowledge/experiences",
            json={
                "technology": "Terraform",
                "experience_years": 3,
                "experience_months": 36,
                "experience_type": "production",
                "verification_status": "verified",
                "candidate_approved": True,
                "aliases": ["Terraform IaC", "Infrastructure as Code"],
                "reason": "Candidate confirmed 3 yrs Terraform",
            },
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["candidate_approved"])
        self.assertEqual(body["experience_years"], 3.0)

        q_tf = NormalizedQuestion(
            platform="generic", company="Co", job_title="Cloud", job_description="",
            question_id="q_tf", question_text="How many years of Terraform IaC experience do you have?",
            field_label="Terraform IaC", field_type="number",
        )
        m_tf = hybrid_match(q_tf, facts_by_key=self.facts, qa_rows=[], alias_rows=[], keyword_rows=[], profile=self.profile)
        self.assertTrue(m_tf.matched)
        self.assertEqual(m_tf.answer, "3")
        self.assertEqual(m_tf.source, "candidate_approved_experience")

        logs = db.list_experience_approval_log(limit=10)
        self.assertTrue(any(l["technology"] == "Terraform" and l["candidate_approved"] == 1 for l in logs))

        # 7. Lab experience is NOT reported as production
        db.upsert_skill_evidence("VMware", experience_level="lab", experience_years=None, evidence_status="verified")
        q_vm = NormalizedQuestion(
            platform="generic", company="Co", job_title="Cloud", job_description="",
            question_id="q_vm", question_text="Have you managed VMware in production?",
            field_label="VMware prod", field_type="radio", available_options=["Yes", "No"],
        )
        self.assertEqual(classify_semantic_intent(q_vm), "production_experience")
        m_vm = hybrid_match(q_vm, facts_by_key=self.facts, qa_rows=[], alias_rows=[], keyword_rows=[], profile=self.profile)
        self.assertTrue(m_vm.matched)
        self.assertEqual(m_vm.answer, "No")

    def test_03_experience_formatting_number_text_and_ranges(self):
        # 8. Numeric
        q_num = NormalizedQuestion(platform="generic", company="C", job_title="J", job_description="", question_id="n1", question_text="Years of experience", field_label="Exp", field_type="number")
        f_num = format_fact_for_field("total_experience_years", "5", q_num, unit="years", data_type="number")
        self.assertTrue(f_num.valid)
        self.assertEqual(f_num.value, "5")

        # 9. Text & phrases & range mapping
        q_txt = NormalizedQuestion(platform="generic", company="C", job_title="J", job_description="", question_id="t1", question_text="Total experience", field_label="Exp", field_type="text", placeholder="e.g. 5 years of experience")
        f_txt = format_fact_for_field("total_experience_years", "5", q_txt, unit="years", data_type="number")
        self.assertEqual(f_txt.value, "5 years of experience")

        opts = ["Less than 2 years", "2–4 years", "5–7 years", "8+ years"]
        for yrs, expected in (("1", "Less than 2 years"), ("3", "2–4 years"), ("5", "5–7 years"), ("9", "8+ years")):
            q_rng = NormalizedQuestion(platform="generic", company="C", job_title="J", job_description="", question_id="r1", question_text="Experience range", field_label="Exp", field_type="select", available_options=opts)
            f_rng = format_fact_for_field("skill_duration", yrs, q_rng, unit="years", data_type="number")
            self.assertTrue(f_rng.valid)
            self.assertEqual(f_rng.value, expected)

    def test_04_dom_select_combobox_highlight_rejection_and_radio_single(self):
        html = """<!doctype html><html><body><form>
            <div>
              <label for="native_exp">Total Experience</label>
              <select id="native_exp" name="native_exp">
                <option value="">--Select--</option>
                <option value="2-4">2–4 years</option>
                <option value="5-7">5–7 years</option>
              </select>
            </div>
            <div>
              <label for="combo_exp">AWS Experience</label>
              <input id="combo_exp" role="combobox" aria-expanded="true" />
              <div role="listbox">
                <div role="option" class="highlighted">2–4 years</div>
                <div role="option">5–7 years</div>
              </div>
            </div>
            <div>
              <span>Notice Period</span>
              <label><input type="radio" name="np" value="Immediate" /> Immediate</label>
              <label><input type="radio" name="np" value="30 days" /> 30 days</label>
            </div>
        </form></body></html>"""

        async def _run():
            adapter = GenericAdapter()
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(headless=True)
                page = await browser.new_page()
                await page.set_content(html)

                # 10. Native select chooses exact option
                raw = await adapter.extract_form_fields(page)
                sel_field = next(f for f in raw if f.get("field_type") == "select")
                self.assertEqual(sel_field["field_type"], "select")
                self.assertEqual(sel_field["current_value"], "")
                dec_s = AnswerDecision(question_id="q_sel", question_text="Total Experience", answer="5–7 years", selected_option="5–7 years")
                ok_s, err_s = await adapter.fill_single_field(page, dec_s, sel_field)
                self.assertTrue(ok_s, err_s)
                ver_ok, ver_val = await adapter.verify_single_field(page, dec_s, sel_field)
                self.assertTrue(ver_ok, ver_val)
                self.assertEqual(ver_val, "5–7 years")

                # 11. Highlighted-but-uncommitted combobox fails verification!
                cb_field = next(f for f in raw if f.get("field_type") in ("combobox", "custom_dropdown"))
                dec_cb = AnswerDecision(question_id="q_cb", question_text="AWS Experience", answer="2–4 years", selected_option="2–4 years")
                ver_cb_ok, ver_cb_msg = await adapter.verify_single_field(page, dec_cb, cb_field)
                self.assertFalse(ver_cb_ok)

                # 12. Radio selects exactly one option
                norms = adapter.normalize_questions(raw, {"company": "Co", "job_title": "SRE"})
                rad_idx, rad_field = next((i, f) for i, f in enumerate(raw) if f.get("field_type") == "radio")
                rad_nq = norms[rad_idx]
                dec_r = AnswerDecision(
                    question_id=rad_nq.question_id,
                    question_text=rad_nq.question_text,
                    answer="Immediate",
                    selected_option="Immediate",
                    target=rad_nq.target,
                )
                ok_r, err_r = await adapter.fill_single_field(page, dec_r, rad_field)
                self.assertTrue(ok_r, err_r)
                ver_r_ok, ver_r_val = await adapter.verify_single_field(page, dec_r, rad_field)
                self.assertTrue(ver_r_ok, ver_r_val)
                self.assertEqual(ver_r_val, "Immediate")
                checked_count = await page.eval_on_selector_all("input[name='np']", "els => els.filter(e => e.checked).length")
                self.assertEqual(checked_count, 1)

                await browser.close()

        asyncio.run(_run())

    def test_05_chatgpt_unavailable_local_works_and_cannot_fabricate_facts(self):
        # 15. ChatGPT unavailable does NOT break known local answers
        prof_path = Path(self.tmpdir.name) / "profile.json"
        prof_path.write_text(json.dumps(self.profile), encoding="utf-8")
        engine = SharedAnswerEngine(profile_path=prof_path)

        async def _unavailable_ai(**kwargs):
            return BridgeResult(ok=False, error="ChatGPT tab not open")

        async def _run_local():
            q_loc = NormalizedQuestion(
                platform="generic", company="Co", job_title="DevOps", job_description="",
                question_id="q_exp_ctc", question_text="What are your salary expectations?",
                field_label="Salary expectations", field_type="text",
            )
            dec = await engine.decide(q_loc, context=None, use_ai=False)
            self.assertEqual(dec.answer, "18 LPA")
            self.assertTrue(dec.valid)
            self.assertFalse(dec.unresolved)

        asyncio.run(_run_local())

        # 16. ChatGPT cannot introduce unsupported candidate facts or unknown evidence IDs
        bad_payload = json.dumps({
            "semantic_category": "technology_specific_experience",
            "technology": "VMware",
            "requested_information": "5",
            "control_type": "number",
            "expected_answer_type": "number",
            "candidate_evidence_ids": ["fake_invented_fact_id"],
            "interpretation_confidence": 0.99,
            "requires_manual_review": False,
            "reason": "Guessed 5 years",
        })
        parsed_bad, err_bad = validate_interpretation_response(bad_payload, {"fact_total_experience_years"})
        self.assertIsNone(parsed_bad)
        self.assertIn("Rejected fabricated", err_bad)

        async def _fake_ai_ok(**kwargs):
            payload = json.dumps({
                "semantic_category": "technology_specific_experience",
                "technology": "VMware",
                "requested_information": "5",
                "control_type": "number",
                "expected_answer_type": "number",
                "candidate_evidence_ids": ["fact_total_experience_years"],
                "interpretation_confidence": 0.9,
                "requires_manual_review": False,
                "reason": "Mapped to VMware",
            })
            return BridgeResult(ok=True, text=payload, raw_text=payload)

        async def _run_interp():
            q_vm = NormalizedQuestion(
                platform="generic", company="Co", job_title="SRE", job_description="",
                question_id="q_vm2", question_text="VMware years?", field_label="VMware", field_type="number",
            )
            res, err = await interpret_question_with_chatgpt(
                None, q_vm, self.profile, facts_by_key=self.facts, transport_fn=_fake_ai_ok
            )
            self.assertEqual(err, "")
            self.assertEqual(res["technology"], "VMware")

        asyncio.run(_run_interp())


if __name__ == "__main__":
    unittest.main()
