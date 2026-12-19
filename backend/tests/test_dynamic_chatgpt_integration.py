import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from playwright.async_api import async_playwright

import db
from adapters.generic_adapter import GenericAdapter
from adapters.greenhouse_adapter import GreenhouseAdapter
from ai_chat_bridge import BridgeResult
from engine.answer_engine import SharedAnswerEngine


class TestDynamicChatGPTIntegration(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db = db.DB_PATH
        db.DB_PATH = Path(self.tmpdir.name) / "dyn_ai_test.db"
        db.init_db()
        self.profile = {
            "personal": {
                "first_name": "Shubham",
                "last_name": "Phanse",
                "total_experience_years": "5",
                "expected_ctc": "18 LPA",
            }
        }
        self.prof_path = Path(self.tmpdir.name) / "profile.json"
        self.prof_path.write_text(json.dumps(self.profile), encoding="utf-8")

    def tearDown(self):
        db.DB_PATH = self.orig_db
        self.tmpdir.cleanup()

    def test_a_to_h_dynamic_questions_different_answers_and_react_select_readback(self):
        html = """<!doctype html><html><head><title>Dynamic Portal</title></head><body><form>
          <div class="field-wrapper">
            <label for="f_gcp">How would you secure a Compute Engine VM accessing a private Cloud Storage bucket?</label>
            <textarea id="f_gcp" required></textarea>
          </div>
          <div class="field-wrapper">
            <label for="f_k8s">A Kubernetes pod is stuck in CrashLoopBackOff with OOMKilled. How do you troubleshoot it?</label>
            <textarea id="f_k8s" required></textarea>
          </div>
          <div class="field-wrapper">
            <label for="f_beh">Tell us about a time you resolved a high-severity production incident under pressure.</label>
            <textarea id="f_beh" required></textarea>
          </div>
          <div class="field-wrapper">
            <label for="f_exp">Total Years of Experience</label>
            <input id="f_exp" type="number" required />
          </div>
          <div class="field-wrapper">
            <label for="f_sal">Expected CTC</label>
            <input id="f_sal" type="text" required />
          </div>
          <div class="field-wrapper select__control">
            <label for="f_dyn_dd">Preferred Deployment Region</label>
            <div class="select__single-value" id="dd_display"></div>
            <input id="f_dyn_dd" role="combobox" aria-expanded="false" />
            <div id="dd_opts" style="display:none;" role="listbox">
              <div role="option" class="opt">ap-south-1 (Mumbai)</div>
              <div role="option" class="opt">us-east-1 (Virginia)</div>
            </div>
          </div>
          <div class="field-wrapper">
            <label for="q9k8m2n4p7x1z3w5">Explain the difference between symmetric and asymmetric encryption.</label>
            <textarea id="q9k8m2n4p7x1z3w5" required></textarea>
          </div>
        </form>
        <script>
          const inp = document.getElementById('f_dyn_dd');
          const menu = document.getElementById('dd_opts');
          const disp = document.getElementById('dd_display');
          inp.addEventListener('click', () => { menu.style.display = 'block'; });
          document.querySelectorAll('.opt').forEach(o => {
            o.addEventListener('click', () => {
              disp.innerText = o.innerText;
              inp.value = ''; // React-Select clears input.value after selection!
              menu.style.display = 'none';
            });
          });
        </script></body></html>"""

        captured_prompts = []

        async def _dynamic_ai(context, prompt, **kwargs):
            captured_prompts.append(prompt)
            req_id = kwargs.get("request_id", "REQ-BATCH-001")
            import re
            m = re.search(r"Target Fields JSON:\s*(\[.*?\])\n\nReturn ONLY", prompt, re.S)
            specs = json.loads(m.group(1))
            results = []
            for sp in specs:
                fid = sp["field_id"]
                qtxt = sp["question"].lower()
                if "cloud storage" in qtxt:
                    ans = "Attach a dedicated IAM service account with least-privilege storage roles and ADC."
                elif "crashloopbackoff" in qtxt:
                    ans = "Check pod events, container memory limits, and previous logs via kubectl logs --previous."
                elif "incident" in qtxt:
                    ans = "Coordinated root-cause triage, rolled back the faulty release, and added automated alerts."
                elif "encryption" in qtxt:
                    ans = "Symmetric uses one shared key; asymmetric uses a public/private key pair."
                elif sp["answer_type"] == "combobox":
                    ans = "ap-south-1 (Mumbai)"
                else:
                    ans = "Dynamic response"
                results.append({
                    "field_id": fid,
                    "decision": "ANSWER",
                    "answer_type": sp["answer_type"],
                    "answer_value": ans,
                    "confidence": 0.96,
                    "evidence": ["technical_knowledge"],
                    "requires_review": False,
                    "reason": "Dynamic interpretation",
                })
            payload = json.dumps({"schema_version": "1.0", "request_id": req_id, "status": "completed", "results": results})
            return BridgeResult(ok=True, text=payload, raw_text=payload, provider="chatgpt", request_id=req_id)

        async def _run():
            adapter = GreenhouseAdapter()
            engine = SharedAnswerEngine(profile_path=self.prof_path)
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(headless=True)
                page = await browser.new_page()
                await page.set_content(html)

                raw = await adapter.extract_form_fields(page)
                norms = adapter.normalize_questions(raw, {"company": "AnyCorp", "job_title": "Cloud Engineer"})
                raw_by_id = {f["question_id"]: f for f in raw}

                with patch("engine.ai_engine.query_shared_ai", side_effect=_dynamic_ai):
                    decs = await engine.decide_batch(norms, context=object(), use_ai=True)

                # Local fields (f_exp, f_sal) resolved without AI; remaining 5 batched in 1 request
                self.assertEqual(len(captured_prompts), 1)
                self.assertEqual(engine.last_batch_stats["locally_resolved"], 2)
                self.assertEqual(engine.last_batch_stats["sent_to_ai"], 5)
                self.assertIn("Dynamic Request JSON", captured_prompts[0])

                by_id = {d.question_id: d for d in decs}
                for qid in by_id:
                    dec = by_id[qid]
                    self.assertFalse(dec.unresolved, dec)
                    ok_f, err_f = await adapter.fill_single_field(page, dec, raw_by_id[qid])
                    self.assertTrue(ok_f, err_f)
                    ok_v, ver_v = await adapter.verify_single_field(page, dec, raw_by_id[qid])
                    self.assertTrue(ok_v, ver_v)

                self.assertEqual(await page.locator("#f_exp").input_value(), "5")
                self.assertEqual(await page.locator("#f_sal").input_value(), "18 LPA")
                self.assertIn("IAM service account", await page.locator("#f_gcp").input_value())
                self.assertIn("kubectl logs --previous", await page.locator("#f_k8s").input_value())
                self.assertIn("rolled back", await page.locator("#f_beh").input_value())
                self.assertIn("public/private key pair", await page.locator("#q9k8m2n4p7x1z3w5").input_value())
                self.assertEqual(await page.locator("#dd_display").inner_text(), "ap-south-1 (Mumbai)")
                await browser.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
