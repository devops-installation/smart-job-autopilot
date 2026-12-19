import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import db
from adapters.hirist_adapter import HiristAdapter
from ai_chat_bridge import BridgeResult
from engine.answer_engine import SharedAnswerEngine

CHROME_EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"

HIRIST_HTML_FIXTURE = """
<!DOCTYPE html>
<html>
<head><title>Job Application Screening | Blink Health - Cloud Architect | hirist.com</title></head>
<body>
  <div>You are Applying to: Blink Health - Cloud Architect</div>
  <div>5-10 Yrs • Bangalore</div>
  <p>Before you submit your application, the recruiter wants to know you more.</p>
  <p>All questions marked with * are mandatory</p>

  <div class="q-block">
    <p>1. What is your current CTC ?*</p>
    <div><textarea placeholder="Write your answer here"></textarea><span>500 characters left</span></div>
  </div>

  <div class="q-block">
    <p>2. What is your expected CTC in Lacs per annum?*</p>
    <div><textarea placeholder="Write your answer here"></textarea><span>500 characters left</span></div>
  </div>

  <div class="q-block">
    <p>3. What is your notice period?*</p>
    <ul>
      <li><label><input type="radio" name="notice" value="Immediate"/> Immediate</label></li>
      <li><label><input type="radio" name="notice" value="15 Days or less"/> 15 Days or less</label></li>
      <li><label><input type="radio" name="notice" value="1 Months"/> 1 Months</label></li>
      <li><label><input type="radio" name="notice" value="2 Months"/> 2 Months</label></li>
      <li><label><input type="radio" name="notice" value="3 Months"/> 3 Months</label></li>
      <li><label><input type="radio" name="notice" value="Serving Notice Period"/> Serving Notice Period</label></li>
    </ul>
  </div>

  <div class="q-block">
    <p>4. What is your Last working Day (LWD) if serving notice Period?</p>
    <div><textarea placeholder="Write your answer here"></textarea><span>500 characters left</span></div>
  </div>

  <div class="q-block">
    <p>6. How many years of experience do you currently have in using AI tools in day-today work (in Years)?*</p>
    <ul>
      <li><label><input type="checkbox" name="ai_tools" value="Yes" style="opacity:0;width:1px;height:1px;"/> Yes</label></li>
      <li><label><input type="checkbox" name="ai_tools" value="No" style="opacity:0;width:1px;height:1px;"/> No</label></li>
    </ul>
  </div>

  <div class="q-block">
    <p>9. How many years of experience do you have in Linux?*</p>
    <div><input type="number" /></div>
  </div>

  <div class="q-block">
    <p>10. What is your overall experience?*</p>
    <div><textarea placeholder="Write your answer here"></textarea><span>500 characters left</span></div>
  </div>

  <div class="q-block">
    <p>11. Preferred Work Mode</p>
    <select id="work_mode_select">
      <option value="">Select</option>
      <option value="Hybrid">Hybrid</option>
      <option value="Remote">Remote</option>
    </select>
  </div>

  <button type="button" onclick="window.__submitted = true">Submit Application</button>
  <button type="button" onclick="window.__cancelled = true">Cancel</button>
</body>
</html>
"""


@unittest.skipUnless(Path(CHROME_EXE).exists(), "Chrome executable not found")
class TestHiristDOMEndToEnd(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmp.name) / "test_hirist_dom.db"
        db.init_db()

    def tearDown(self):
        db.DB_PATH = self._old_db_path
        self._tmp.cleanup()

    def test_hirist_dom_extract_decide_fill_verify(self):
        async def _run():
            async with async_playwright() as p:
                browser = await p.chromium.launch(executable_path=CHROME_EXE, headless=True)
                page = await browser.new_page()
                await page.set_content(HIRIST_HTML_FIXTURE)

                adapter = HiristAdapter()
                details = await adapter.extract_job_details(page)
                self.assertEqual(details["company"], "Blink Health")
                self.assertEqual(details["job_title"], "Cloud Architect")

                raw_fields = await adapter.extract_form_fields(page)
                questions = adapter.normalize_questions(raw_fields, details)
                raw_by_id = {f["question_id"]: f for f in raw_fields}

                self.assertEqual(len(questions), 8)

                import json, re
                db.upsert_skill_evidence("Linux", experience_level="production", experience_years=5, evidence_sources=["resume_verified"])
                engine = SharedAnswerEngine()

                async def fake_ai(context, prompt, **kwargs):
                    req_id = kwargs.get("request_id", "REQ-001")
                    ev_match = re.search(r"\[(fact_total_experience_years|profile_total_experience_years|fact_preferred_locations|profile_preferred_locations|fact_[a-z0-9_]+|profile_[a-z0-9_]+)\]", prompt)
                    ev_id = ev_match.group(1) if ev_match else "fact_total_experience_years"
                    m_json = re.search(r"Target Fields JSON:\s*(\[.*?\])\n\nReturn ONLY", prompt, re.S)
                    specs = json.loads(m_json.group(1)) if m_json else [{"field_id": "hirist_field_6", "question": prompt, "answer_type": "textarea"}]
                    results = []
                    for sp in specs:
                        fid = sp["field_id"]
                        qtxt = sp.get("question", "")
                        if "Preferred Work Mode" in qtxt:
                            results.append({"field_id": fid, "decision": "ANSWER", "answer_type": "select", "answer_value": "Hybrid", "confidence": 0.9, "evidence": [ev_id], "requires_review": False, "reason": "Hybrid preference"})
                        elif "AI tools" in qtxt:
                            results.append({"field_id": fid, "decision": "ANSWER", "answer_type": "checkbox", "answer_value": "Yes", "confidence": 0.9, "evidence": [ev_id], "requires_review": False, "reason": "Verified AI tools usage"})
                        else:
                            results.append({"field_id": fid, "decision": "ANSWER", "answer_type": "textarea", "answer_value": "I have 5 years of overall experience in Cloud and DevOps engineering, working with AWS infrastructure, Kubernetes, Terraform, CI/CD automation and cloud-native platforms.", "confidence": 0.92, "evidence": [ev_id], "requires_review": False, "reason": "Verified experience"})
                    payload = json.dumps({"schema_version": "1.0", "request_id": req_id, "status": "completed", "results": results})
                    return BridgeResult(ok=True, text=payload, raw_text=payload, provider="chatgpt", request_id=req_id)

                with patch("engine.answer_engine.query_shared_ai", side_effect=fake_ai):
                    decisions = await engine.decide_batch(questions, context=object(), use_ai=True)

                for dec in decisions:
                    self.assertFalse(dec.unresolved, f"Unexpected unresolved: {dec}")
                    raw = raw_by_id[dec.question_id]
                    ok_fill, err_fill = await adapter.fill_single_field(page, dec, raw)
                    self.assertTrue(ok_fill, f"Fill failed for {dec.question_text}: {err_fill}")
                    ok_ver, ver_info = await adapter.verify_single_field(page, dec, raw)
                    self.assertTrue(ok_ver, f"Verify failed for {dec.question_text}: {ver_info}")

                # Confirm exact DOM values & that Submit/Cancel were never clicked
                ta_values = await page.eval_on_selector_all("textarea", "els => els.map(e => e.value)")
                self.assertEqual(ta_values[0], "16 LPA")
                self.assertEqual(ta_values[1], "18 LPA")
                self.assertEqual(ta_values[2], "10 December 2025")
                self.assertIn("5 years of overall experience", ta_values[3])

                num_val = await page.locator("input[type='number']").input_value()
                self.assertEqual(num_val, "5")

                immediate_checked = await page.locator("input[type='radio'][value='Immediate']").is_checked()
                self.assertTrue(immediate_checked)

                ai_yes_checked = await page.locator("input[type='checkbox'][value='Yes']").is_checked()
                self.assertTrue(ai_yes_checked)

                sel_val = await page.locator("#work_mode_select").input_value()
                self.assertEqual(sel_val, "Hybrid")

                submitted = await page.evaluate("() => Boolean(window.__submitted)")
                cancelled = await page.evaluate("() => Boolean(window.__cancelled)")
                self.assertFalse(submitted)
                self.assertFalse(cancelled)

                await browser.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
