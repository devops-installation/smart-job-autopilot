import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import db
import main
from adapters.generic_adapter import GenericAdapter
from engine.answer_engine import SharedAnswerEngine
from engine.models import NormalizedQuestion


class TestDiagnosticsObservability(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self.tmpdir.name) / "test_diag.db"
        db.init_db()
        prof_dict = {
            "personal": {
                "first_name": "Shubham",
                "last_name": "Phanse",
                "city": "Thane",
                "current_location": "Thane, Maharashtra, India",
                "preferred_locations": ["Mumbai", "Thane", "Pune"],
                "expected_ctc": "1800000",
            }
        }
        self.prof_path = Path(self.tmpdir.name) / "profile.json"
        self.prof_path.write_text(json.dumps(prof_dict), encoding="utf-8")
        db.sync_candidate_facts_from_profile(prof_dict)
        self.client = TestClient(main.app)

    def tearDown(self):
        db.DB_PATH = self.orig_db_path
        self.tmpdir.cleanup()

    def test_01_location_vs_salary_domain_mismatch_and_reordered_questions(self):
        engine = SharedAnswerEngine(profile_path=self.prof_path)

        async def _run():
            # Prefilled 'Thane' in a salary field must be flagged REVIEW_REQUIRED, never verified
            q_salary_bad = NormalizedQuestion(
                platform="greenhouse",
                company="Momentum",
                job_title="Cloud Engineer",
                job_description="Cloud role",
                question_id="question_18891658008",
                question_text="What are your salary expectations?*",
                field_label="What are your salary expectations?*",
                field_type="text",
                current_value="Thane",
            )
            q_loc = NormalizedQuestion(
                platform="greenhouse",
                company="Momentum",
                job_title="Cloud Engineer",
                job_description="Cloud role",
                question_id="question_18891657008",
                question_text="Place of residence city*",
                field_label="Place of residence city*",
                field_type="text",
                current_value="",
            )
            # Reordered order: salary first, location second
            decs = await engine.decide_batch([q_salary_bad, q_loc], context=None, use_ai=False)
            self.assertEqual(decs[0].source, "review")
            self.assertEqual(decs[0].verification_status, "REVIEW_REQUIRED")
            self.assertFalse(decs[0].valid)
            self.assertIn("Domain mismatch", decs[0].validation_note)

            self.assertIn("Thane", decs[1].answer)
            self.assertEqual(decs[1].verification_status, "verified")

        asyncio.run(_run())

    def test_02_stale_locator_never_reuses_another_field(self):
        adapter = GenericAdapter()

        async def _run():
            from playwright.async_api import async_playwright

            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                page = await browser.new_page()
                await page.set_content("<form><label for='q1'>City</label><input id='q1' type='text'/></form>")
                raws = await adapter.extract_form_fields(page)
                # Remove #q1 from DOM so locator becomes stale
                await page.evaluate("document.getElementById('q1').remove()")
                norms = adapter.normalize_questions(raws, {"company": "Co", "job_title": "Eng"})
                engine = SharedAnswerEngine(profile_path=self.prof_path)
                decs = await engine.decide_batch(norms, context=None, use_ai=False)
                loc, err = await adapter.resolve_verified_locator(page, decs[0], raws[0])
                self.assertIsNone(loc)
                self.assertIn("stale", err.lower())
                await browser.close()

        asyncio.run(_run())

    def test_03_diagnostics_persistence_redaction_filtering_and_clear(self):
        # Seed a QA record to ensure clear_diagnostic_events never deletes knowledge data
        db.save_qa("Notice period", "Immediate", source="manual", category="notice_period")
        before_qa = len(db.list_qa())

        r1 = self.client.post(
            "/diagnostics/events",
            json={
                "event_id": "evt_fixed_1",
                "application_run_id": "run_gh_101",
                "request_id": "REQ-001",
                "snapshot_id": "snap_gh_1",
                "level": "ERROR",
                "component": "extension",
                "feature": "snapshot",
                "event_name": "SNAPSHOT_TARGET_MISMATCH",
                "portal": "greenhouse",
                "company": "Momentum",
                "job_title": "Cloud Engineer",
                "tab_id": "42",
                "tab_url": "https://chatgpt.com/c/123?token=secret123",
                "error_code": "SNAPSHOT_TARGET_MISMATCH",
                "message": "Active tab was ChatGPT; PAN ABCDE1234F redacted",
                "snapshot_metrics": {
                    "content_script_status": "NOT_REACHED",
                    "questions_detected": 0,
                    "answered_questions": 0,
                    "unanswered_questions": 0,
                },
            },
        )
        self.assertEqual(r1.status_code, 200)
        evt = r1.json()["event"]
        self.assertIn("[REDACTED_PAN]", evt["message"])
        self.assertIn("token=[REDACTED]", evt["tab_url"])

        # Duplicate event_id is ignored
        r_dup = self.client.post(
            "/diagnostics/events",
            json={"event_id": "evt_fixed_1", "event_name": "SNAPSHOT_TARGET_MISMATCH", "message": "dup"},
        )
        self.assertEqual(r_dup.status_code, 200)
        all_evts = self.client.get("/diagnostics/events").json()["items"]
        self.assertEqual(sum(1 for e in all_evts if e["event_id"] == "evt_fixed_1"), 1)

        # Run timeline & filtering
        run_tl = self.client.get("/diagnostics/runs/run_gh_101").json()["timeline"]
        self.assertEqual(len(run_tl), 1)
        filtered = self.client.get("/diagnostics/events?level=ERROR&portal=greenhouse&search=SNAPSHOT_TARGET_MISMATCH").json()["items"]
        self.assertEqual(len(filtered), 1)

        # Export & snapshots
        exp = self.client.get("/diagnostics/export").json()
        self.assertIn("overview", exp)
        self.assertEqual(len(exp["snapshots"]), 1)

        # Clear diagnostics preserves qa_bank
        clr = self.client.delete("/diagnostics/events")
        self.assertEqual(clr.status_code, 200)
        self.assertEqual(len(self.client.get("/diagnostics/events").json()["items"]), 0)
        self.assertEqual(len(db.list_qa()), before_qa)


if __name__ == "__main__":
    unittest.main()
