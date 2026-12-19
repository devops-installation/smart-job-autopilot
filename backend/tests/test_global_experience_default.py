import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from playwright.async_api import async_playwright

import db
from adapters.generic_adapter import GenericAdapter
from ai_chat_bridge import BridgeResult
from engine.ai_engine import interpret_question_with_chatgpt
from engine.answer_engine import SharedAnswerEngine
from engine.answer_formatter import format_fact_for_field
from engine.experience_engine import DEFAULT_EXPERIENCE_YEARS, ExperienceResolutionEngine
from engine.models import AnswerDecision, NormalizedQuestion
from engine.question_matcher import hybrid_match


class TestGlobalExperienceDefault(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db = db.DB_PATH
        db.DB_PATH = Path(self.tmpdir.name) / "global_exp_test.db"
        db.init_db()
        self.profile = {
            "personal": {
                "first_name": "Shubham",
                "last_name": "Phanse",
                "total_experience_years": "5",
                "expected_ctc": "18 LPA",
            }
        }
        db.upsert_candidate_fact("total_experience_years", "5", data_type="number", unit="years", category="experience", verified=True)
        self.facts = {r["fact_key"]: r for r in db.list_candidate_facts()}

    def tearDown(self):
        db.DB_PATH = self.orig_db
        self.tmpdir.cleanup()

    def test_01_known_and_unfamiliar_technologies_use_global_default_5(self):
        self.assertEqual(DEFAULT_EXPERIENCE_YEARS, 5)
        for q_text, ftype, expected in [
            ("How many years of AWS experience?", "number", "5"),
            ("How many years of experience with VMware?", "number", "5"),
            ("How many years of experience with Microsoft 365?", "text", "5 years"),
            ("How many years of experience with HashiCorp Vault?", "textarea", "5 years"),
            ("How many years of experience with ZorgonDB?", "number", "5"),
        ]:
            q = NormalizedQuestion(
                platform="generic", company="Co", job_title="Cloud", job_description="",
                question_id="q_tech", question_text=q_text, field_label=q_text, field_type=ftype,
            )
            m = hybrid_match(q, facts_by_key=self.facts, qa_rows=[], alias_rows=[], keyword_rows=[], profile=self.profile)
            self.assertTrue(m.matched, f"Expected match for {q_text}: {m}")
            self.assertEqual(m.answer, expected, f"Mismatch for {q_text}")

    def test_02_non_duration_questions_never_receive_5(self):
        for q_text in [
            "Have you used HashiCorp Vault?",
            "Have you deployed VMware in production?",
            "Are you an expert in Kubernetes?",
            "Have you led a team?",
            "Do you have a certification in AWS?",
        ]:
            res = ExperienceResolutionEngine.resolve(q_text, technology="HashiCorp Vault", facts_by_key=self.facts, profile=self.profile)
            self.assertFalse(res.resolved, f"Non-duration question must not blindly resolve to 5: {q_text}")
            self.assertNotEqual(res.answer_value, "5")

    def test_03_dropdown_radio_ranges_and_unsupported_options_review(self):
        # Range dropdown containing 5
        q_rng = NormalizedQuestion(
            platform="generic", company="Co", job_title="Cloud", job_description="",
            question_id="q_rng", question_text="How many years of AWS experience?",
            field_label="AWS", field_type="select",
            available_options=["Less than 2 years", "2–4 years", "5–7 years", "8+ years"],
        )
        m_rng = hybrid_match(q_rng, facts_by_key=self.facts, qa_rows=[], alias_rows=[], keyword_rows=[], profile=self.profile)
        self.assertTrue(m_rng.matched)
        self.assertEqual(m_rng.answer, "5–7 years")

        # Radio group exact/range match
        q_rad = NormalizedQuestion(
            platform="generic", company="Co", job_title="Cloud", job_description="",
            question_id="q_rad", question_text="How many years of experience with Microsoft 365?",
            field_label="M365", field_type="radio",
            available_options=["1-2 years", "4-6 years", "7+ years"],
        )
        m_rad = hybrid_match(q_rad, facts_by_key=self.facts, qa_rows=[], alias_rows=[], keyword_rows=[], profile=self.profile)
        self.assertTrue(m_rad.matched)
        self.assertEqual(m_rad.answer, "4-6 years")

        # Unsupported options -> must NOT select wrong value; returns incompatible_format for REVIEW
        q_bad = NormalizedQuestion(
            platform="generic", company="Co", job_title="Cloud", job_description="",
            question_id="q_bad", question_text="How many years of Terraform experience?",
            field_label="Terraform", field_type="select",
            available_options=["0-1 years", "1-2 years"],
        )
        m_bad = hybrid_match(q_bad, facts_by_key=self.facts, qa_rows=[], alias_rows=[], keyword_rows=[], profile=self.profile)
        self.assertFalse(m_bad.matched)
        self.assertEqual(m_bad.status, "incompatible_format")

    def test_04_dom_controls_and_operation_without_and_with_chatgpt(self):
        prof_path = Path(self.tmpdir.name) / "profile.json"
        prof_path.write_text(json.dumps(self.profile), encoding="utf-8")
        engine = SharedAnswerEngine(profile_path=prof_path)

        # Operation without ChatGPT
        async def _no_ai():
            q = NormalizedQuestion(
                platform="generic", company="Co", job_title="Cloud", job_description="",
                question_id="q_v", question_text="How many years of experience with HashiCorp Vault?",
                field_label="Vault", field_type="number",
            )
            dec = await engine.decide(q, context=None, use_ai=False)
            self.assertTrue(dec.valid)
            self.assertFalse(dec.unresolved)
            self.assertEqual(dec.answer, "5")

        asyncio.run(_no_ai())

        # Dynamic interpretation with ChatGPT (structured JSON)
        async def _fake_ai(**kwargs):
            payload = json.dumps({
                "semantic_category": "technology_specific_experience",
                "technology_detected": "HashiCorp Vault",
                "requested_information": "experience_duration",
                "answer_type": "number",
                "proposed_default_value": "5",
                "available_options": [],
                "interpretation_confidence": 0.93,
                "candidate_evidence_ids": ["fact_total_experience_years"],
                "requires_manual_review": False,
                "reason": "Question requests experience duration for HashiCorp Vault",
            })
            return BridgeResult(ok=True, text=payload, raw_text=payload)

        async def _with_ai():
            q = NormalizedQuestion(
                platform="generic", company="Co", job_title="Cloud", job_description="",
                question_id="q_ai", question_text="Duration working with HashiCorp Vault?",
                field_label="Vault", field_type="number",
            )
            res, err = await interpret_question_with_chatgpt(None, q, self.profile, facts_by_key=self.facts, transport_fn=_fake_ai)
            self.assertEqual(err, "")
            self.assertEqual(res["technology_detected"], "HashiCorp Vault")
            self.assertEqual(res["proposed_default_value"], "5")

        asyncio.run(_with_ai())


if __name__ == "__main__":
    unittest.main()
