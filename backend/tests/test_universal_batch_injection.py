import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from playwright.async_api import async_playwright

import db
from adapters.generic_adapter import GenericAdapter
from ai_chat_bridge import BridgeResult
from engine.answer_engine import SharedAnswerEngine
from engine.models import AnswerDecision, NormalizedQuestion


class TestUniversalBatchAndTextareaInjection(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db = db.DB_PATH
        db.DB_PATH = Path(self.tmpdir.name) / "batch_test.db"
        db.init_db()
        self.profile = {
            "personal": {
                "first_name": "Shubham",
                "last_name": "Phanse",
                "notice_period_days": "0",
                "immediate_joiner": "Yes",
                "total_experience_years": "5",
                "expected_ctc": "18 LPA",
            }
        }
        self.prof_path = Path(self.tmpdir.name) / "profile.json"
        self.prof_path.write_text(json.dumps(self.profile), encoding="utf-8")

    def tearDown(self):
        db.DB_PATH = self.orig_db
        self.tmpdir.cleanup()

    def test_01_aviato_opaque_id_label_extraction_single_batch_and_textarea_verify(self):
        gcp_q = (
            "A developer wants to give a Compute Engine VM access to a Cloud Storage bucket. "
            "They suggest creating a service account key and putting the JSON file on the VM. "
            "Is this a good approach? If not, what is the secure way to do this, and why is it better?"
        )
        html = f"""<!doctype html><html><head><title>Aviato - GCP Security Engineer</title></head><body><form>
          <div class="field-wrapper">
            <label for="np_weeks">Notice Period (weeks)</label>
            <input id="np_weeks" name="np_weeks" type="number" required />
          </div>
          <div class="field-wrapper">
            <label for="tot_exp">Total Years of Experience (Overall)</label>
            <input id="tot_exp" name="tot_exp" type="number" required />
          </div>
          <div class="field-wrapper">
            <label for="spfzeux119bcm5w7askm5jnx">{gcp_q}</label>
            <textarea id="spfzeux119bcm5w7askm5jnx" name="spfzeux119bcm5w7askm5jnx" required></textarea>
          </div>
          <div class="field-wrapper">
            <textarea id="x9z8y7w6v5u4t3s2r1q0" name="x9z8y7w6v5u4t3s2r1q0"></textarea>
          </div>
        </form></body></html>"""

        ai_calls = []

        async def _fake_ai(context, prompt, **kwargs):
            ai_calls.append(prompt)
            req_id = kwargs.get("request_id", "REQ-BATCH-001")
            # Ensure opaque ID was NOT sent as the question, and the missing-label field was NOT sent
            self.assertIn("Compute Engine VM access to a Cloud Storage bucket", prompt)
            self.assertNotIn("x9z8y7w6v5u4t3s2r1q0", prompt)
            payload = json.dumps({
                "schema_version": "1.0",
                "request_id": req_id,
                "status": "completed",
                "results": [{
                    "field_id": "spfzeux119bcm5w7askm5jnx",
                    "decision": "ANSWER",
                    "answer_type": "textarea",
                    "answer_value": "No, storing a service account JSON key on the VM creates a long-lived credential risk. Attach a dedicated IAM service account with least-privilege bucket permissions and use Application Default Credentials via the metadata server.",
                    "confidence": 0.99,
                    "evidence": ["technical_knowledge"],
                    "requires_review": False,
                    "reason": "GCP security best practice",
                }],
            })
            return BridgeResult(ok=True, text=payload, raw_text=payload, provider="chatgpt", request_id=req_id)

        async def _run():
            adapter = GenericAdapter()
            engine = SharedAnswerEngine(profile_path=self.prof_path)
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(headless=True)
                page = await browser.new_page()
                await page.set_content(html)

                raw = await adapter.extract_form_fields(page)
                norms = adapter.normalize_questions(raw, {"company": "Aviato", "job_title": "GCP Security Engineer"})
                raw_by_id = {f["question_id"]: f for f in raw}

                with patch("engine.ai_engine.query_shared_ai", side_effect=_fake_ai):
                    decisions = await engine.decide_batch(norms, context=object(), use_ai=True)

                # Exactly ONE batch AI call for the 1 unresolved technical question!
                self.assertEqual(len(ai_calls), 1)
                self.assertEqual(engine.last_batch_stats["ai_batch_requests"], 1)
                self.assertEqual(engine.last_batch_stats["locally_resolved"], 2)
                self.assertEqual(engine.last_batch_stats["sent_to_ai"], 1)
                self.assertEqual(engine.last_batch_stats["ai_answered"], 1)

                by_id = {d.question_id: d for d in decisions}
                # Missing label + opaque ID must be UNRESOLVED
                self.assertTrue(by_id["x9z8y7w6v5u4t3s2r1q0"].unresolved)
                self.assertEqual(by_id["x9z8y7w6v5u4t3s2r1q0"].source, "unresolved_no_label")

                # Fill & verify all 3 valid fields into their exact original DOM controls
                for qid in ("np_weeks", "tot_exp", "spfzeux119bcm5w7askm5jnx"):
                    dec = by_id[qid]
                    self.assertFalse(dec.unresolved, dec)
                    ok_f, err_f = await adapter.fill_single_field(page, dec, raw_by_id[qid])
                    self.assertTrue(ok_f, err_f)
                    ok_v, ver_v = await adapter.verify_single_field(page, dec, raw_by_id[qid])
                    self.assertTrue(ok_v, ver_v)

                self.assertIn("IAM service account", await page.locator("#spfzeux119bcm5w7askm5jnx").input_value())
                self.assertEqual(await page.locator("#tot_exp").input_value(), "5")
                await browser.close()

        asyncio.run(_run())

    def test_02_multiple_technical_questions_one_batch_out_of_order_mapping(self):
        q1 = NormalizedQuestion(platform="generic", company="Co", job_title="SRE", job_description="", question_id="tq_1", question_text="Explain Kubernetes readiness vs liveness probes.", field_label="Q1", field_type="textarea", question_number=1)
        q2 = NormalizedQuestion(platform="generic", company="Co", job_title="SRE", job_description="", question_id="tq_2", question_text="Explain Terraform state locking.", field_label="Q2", field_type="textarea", question_number=2)

        ai_calls = []

        async def _fake_ai(context, prompt, **kwargs):
            ai_calls.append(prompt)
            req_id = kwargs.get("request_id", "REQ-BATCH-001")
            # Intentionally return tq_2 BEFORE tq_1!
            payload = json.dumps({
                "schema_version": "1.0",
                "request_id": req_id,
                "status": "completed",
                "results": [
                    {"field_id": "tq_2", "decision": "ANSWER", "answer_type": "textarea", "answer_value": "Terraform state locking prevents concurrent writes using a backend lock such as DynamoDB or GCS.", "confidence": 0.96, "evidence": ["technical_knowledge"], "requires_review": False, "reason": "State lock"},
                    {"field_id": "tq_1", "decision": "ANSWER", "answer_type": "textarea", "answer_value": "Liveness restarts unhealthy containers while readiness removes pods from Service endpoints until ready.", "confidence": 0.97, "evidence": ["technical_knowledge"], "requires_review": False, "reason": "Probes"},
                ],
            })
            return BridgeResult(ok=True, text=payload, raw_text=payload, provider="chatgpt", request_id=req_id)

        async def _run():
            engine = SharedAnswerEngine(profile_path=self.prof_path)
            with patch("engine.ai_engine.query_shared_ai", side_effect=_fake_ai):
                decs = await engine.decide_batch([q1, q2], context=object(), use_ai=True)
            self.assertEqual(len(ai_calls), 1)
            self.assertIn("Liveness restarts", decs[0].answer)
            self.assertIn("state locking", decs[1].answer)

        asyncio.run(_run())

    def test_03_rejects_unknown_duplicate_incomplete_and_timeout_gracefully(self):
        q1 = NormalizedQuestion(platform="generic", company="Co", job_title="SRE", job_description="", question_id="tq_1", question_text="Explain Docker layers.", field_label="Q1", field_type="textarea", question_number=1)
        q2 = NormalizedQuestion(platform="generic", company="Co", job_title="SRE", job_description="", question_id="tq_2", question_text="Explain Helm charts.", field_label="Q2", field_type="textarea", question_number=2)
        q_local = NormalizedQuestion(platform="generic", company="Co", job_title="SRE", job_description="", question_id="q_exp", question_text="Total Years of Experience (Overall)", field_label="Total Exp", field_type="number", question_number=3)

        engine = SharedAnswerEngine(profile_path=self.prof_path)

        for bad_results in (
            # Unknown field_id
            [{"field_id": "unknown_id", "decision": "ANSWER", "answer_type": "textarea", "answer_value": "x", "confidence": 0.9, "evidence": ["technical_knowledge"], "requires_review": False, "reason": "r"}],
            # Duplicate field_id
            [
                {"field_id": "tq_1", "decision": "ANSWER", "answer_type": "textarea", "answer_value": "x", "confidence": 0.9, "evidence": ["technical_knowledge"], "requires_review": False, "reason": "r"},
                {"field_id": "tq_1", "decision": "ANSWER", "answer_type": "textarea", "answer_value": "y", "confidence": 0.9, "evidence": ["technical_knowledge"], "requires_review": False, "reason": "r"},
            ],
            # Incomplete response (missing tq_2)
            [{"field_id": "tq_1", "decision": "ANSWER", "answer_type": "textarea", "answer_value": "x", "confidence": 0.9, "evidence": ["technical_knowledge"], "requires_review": False, "reason": "r"}],
        ):
            async def _fake_bad(context, prompt, **kwargs):
                req_id = kwargs.get("request_id", "REQ-BATCH-001")
                payload = json.dumps({"schema_version": "1.0", "request_id": req_id, "status": "completed", "results": bad_results})
                return BridgeResult(ok=True, text=payload, raw_text=payload, provider="chatgpt", request_id=req_id)

            async def _run_bad():
                with patch("engine.ai_engine.query_shared_ai", side_effect=_fake_bad):
                    decs = await engine.decide_batch([q1, q2, q_local], context=object(), use_ai=True)
                self.assertTrue(decs[0].unresolved)
                self.assertEqual(decs[0].verification_status, "REVIEW")
                self.assertTrue(decs[1].unresolved)
                # Local field STILL succeeds!
                self.assertFalse(decs[2].unresolved)
                self.assertEqual(decs[2].answer, "5")

            asyncio.run(_run_bad())

        # Timeout case
        async def _fake_timeout(context, prompt, **kwargs):
            return BridgeResult(ok=False, text="", error="Timed out waiting for ChatGPT")

        async def _run_to():
            with patch("engine.ai_engine.query_shared_ai", side_effect=_fake_timeout):
                decs = await engine.decide_batch([q1, q_local], context=object(), use_ai=True)
            self.assertTrue(decs[0].unresolved)
            self.assertIn("Timed out", decs[0].error_message)
            self.assertFalse(decs[1].unresolved)
            self.assertEqual(decs[1].answer, "5")

        asyncio.run(_run_to())


if __name__ == "__main__":
    unittest.main()
