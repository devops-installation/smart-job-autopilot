import asyncio
from contextlib import closing
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from playwright.async_api import async_playwright

import db
import main
from adapters.generic_adapter import GenericAdapter
from engine.answer_engine import SharedAnswerEngine
from engine.models import NormalizedQuestion

CONTENT_JS = Path(__file__).resolve().parent.parent.parent / "chrome-extension" / "content.js"
CHAT_TURN_JS = Path(__file__).resolve().parent.parent.parent / "chrome-extension" / "chat_turn.js"


class TestSnapshotKnowledgeBank(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db = db.DB_PATH
        self.orig_main_db = main.DB_PATH
        db.DB_PATH = Path(self.tmpdir.name) / "snapshot_test.db"
        main.DB_PATH = db.DB_PATH
        db.init_db()
        self.client = TestClient(main.app)

    def tearDown(self):
        db.DB_PATH = self.orig_db
        main.DB_PATH = self.orig_main_db
        self.tmpdir.cleanup()

    def test_01_all_control_types_and_eligibility_safety_rules(self):
        items = [
            {"question_id": "q1", "original_question": "What is your preferred shift?", "answer": "Day Shift", "control_type": "short_text"},
            {"question_id": "q2", "original_question": "Describe your CI/CD automation approach.", "answer": "GitHub Actions with Terraform.", "control_type": "long_text"},
            {"question_id": "q3", "original_question": "How many production clusters have you managed?", "answer": "4", "control_type": "number"},
            {"question_id": "q4", "original_question": "Earliest available start date", "answer": "2026-12-20", "control_type": "date"},
            {"question_id": "q5", "original_question": "Preferred cloud provider", "answer": "AWS", "control_type": "select", "available_options": ["AWS", "Azure", "GCP"]},
            {"question_id": "q6", "original_question": "Office hub selection", "answer": "Mumbai", "control_type": "combobox", "committed": True, "available_options": ["Mumbai", "Pune"]},
            {"question_id": "q7", "original_question": "Are you comfortable with on-call rotation?", "answer": "Yes", "control_type": "radio_group", "available_options": ["Yes", "No"]},
            {"question_id": "q8", "original_question": "Which clouds have you worked with?", "answer": "AWS, Azure", "control_type": "checkbox_group", "available_options": ["AWS", "Azure", "GCP"]},
            # Skipped / protected / review cases:
            {"question_id": "q9", "original_question": "Unanswered optional question", "answer": "", "control_type": "short_text"},
            {"question_id": "q10", "original_question": "Hidden token", "answer": "abc", "control_type": "short_text", "hidden": True},
            {"question_id": "q11", "original_question": "Disabled field", "answer": "xyz", "control_type": "short_text", "disabled": True},
            {"question_id": "q12", "original_question": "Enter your PAN card number", "answer": "ABCDE1234F", "control_type": "short_text"},
            {"question_id": "q13", "original_question": "I agree to the privacy policy and consent terms", "answer": "Yes", "control_type": "checkbox"},
            {"question_id": "q14", "original_question": "Searchable company name", "answer": "WhiteOak", "control_type": "combobox", "committed": False},
        ]
        resp = self.client.post(
            "/knowledge/snapshot/batch",
            json={
                "snapshot_id": "snap_all_1",
                "portal": "greenhouse",
                "company": "TestCorp",
                "job_title": "DevOps Engineer",
                "job_url": "https://job-boards.greenhouse.io/test/jobs/1",
                "items": items,
            },
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        t = data["totals"]
        self.assertEqual(t["detected"], 14)
        self.assertEqual(t["saved"], 8)
        self.assertEqual(t["unanswered_skipped"], 1)
        self.assertEqual(t["protected_skipped"], 3)  # hidden, disabled, PAN
        self.assertEqual(t["review_required"], 2)    # consent + uncommitted combobox

        # Verify metadata persisted in qa_bank
        saved_rows = db.list_qa(limit=50)
        by_q = {r["original_question"]: r for r in saved_rows}
        self.assertEqual(by_q["Preferred cloud provider"]["control_type"], "select")
        self.assertEqual(by_q["Preferred cloud provider"]["available_options"], ["AWS", "Azure", "GCP"])
        self.assertEqual(by_q["Preferred cloud provider"]["portal"], "greenhouse")
        self.assertEqual(by_q["Preferred cloud provider"]["source"], "manual_snapshot")
        self.assertEqual(by_q["Preferred cloud provider"]["answer_source"], "user_approved")
        self.assertEqual(by_q["Preferred cloud provider"]["verification_status"], "verified")
        self.assertNotIn("I agree to the privacy policy and consent terms", by_q)
        self.assertNotIn("Enter your PAN card number", by_q)

    def test_02_duplicates_aliases_conflicts_idempotency_and_bad_record_isolation(self):
        # 1. Save initial BGV question
        r1 = self.client.post(
            "/knowledge/snapshot/batch",
            json={
                "snapshot_id": "snap_dup_1",
                "portal": "naukri",
                "items": [{
                    "question_id": "bgv1",
                    "original_question": "Would you be comfortable coordinating with us during your notice period to ensure a smooth background verification process?",
                    "answer": "Yes, I am available to coordinate during my notice period.",
                    "control_type": "short_text",
                }],
            },
        ).json()
        self.assertEqual(r1["totals"]["saved"], 1)
        kws = r1["results"][0]["keywords"]
        self.assertIn("background verification", kws)
        self.assertIn("bgv", kws)

        # 2. Idempotent retry of same snapshot_id -> must NOT create duplicates
        r1_retry = self.client.post(
            "/knowledge/snapshot/batch",
            json={
                "snapshot_id": "snap_dup_1",
                "portal": "naukri",
                "items": [{"question_id": "bgv1", "original_question": "anything", "answer": "anything"}],
            },
        ).json()
        self.assertTrue(r1_retry["idempotent"])

        # 3. Exact duplicate in new snapshot -> duplicate_skipped
        r2 = self.client.post(
            "/knowledge/snapshot/batch",
            json={
                "snapshot_id": "snap_dup_2",
                "portal": "linkedin",
                "items": [{
                    "question_id": "bgv1",
                    "original_question": "Would you be comfortable coordinating with us during your notice period to ensure a smooth background verification process?",
                    "answer": "Yes, I am available to coordinate during my notice period.",
                    "control_type": "short_text",
                }],
            },
        ).json()
        self.assertEqual(r2["totals"]["duplicate_skipped"], 1)

        # 4. Similar question with same answer -> alias_updated
        r3 = self.client.post(
            "/knowledge/snapshot/batch",
            json={
                "snapshot_id": "snap_dup_3",
                "portal": "indeed",
                "items": [{
                    "question_id": "bgv2",
                    "original_question": "Would you be comfortable coordinating during notice period to ensure smooth background verification process?",
                    "answer": "Yes, I am available to coordinate during my notice period.",
                    "control_type": "short_text",
                }],
            },
        ).json()
        self.assertEqual(r3["totals"]["alias_updated"], 1)

        # 5. Conflicting answer -> REVIEW, existing verified answer preserved!
        r4 = self.client.post(
            "/knowledge/snapshot/batch",
            json={
                "snapshot_id": "snap_dup_4",
                "portal": "workday",
                "items": [
                    {
                        "question_id": "bgv_conflict",
                        "original_question": "Would you be comfortable coordinating with us during your notice period to ensure a smooth background verification process?",
                        "answer": "No",
                        "control_type": "short_text",
                    },
                    {
                        "question_id": "bad_rec",
                        "original_question": "spfzeux119bcm5w7askm5jnx",  # opaque ID -> invalid
                        "answer": "Some answer",
                        "control_type": "short_text",
                    },
                    {
                        "question_id": "good_rec",
                        "original_question": "Are you open to hybrid work?",
                        "answer": "Yes",
                        "control_type": "short_text",
                    },
                ],
            },
        ).json()
        self.assertEqual(r4["totals"]["review_required"], 1)
        self.assertEqual(r4["totals"]["invalid"], 1)
        self.assertEqual(r4["totals"]["saved"], 1)  # good_rec still saved!
        rows = {r["original_question"]: r for r in db.list_qa(limit=20)}
        self.assertEqual(
            rows["Would you be comfortable coordinating with us during your notice period to ensure a smooth background verification process?"]["answer"],
            "Yes, I am available to coordinate during my notice period.",
        )

    def test_03_legacy_db_migration_preserves_existing_records(self):
        # Create a legacy qa_bank table without new snapshot columns, then run init_db()
        legacy_db = Path(self.tmpdir.name) / "legacy.db"
        with closing(sqlite3.connect(legacy_db)) as conn:
            conn.execute("CREATE TABLE qa_bank (id INTEGER PRIMARY KEY AUTOINCREMENT, normalized_question TEXT UNIQUE NOT NULL, original_question TEXT NOT NULL, answer TEXT NOT NULL, source TEXT DEFAULT 'manual', created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
            conn.execute("INSERT INTO qa_bank (normalized_question, original_question, answer, source, created_at, updated_at) VALUES ('legacy q', 'Legacy Q?', 'Legacy A', 'manual', '2025-01-01', '2025-01-01')")
            conn.commit()
        db.DB_PATH = legacy_db
        db.init_db()
        rows = db.list_qa(limit=10)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["answer"], "Legacy A")

    def test_04_playwright_e2e_capture_save_and_future_reuse_with_readback(self):
        capture_html = """<!doctype html><html><head><title>Workday Portal</title></head><body><form>
          <div class="field-wrapper">
            <label for="bgv_q">Would you be comfortable coordinating with us during your notice period to ensure a smooth background verification process?</label>
            <input id="bgv_q" type="text" required />
          </div>
          <div class="field-wrapper">
            <label for="shift_dd">Preferred work shift</label>
            <select id="shift_dd">
              <option value="">Select</option>
              <option value="day">Day Shift</option>
              <option value="night">Night Shift</option>
            </select>
          </div>
        </form></body></html>"""

        reuse_html = """<!doctype html><html><head><title>Greenhouse Portal</title></head><body><form>
          <div class="field-wrapper">
            <label for="bgv_new">Would you be comfortable coordinating during notice period to ensure smooth background verification process?</label>
            <input id="bgv_new" type="text" required />
          </div>
          <div class="field-wrapper">
            <label for="shift_new">Preferred work shift</label>
            <select id="shift_new">
              <option value="">Select</option>
              <option value="Day Shift">Day Shift</option>
              <option value="Night Shift">Night Shift</option>
            </select>
          </div>
        </form></body></html>"""

        async def _run():
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(headless=True)
                page = await browser.new_page()
                await page.set_content(capture_html)
                await page.add_script_tag(content=CHAT_TURN_JS.read_text(encoding="utf-8"))
                await page.add_script_tag(content=CONTENT_JS.read_text(encoding="utf-8"))

                # User manually fills answers on Portal 1
                await page.locator("#bgv_q").fill("Yes, happy to coordinate for BGV during notice period.")
                await page.locator("#shift_dd").select_option(value="day")

                snap = await page.evaluate("() => window.__AUTOPILOT_CONTENT__.buildPageSnapshot()")
                items = [
                    {
                        "question_id": f.get("question_id") or f.get("id"),
                        "original_question": f.get("question_text") or f.get("label"),
                        "answer": f.get("current_value") or "",
                        "control_type": f.get("control_type") or f.get("field_type"),
                        "available_options": [o.get("text") for o in (f.get("options") or [])],
                    }
                    for f in snap["fields"]
                ]
                save_res = self.client.post(
                    "/knowledge/snapshot/batch",
                    json={"snapshot_id": "e2e_snap_1", "portal": "workday", "items": items},
                ).json()
                self.assertEqual(save_res["totals"]["saved"], 2)

                # Later application on Portal 2 with similar question + dropdown
                page2 = await browser.new_page()
                await page2.set_content(reuse_html)
                adapter = GenericAdapter()
                raw2 = await adapter.extract_form_fields(page2)
                norms2 = adapter.normalize_questions(raw2, {"company": "FutureCo", "job_title": "SRE"})
                raw_by_id2 = {f["question_id"]: f for f in raw2}

                prof_path = Path(self.tmpdir.name) / "prof.json"
                prof_path.write_text(json.dumps({"personal": {"first_name": "Shubham"}}), encoding="utf-8")
                engine = SharedAnswerEngine(profile_path=prof_path)
                decs2 = await engine.decide_batch(norms2, context=None, use_ai=False)

                for q, d in zip(norms2, decs2):
                    self.assertFalse(d.unresolved, f"Expected snapshot reuse for {q.question_text}: {d}")
                    ok_f, err_f = await adapter.fill_single_field(page2, d, raw_by_id2[q.question_id])
                    self.assertTrue(ok_f, err_f)
                    ok_v, ver_v = await adapter.verify_single_field(page2, d, raw_by_id2[q.question_id])
                    self.assertTrue(ok_v, ver_v)

                self.assertEqual(await page2.locator("#bgv_new").input_value(), "Yes, happy to coordinate for BGV during notice period.")
                self.assertEqual(await page2.locator("#shift_new").input_value(), "Day Shift")
                await browser.close()

        asyncio.run(_run())

    def test_05_preview_dry_run_and_selective_batch(self):
        before_qa = len(db.list_qa())
        preview_payload = {
            "snapshot_id": "preview_snap_1",
            "portal": "linkedin",
            "company": "PreviewCorp",
            "job_title": "Platform Engineer",
            "items": [
                {
                    "field_id": "p1",
                    "original_question": "Are you comfortable working in rotational shifts?",
                    "answer": "Yes",
                    "control_type": "radio_group",
                    "available_options": ["Yes", "No"],
                },
                {
                    "field_id": "p2",
                    "original_question": "Enter PAN card number",
                    "answer": "ABCDE1234F",
                    "control_type": "short_text",
                },
                {
                    "field_id": "p3",
                    "original_question": "Describe your Kubernetes experience",
                    "answer": "",
                    "control_type": "long_text",
                },
            ],
        }
        prev_res = self.client.post("/knowledge/snapshot/preview", json=preview_payload)
        self.assertEqual(prev_res.status_code, 200)
        pdata = prev_res.json()
        self.assertTrue(pdata.get("dry_run"))
        self.assertEqual(pdata["totals"]["saved"], 1)
        self.assertEqual(pdata["totals"]["protected_skipped"], 1)
        self.assertEqual(pdata["totals"]["unanswered_skipped"], 1)
        # Dry run must NOT write to qa_bank
        self.assertEqual(len(db.list_qa()), before_qa)

        # Now commit only the user-selected eligible item via /batch
        batch_res = self.client.post(
            "/knowledge/snapshot/batch",
            json={**preview_payload, "items": [preview_payload["items"][0]]},
        )
        self.assertEqual(batch_res.status_code, 200)
        bdata = batch_res.json()
        self.assertEqual(bdata["totals"]["saved"], 1)
        self.assertEqual(len(db.list_qa()), before_qa + 1)


if __name__ == "__main__":
    unittest.main()
