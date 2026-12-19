import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ai_chat_bridge import BridgeResult, clean_ai_response
import db
from db import init_db, list_qa, save_qa
from engine.ai_engine import build_chat_turn_prompt, build_question_context
from engine.answer_engine import SharedAnswerEngine
from engine.answer_validator import validate_answer
from engine.models import NormalizedQuestion
from engine.question_analyzer import analyze_question


class TestSharedEngine(unittest.TestCase):
    def setUp(self):
        init_db()
        self.engine = SharedAnswerEngine()

    def test_q2_expected_ctc(self):
        q2 = NormalizedQuestion(
            platform="hirist",
            company="Blink Health",
            job_title="Cloud Architect",
            job_description="AWS Cloud",
            question_id="q2",
            question_number=2,
            question_text="What is your expected CTC in Lacs per annum?",
            field_label="What is your expected CTC in Lacs per annum?",
            field_type="textarea",
        )
        self.assertEqual(analyze_question(q2), "ctc_expected")
        dec = asyncio.run(self.engine.decide(q2, context=None, use_ai=False))
        self.assertEqual(dec.answer, "18 LPA")
        self.assertFalse(dec.unresolved)
        self.assertEqual(dec.answer_source, "profile_verified")

    def test_q3_notice_period_prefers_immediate(self):
        q3 = NormalizedQuestion(
            platform="hirist",
            company="Oracle",
            job_title="Forward Deployed Engineer",
            job_description="",
            question_id="q3",
            question_number=3,
            question_text="What is your notice period?",
            field_label="What is your notice period?",
            field_type="radio",
            available_options=[
                "Immediate",
                "15 Days or less",
                "1 Months",
                "2 Months",
                "3 Months",
                "Serving Notice Period",
            ],
        )
        self.assertEqual(analyze_question(q3), "notice_period")
        dec = asyncio.run(self.engine.decide(q3, context=None, use_ai=False))
        self.assertEqual(dec.selected_option, "Immediate")
        self.assertTrue(dec.valid)

    def test_q4_last_working_day_not_confused_with_notice_period(self):
        q4 = NormalizedQuestion(
            platform="hirist",
            company="Blink Health",
            job_title="Cloud Architect",
            job_description="",
            question_id="q4",
            question_number=4,
            question_text="What is your Last working Day (LWD) if serving notice Period?",
            field_label="What is your Last working Day (LWD) if serving notice Period?",
            field_type="textarea",
        )
        self.assertEqual(analyze_question(q4), "last_working_day")
        dec = asyncio.run(self.engine.decide(q4, context=None, use_ai=False))
        self.assertEqual(dec.answer, "10 December 2025")
        self.assertFalse(dec.unresolved)

    def test_q9_linux_experience(self):
        q9 = NormalizedQuestion(
            platform="hirist",
            company="Blink Health",
            job_title="Cloud Architect",
            job_description="",
            question_id="q9",
            question_number=9,
            question_text="How many years of experience do you have in Linux?",
            field_label="How many years of experience do you have in Linux?",
            field_type="number",
        )
        self.assertEqual(analyze_question(q9), "skill_experience")
        db.upsert_skill_evidence("Linux", experience_level="production", experience_years=5, evidence_sources=["resume_verified"])
        dec = asyncio.run(self.engine.decide(q9, context=None, use_ai=False))
        self.assertEqual(dec.answer, "5")
        self.assertTrue(dec.valid)

    def test_q10_overall_experience_uses_ai_and_populates_textarea(self):
        q10 = NormalizedQuestion(
            platform="hirist",
            company="Blink Health",
            job_title="Cloud Architect",
            job_description="AWS, Kubernetes, Terraform",
            question_id="q10",
            question_number=10,
            question_text="What is your overall experience?",
            field_label="What is your overall experience?",
            field_type="textarea",
        )
        self.assertEqual(analyze_question(q10), "overall_experience")
        import json
        mock_json = json.dumps({
            "schema_version": "1.0",
            "request_id": "REQ-010",
            "status": "completed",
            "results": [{
                "field_id": "q10",
                "decision": "ANSWER",
                "answer_type": "textarea",
                "answer_value": "I have 5 years of overall experience in Cloud and DevOps engineering, working with AWS infrastructure, Kubernetes, Terraform, CI/CD automation and cloud-native platforms.",
                "confidence": 0.92,
                "evidence": ["profile_total_experience_years"],
                "requires_review": False,
                "reason": "Verified profile total experience",
            }],
        })
        mock_reply = BridgeResult(
            ok=True,
            text=mock_json,
            raw_text=mock_json,
            provider="chatgpt",
            request_id="REQ-010",
        )
        with patch("engine.answer_engine.query_shared_ai", new=AsyncMock(return_value=mock_reply)):
            dec = asyncio.run(self.engine.decide(q10, context=object(), use_ai=True))
        self.assertFalse(dec.unresolved)
        self.assertNotEqual(dec.source, "needs_manual_input")
        self.assertEqual(dec.answer_source, "ai_generated")
        self.assertIn("5 years", dec.answer)

    def test_clean_ai_response_strips_conversational_prefix(self):
        raw = 'Sure, here is your answer: "I have 5 years of Cloud & DevOps experience."'
        self.assertEqual(clean_ai_response(raw, single_line=False), "I have 5 years of Cloud & DevOps experience.")

    def test_validator_rejects_blind_yes_and_unresolved(self):
        q = NormalizedQuestion(
            platform="hirist",
            company="Test",
            job_title="DevOps",
            job_description="",
            question_id="q2",
            question_text="What is your expected CTC in Lacs per annum?",
            field_label="",
            field_type="textarea",
        )
        valid, cleaned, _ = validate_answer(q, "Yes")
        self.assertFalse(valid)
        self.assertEqual(cleaned, "")

        valid2, _, _ = validate_answer(q, "UNRESOLVED")
        self.assertFalse(valid2)

    def test_sqlite_distinguishes_ai_generated_vs_user_approved(self):
        save_qa("Test AI Q", "AI Val", "chatgpt", answer_source="ai_generated", category="custom_screening")
        save_qa("Test User Q", "User Val", "user_approved", answer_source="user_approved", category="custom_screening")
        items = list_qa(limit=20)
        sources = {it["original_question"]: it["answer_source"] for it in items}
        self.assertEqual(sources.get("Test AI Q"), "ai_generated")
        self.assertEqual(sources.get("Test User Q"), "user_approved")
        from db import delete_qa
        for it in items:
            if it["original_question"] in ("Test AI Q", "Test User Q"):
                delete_qa(it["id"])

    def test_missing_profile_fields_skip_without_invented_fallbacks(self):
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            old_db = db.DB_PATH
            db.DB_PATH = Path(tmp) / "empty_profile_test.db"
            db.init_db()
            try:
                empty_prof = Path(tmp) / "empty_profile.json"
                empty_prof.write_text(json.dumps({"personal": {"first_name": "Test"}}), encoding="utf-8")
                eng = SharedAnswerEngine(profile_path=empty_prof)

                for qid, qtxt, ftype, opts in [
                    ("q_ctc_cur", "What is your current CTC?", "short_text", []),
                    ("q_ctc_exp", "What is your expected CTC?", "short_text", []),
                    ("q_lwd", "What is your Last Working Day (LWD)?", "short_text", []),
                    ("q_np", "What is your notice period?", "radio", ["Immediate", "30 days"]),
                    ("q_exp", "What is your total years of experience?", "number", []),
                    ("q_k8s", "How many years of experience do you have in Kubernetes?", "number", []),
                ]:
                    q = NormalizedQuestion(
                        platform="naukri",
                        company="TestCo",
                        job_title="Cloud Engineer",
                        job_description="Cloud",
                        question_id=qid,
                        question_text=qtxt,
                        field_label=qtxt,
                        field_type=ftype,
                        available_options=opts,
                    )
                    dec = asyncio.run(eng.decide(q, context=None, use_ai=False))
                    self.assertTrue(dec.unresolved, f"Expected skip/unresolved for missing profile on {qid}, got {dec}")
                    self.assertEqual(dec.answer, "")

                prompt_ctx = build_question_context(
                    NormalizedQuestion(
                        platform="generic",
                        company="Co",
                        job_title="Role",
                        job_description="JD",
                        question_id="q1",
                        question_text="What is your expected CTC?",
                        field_label="Expected CTC",
                        field_type="short_text",
                    ),
                    {"personal": {}},
                )
                turn_prompt = build_chat_turn_prompt(
                    {"field_id": "t1", "type": "short_text", "question": "What is your LWD?", "options": []},
                    {"personal": {}},
                    {"company": "Co", "job_title": "Role", "location": "Pune"},
                    "R_001_abc",
                )
                for forbidden in ("10 December 2025", "16 LPA", "22 LPA", "Immediate (0 days)", "Shubham Dilipkumar Phanse"):
                    self.assertNotIn(forbidden, prompt_ctx)
                    self.assertNotIn(forbidden, turn_prompt)
            finally:
                db.DB_PATH = old_db


if __name__ == "__main__":
    unittest.main()
