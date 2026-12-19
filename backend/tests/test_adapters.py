import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from adapters import detect_best_adapter
from ai_chat_bridge import BridgeResult
from db import init_db
from engine.answer_engine import SharedAnswerEngine


class TestPlatformAdapters(unittest.TestCase):
    def setUp(self):
        init_db()
    def test_dynamic_detection_all_10_platforms(self):
        cases = [
            ("https://www.naukri.com/job-listings-123", "", "", "naukri"),
            ("https://tsys.wd1.myworkdayjobs.com/en-US/TSYS", "", "", "workday"),
            ("https://www.linkedin.com/jobs/view/12345", "", "", "linkedin"),
            ("https://smartapply.indeed.com/beta/indeedapply/form", "", "", "indeed"),
            ("https://www.hirist.com/job/1689370/screening", "", "", "hirist"),
            ("https://app.hireease.io/apply/123", "", "", "hireease"),
            ("https://www.instahyre.com/candidate/opportunities/", "", "", "instahire"),
            ("https://boards.greenhouse.io/company/jobs/123", "", "", "greenhouse"),
            ("https://jobs.lever.co/company/abc-123", "", "", "lever"),
            ("https://careers.example.com/apply", "Apply Now", "<form><input name='email'/></form>", "generic"),
        ]
        for url, title, dom, expected in cases:
            adapter = detect_best_adapter(url=url, title=title, dom_html=dom)
            self.assertEqual(adapter.platform_name, expected, f"Failed for {url}")

    def test_dom_signal_detection_when_hosted_on_custom_domain(self):
        adapter = detect_best_adapter(
            url="https://careers.customcompany.com/apply",
            title="Apply",
            dom_html='<div data-automation-id="legalNameSection_firstName"></div>',
        )
        self.assertEqual(adapter.platform_name, "workday")

    def test_hirist_full_5_question_pipeline(self):
        adapter = detect_best_adapter(url="https://www.hirist.com/job/1689370/screening")
        raw = [
            {
                "question_id": "hirist_field_0",
                "question_number": 2,
                "question_text": "2. What is your expected CTC in Lacs per annum?",
                "field_label": "2. What is your expected CTC in Lacs per annum?",
                "field_type": "textarea",
                "available_options": [],
            },
            {
                "question_id": "hirist_group_1",
                "question_number": 3,
                "question_text": "3. What is your notice period?",
                "field_label": "3. What is your notice period?",
                "field_type": "radio",
                "available_options": ["Immediate", "15 Days or less", "1 Months", "2 Months", "3 Months", "Serving Notice Period"],
            },
            {
                "question_id": "hirist_field_2",
                "question_number": 4,
                "question_text": "4. What is your Last working Day (LWD) if serving notice Period?",
                "field_label": "4. What is your Last working Day (LWD) if serving notice Period?",
                "field_type": "textarea",
                "available_options": [],
            },
            {
                "question_id": "hirist_field_3",
                "question_number": 9,
                "question_text": "9. How many years of experience do you have in Linux?",
                "field_label": "9. How many years of experience do you have in Linux?",
                "field_type": "number",
                "available_options": [],
            },
            {
                "question_id": "hirist_field_4",
                "question_number": 10,
                "question_text": "10. What is your overall experience?",
                "field_label": "10. What is your overall experience?",
                "field_type": "textarea",
                "available_options": [],
            },
        ]
        normalized = adapter.normalize_questions(
            raw,
            {"company": "Blink Health", "job_title": "Cloud Architect", "job_description": "AWS, Linux, Kubernetes"},
        )
        import json
        import db
        db.upsert_skill_evidence("Linux", experience_level="production", experience_years=5, evidence_sources=["resume_verified"])
        engine = SharedAnswerEngine()
        q5_json = json.dumps({
            "schema_version": "1.0",
            "request_id": "REQ-005",
            "status": "completed",
            "results": [{
                "field_id": "hirist_field_4",
                "decision": "ANSWER",
                "answer_type": "textarea",
                "answer_value": "I have 5 years of overall experience in Cloud and DevOps engineering, working with AWS infrastructure, Kubernetes, Terraform, CI/CD automation and cloud-native platforms.",
                "confidence": 0.92,
                "evidence": ["profile_total_experience_years"],
                "requires_review": False,
                "reason": "Verified profile total experience",
            }],
        })
        mock_ai = BridgeResult(
            ok=True,
            text=q5_json,
            raw_text=q5_json,
            provider="chatgpt",
            request_id="REQ-005",
        )
        with patch("engine.answer_engine.query_shared_ai", new=AsyncMock(return_value=mock_ai)):
            decisions = asyncio.run(engine.decide_batch(normalized, context=object(), use_ai=True))

        by_id = {d.question_id: d for d in decisions}
        self.assertEqual(by_id["hirist_field_0"].answer, "18 LPA")
        self.assertEqual(by_id["hirist_group_1"].selected_option, "Immediate")
        self.assertEqual(by_id["hirist_field_2"].answer, "10 December 2025")
        self.assertEqual(by_id["hirist_field_3"].answer, "5")
        self.assertIn("5 years", by_id["hirist_field_4"].answer)
        self.assertTrue(all(not d.unresolved for d in decisions))


if __name__ == "__main__":
    unittest.main()
