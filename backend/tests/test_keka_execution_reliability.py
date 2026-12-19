import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import db
from adapters.generic_adapter import GenericAdapter
from engine.answer_engine import SharedAnswerEngine
from engine.models import FIELD_EXECUTION_STATES, FieldExecutionRecord
from workday_portal import PROFILE_PATH

KEKA_FIXTURE_HTML = """
<!doctype html>
<html>
<head><title>Keka Careers - Apply</title></head>
<body>
  <form id="keka-apply">
    <div>
      <label for="dateOfBirth">Date of Birth</label>
      <input type="text" readonly="" class="form-control form-control-lg date-of-birth hasDatepicker"
             id="dateOfBirth" name="standardFields.dateOfBirth.answer" />
    </div>
    <div>
      <label for="currentSalary">Current Salary</label>
      <input class="form-control" name="currentSalary.currency" id="currentSalary.currency" value="INR" readonly="" />
      <input type="text" name="currentSalary.amount" value="" class="form-control" id="currentSalary" />
    </div>
    <div>
      <label for="expectedSalary">Expected Salary</label>
      <input class="form-control" name="expectedSalary.currency" id="expectedSalary.currency" value="INR" readonly="" />
      <input type="text" name="expectedSalary.amount" value="" class="form-control" id="expectedSalary" />
    </div>
    <div>
      <label for="availability">Available To Join (in days)</label>
      <input type="number" step="1" class="form-control" id="availability" name="standardFields.availability.answer" />
    </div>
  </form>
</body>
</html>
"""


class TestKekaExecutionReliability(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self.tmpdir.name) / "test_keka.db"
        db.init_db()
        prof = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
        db.sync_candidate_facts_from_profile(prof)

    def tearDown(self):
        db.DB_PATH = self.orig_db_path
        self.tmpdir.cleanup()

    def test_01_field_execution_state_machine_constants(self):
        for st in ("DISCOVERED", "CLASSIFIED", "READY_TO_FILL", "READBACK_VERIFIED", "FAILED", "NEEDS_REVIEW"):
            self.assertIn(st, FIELD_EXECUTION_STATES)
        rec = FieldExecutionRecord(
            session_id="sess_1",
            request_id="REQ-001",
            field_id="availability",
            question_hash="h1",
            state="READBACK_VERIFIED",
            expected_value="0",
            actual_value="0",
            fill_status="FILLED",
            verification_status="VERIFIED",
        )
        self.assertEqual(rec.actual_value, "0")

    def test_02_keka_readonly_dob_salary_amount_and_zero_availability_readback(self):
        adapter = GenericAdapter()
        engine = SharedAnswerEngine(profile_path=PROFILE_PATH)

        async def _run():
            from playwright.async_api import async_playwright

            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                page = await browser.new_page()
                await page.set_content(KEKA_FIXTURE_HTML)

                raws = await adapter.extract_form_fields(page)
                raw_by_id = {f["question_id"]: f for f in raws}
                norms = adapter.normalize_questions(raws, {
                    "company": "KwickLiving",
                    "job_title": "Cloud Engineer",
                    "job_description": "Keka application",
                })
                decs = await engine.decide_batch(norms, context=None, use_ai=False)
                by_qid = {q.question_id: (q, d) for q, d in zip(norms, decs)}

                for qid in ("dateOfBirth", "currentSalary", "expectedSalary", "availability"):
                    q, d = by_qid[qid]
                    self.assertFalse(d.unresolved, f"Unresolved {qid}: {d}")
                    ok_f, err_f = await adapter.fill_single_field(page, d, raw_by_id[qid])
                    self.assertTrue(ok_f, f"Fill failed for {qid}: {err_f}")
                    ok_v, ver_v = await adapter.verify_single_field(page, d, raw_by_id[qid])
                    self.assertTrue(ok_v, f"Verify failed for {qid}: {ver_v}")

                self.assertEqual(await page.locator("#dateOfBirth").input_value(), "08/01/1994")
                self.assertEqual(await page.locator("#currentSalary").input_value(), "1600000")
                self.assertEqual(await page.locator("#expectedSalary").input_value(), "1800000")
                self.assertEqual(await page.locator("#availability").input_value(), "0")
                await browser.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
