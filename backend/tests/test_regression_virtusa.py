import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from adapters.hirist_adapter import HiristAdapter
from ai_chat_bridge import BridgeResult, validate_response_for_request
import db
from engine.answer_engine import SharedAnswerEngine
from engine.answer_validator import validate_ai_response
from engine.models import NormalizedQuestion
import workday_portal

CHROME_EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"

VIRTUSA_10Q_HTML = """
<!DOCTYPE html>
<html>
<head><title>Job Application Screening | Virtusa - Cloud Platform Engineer - Kubernetes/Terraform | hirist.com</title></head>
<body>
  <div>You are Applying to: Virtusa - Cloud Platform Engineer - Kubernetes/Terraform</div>
  <div>4-9 Yrs • Pune, Mumbai</div>
  <p>Before you submit your application, the recruiter wants to know you more.</p>

  <div class="q-block"><p>1. What is your current CTC in Lacs per annum?*</p><div><textarea placeholder="Write your answer here"></textarea><span>500 characters left</span></div></div>
  <div class="q-block"><p>2. What is your expected CTC in Lacs per annum?*</p><div><textarea placeholder="Write your answer here"></textarea><span>500 characters left</span></div></div>
  <div class="q-block">
    <p>3. What is your notice period?*</p>
    <ul>
      <li><label><input type="radio" name="notice_q3" value="Immediate"/> Immediate</label></li>
      <li><label><input type="radio" name="notice_q3" value="15 Days or less"/> 15 Days or less</label></li>
      <li><label><input type="radio" name="notice_q3" value="1 Month"/> 1 Month</label></li>
    </ul>
  </div>
  <div class="q-block"><p>4. What is your Last working Day (LWD)?*</p><div><textarea placeholder="Write your answer here"></textarea><span>500 characters left</span></div></div>
  <div class="q-block"><p>5. How many years of GCP experience do you currently have?*</p><div><input type="number"/></div></div>
  <div class="q-block"><p>6. How many years of AWS experience do you currently have?*</p><div><input type="number"/></div></div>
  <div class="q-block"><p>7. Please mention your preferred locations?*</p><div><textarea id="q7_loc" placeholder="Write your answer here"></textarea><span>500 characters left</span></div></div>
  <div class="q-block"><p>8. How many years of Terraform experience do you currently have?*</p><div><input type="number"/></div></div>
  <div class="q-block"><p>9. How many years of Linux experience do you currently have?*</p><div><input type="number"/></div></div>
  <div class="q-block"><p>10. What is your overall experience?*</p><div><textarea id="q10_exp" placeholder="Write your answer here"></textarea><span>500 characters left</span></div></div>

  <button type="button" onclick="window.__submitted = true">Submit Application</button>
  <button type="button" onclick="window.__cancelled = true">Cancel</button>
</body>
</html>
"""


class TestRegressionVirtusa10Q(unittest.TestCase):
    def setUp(self):
        self._orig_db_path = db.DB_PATH
        self._tmp_dir = tempfile.TemporaryDirectory()
        db.DB_PATH = Path(self._tmp_dir.name) / "test_qa.db"
        db.init_db()
        self.engine = SharedAnswerEngine()

    def tearDown(self):
        db.DB_PATH = self._orig_db_path
        self._tmp_dir.cleanup()

    def test_a_q3_notice_period_returns_immediate(self):
        q3 = NormalizedQuestion(
            platform="hirist",
            company="Virtusa",
            job_title="Cloud Platform Engineer - Kubernetes/Terraform",
            job_description="",
            question_id="q3",
            question_number=3,
            request_id="REQ-003",
            question_text="3. What is your notice period?*",
            field_label="3. What is your notice period?*",
            field_type="radio",
            available_options=["Immediate", "15 Days or less", "1 Month"],
        )
        dec = asyncio.run(self.engine.decide(q3, context=None, use_ai=False))
        self.assertEqual(dec.request_id, "REQ-003")
        self.assertEqual(dec.selected_option, "Immediate")

    def test_b_q7_preferred_locations(self):
        q7 = NormalizedQuestion(
            platform="hirist",
            company="Virtusa",
            job_title="Cloud Platform Engineer - Kubernetes/Terraform",
            job_description="",
            question_id="q7",
            question_number=7,
            request_id="REQ-007",
            question_text="7. Please mention your preferred locations?*",
            field_label="7. Please mention your preferred locations?*",
            field_type="textarea",
        )
        dec = asyncio.run(self.engine.decide(q7, context=None, use_ai=False))
        self.assertEqual(dec.request_id, "REQ-007")
        self.assertIn("Mumbai, Navi Mumbai, Thane and Pune", dec.answer)
        self.assertNotEqual(dec.answer, "Immediate")

    def test_c_q10_overall_experience_with_req_id(self):
        q10 = NormalizedQuestion(
            platform="hirist",
            company="Virtusa",
            job_title="Cloud Platform Engineer - Kubernetes/Terraform",
            job_description="Kubernetes, Terraform, AWS",
            question_id="q10",
            question_number=10,
            request_id="REQ-010",
            question_text="10. What is your overall experience?*",
            field_label="10. What is your overall experience?*",
            field_type="textarea",
        )
        import json, re

        async def _mock_q10_ai(context, prompt, **kwargs):
            fm = re.search(r'"field_id"\s*:\s*"([^"]+)"', prompt)
            fid = fm.group(1) if fm else "q10_exp"
            ev_match = re.search(r"\[(fact_total_experience_years|profile_total_experience_years|fact_[a-z0-9_]+|profile_[a-z0-9_]+)\]", prompt)
            ev_id = ev_match.group(1) if ev_match else "fact_total_experience_years"
            q10_json = json.dumps({
                "schema_version": "1.0",
                "request_id": "REQ-010",
                "status": "completed",
                "results": [{
                    "field_id": fid,
                    "decision": "ANSWER",
                    "answer_type": "textarea",
                    "answer_value": "I have 5 years of professional experience in Cloud and DevOps engineering, specializing in AWS infrastructure, Kubernetes, Terraform, CI/CD automation and cloud-native platforms.",
                    "confidence": 0.92,
                    "evidence": [ev_id],
                    "requires_review": False,
                    "reason": "Verified profile experience",
                }],
            })
            return BridgeResult(ok=True, text=q10_json, raw_text=q10_json, provider="chatgpt", request_id="REQ-010")

        with patch("engine.answer_engine.query_shared_ai", side_effect=_mock_q10_ai) as mock_ai:
            dec = asyncio.run(self.engine.decide(q10, context=object(), use_ai=True))
            self.assertEqual(mock_ai.call_args.kwargs.get("request_id"), "REQ-010")
        self.assertEqual(dec.request_id, "REQ-010")
        self.assertIn("5 years", dec.answer)

    def test_d_and_e_q7_and_q10_reject_q3_immediate_leakage(self):
        v1, _, _ = validate_ai_response("Immediate", "textarea", question_text="Please mention your preferred locations?", category="preferred_locations")
        self.assertFalse(v1)
        v2, _, _ = validate_ai_response("Immediate", "textarea", question_text="What is your overall experience?", category="overall_experience")
        self.assertFalse(v2)

        # Also verify mismatched request_id is rejected
        id_ok, _ = validate_response_for_request("REQ-003:: Immediate", "REQ-010")
        self.assertFalse(id_ok)

        q10 = NormalizedQuestion(
            platform="hirist",
            company="Virtusa",
            job_title="Cloud Platform Engineer",
            job_description="",
            question_id="q10",
            question_number=10,
            request_id="REQ-010",
            question_text="10. What is your overall experience?*",
            field_label="",
            field_type="textarea",
        )
        stale_reply = BridgeResult(ok=True, text="Immediate", provider="chatgpt", request_id="REQ-010")
        with patch("engine.answer_engine.query_shared_ai", new=AsyncMock(return_value=stale_reply)):
            dec = asyncio.run(self.engine.decide(q10, context=object(), use_ai=True))
        self.assertTrue(dec.unresolved)
        self.assertEqual(dec.answer, "")

    @unittest.skipUnless(Path(CHROME_EXE).exists(), "Chrome executable not found")
    def test_f_g_h_i_j_end_to_end_virtusa_10q_dom_and_monitor(self):
        async def _run():
            async with async_playwright() as p:
                browser = await p.chromium.launch(executable_path=CHROME_EXE, headless=True)
                page = await browser.new_page()
                await page.set_content(VIRTUSA_10Q_HTML)

                adapter = HiristAdapter()
                details = await adapter.extract_job_details(page)
                raw_fields = await adapter.extract_form_fields(page)
                questions = adapter.normalize_questions(raw_fields, details)
                raw_by_id = {f["question_id"]: f for f in raw_fields}

                # F: Verify 10 distinct questions and unique locators/data-autopilot-qid
                self.assertEqual(len(questions), 10)
                qids = [q.question_id for q in questions]
                self.assertEqual(len(set(qids)), 10)
                req_ids = [q.request_id for q in questions]
                self.assertEqual(req_ids, [f"REQ-{i:03d}" for i in range(1, 11)])

                # G: Empty textarea must NOT be marked verified
                dec_q10_dummy = asyncio.run(self.engine.decide(questions[9], context=None, use_ai=False)) if False else None
                empty_check_dec = type("D", (), {
                    "unresolved": False,
                    "answer": "I have 5 years...",
                    "selected_option": None,
                    "question_id": questions[9].question_id,
                    "target": questions[9].target,
                })()
                ver_empty_ok, _ = await adapter.verify_single_field(page, empty_check_dec, raw_by_id[questions[9].question_id])
                self.assertFalse(ver_empty_ok)

                # H, I, J: Run full sequential workday_portal.run_portal_autofill against this live page
                fake_context = type("Ctx", (), {"pages": [page]})()
                fake_browser = type("Brw", (), {"contexts": [fake_context]})()
                fake_pw_cm = type("PW", (), {
                    "__aenter__": AsyncMock(return_value=type("P", (), {"chromium": type("C", (), {"connect_over_cdp": AsyncMock(return_value=fake_browser)})()})()),
                    "__aexit__": AsyncMock(return_value=False),
                })()

                import json, re
                for sk in ("GCP", "AWS", "Terraform", "Linux"):
                    db.upsert_skill_evidence(sk, experience_level="production", experience_years=5, evidence_sources=["resume_verified"])

                async def _mock_q10_e2e(context, prompt, **kwargs):
                    req_id = kwargs.get("request_id", "REQ-010")
                    fm = re.search(r'"field_id"\s*:\s*"([^"]+)"', prompt)
                    fid = fm.group(1) if fm else "q10_exp"
                    ev_match = re.search(r"\[(fact_total_experience_years|profile_total_experience_years|fact_[a-z0-9_]+|profile_[a-z0-9_]+)\]", prompt)
                    ev_id = ev_match.group(1) if ev_match else "fact_total_experience_years"
                    q10_e2e_json = json.dumps({
                        "schema_version": "1.0",
                        "request_id": req_id,
                        "status": "completed",
                        "results": [{
                            "field_id": fid,
                            "decision": "ANSWER",
                            "answer_type": "textarea",
                            "answer_value": "I have 5 years of professional experience in Cloud and DevOps engineering, specializing in AWS infrastructure, Kubernetes, Terraform, CI/CD automation and cloud-native platforms.",
                            "confidence": 0.92,
                            "evidence": [ev_id],
                            "requires_review": False,
                            "reason": "Verified profile experience",
                        }],
                    })
                    return BridgeResult(ok=True, text=q10_e2e_json, raw_text=q10_e2e_json, provider="chatgpt", request_id=req_id)

                with patch("workday_portal.async_playwright", return_value=fake_pw_cm), \
                     patch("engine.answer_engine.query_shared_ai", side_effect=_mock_q10_e2e):
                    res = await workday_portal.run_portal_autofill(target_url="", use_chatgpt_fallback=True)

                # Verify all 10 fields completed & verified, 0 failed, 0 review
                self.assertEqual(res["questions_detected"], 10)
                self.assertEqual(res["filled_count"], 10)
                self.assertEqual(res["fields_completed"], 10)
                self.assertEqual(res["failed_count"], 0)
                self.assertEqual(res["review_count"], 0)

                # Verify Q7 and Q10 actual DOM textarea values
                q7_val = await page.locator("#q7_loc").input_value()
                self.assertIn("Mumbai, Navi Mumbai, Thane and Pune", q7_val)
                q10_val = await page.locator("#q10_exp").input_value()
                self.assertIn("5 years of professional experience", q10_val)

                # I: Activity Monitor reflects Q10 (NOT stuck on Q3 / Immediate / radio)
                st = res["state"]
                self.assertEqual(st["step"], "COMPLETED")
                self.assertEqual(st["current_question_number"], 10)
                self.assertEqual(st["request_id"], "REQ-010")
                self.assertIn("overall experience", st["current_question"].lower())
                self.assertNotEqual(st["generated_answer"], "Immediate")

                # J: Submit and Cancel never clicked
                self.assertFalse(await page.evaluate("() => Boolean(window.__submitted)"))
                self.assertFalse(await page.evaluate("() => Boolean(window.__cancelled)"))

                await browser.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
