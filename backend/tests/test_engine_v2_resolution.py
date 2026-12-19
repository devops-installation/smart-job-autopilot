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
from workday_portal import PROFILE_PATH


class TestEngineV2Resolution(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self.tmpdir.name) / "test_v2.db"
        db.init_db()
        prof = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
        db.sync_candidate_facts_from_profile(prof)
        self.client = TestClient(main.app)

    def tearDown(self):
        db.DB_PATH = self.orig_db_path
        self.tmpdir.cleanup()

    def test_01_resolve_field_expected_compensation_and_unit_guard(self):
        # 1a. Verified INR + LPA context
        res = self.client.post(
            "/engine/resolve-field",
            json={
                "request_id": "req_001",
                "session_id": "session_001",
                "field_id": "field_001",
                "job_context": {"title": "AWS Administrator / Cloud Engineer", "location": "Mumbai"},
                "field_context": {
                    "question": "What is your expected salary in LPA?",
                    "label": "Expected Salary",
                    "control_type": "number",
                    "required": False,
                    "current_value": "",
                    "currency": "INR",
                    "options": [],
                },
            },
        )
        self.assertEqual(res.status_code, 200)
        d = res.json()
        self.assertEqual(d["request_id"], "req_001")
        self.assertEqual(d["session_id"], "session_001")
        self.assertEqual(d["field_id"], "field_001")
        self.assertEqual(d["status"], "RESOLVED")
        self.assertEqual(d["analysis"]["intent"], "EXPECTED_COMPENSATION")
        self.assertEqual(d["analysis"]["answer_type"], "CURRENCY")
        self.assertEqual(d["analysis"]["control_type"], "NUMBER")
        self.assertEqual(d["browser_action"]["action"], "FILL_NUMBER")
        self.assertEqual(d["browser_action"]["formatted_value"], 18)

        # 1b. Unknown numeric salary unit -> NEEDS_REVIEW
        res2 = self.client.post(
            "/engine/resolve-field",
            json={
                "request_id": "req_002",
                "session_id": "session_001",
                "field_id": "field_002",
                "job_context": {"title": "Cloud Engineer"},
                "field_context": {
                    "question": "Expected Salary",
                    "label": "Expected Salary",
                    "control_type": "number",
                    "required": True,
                },
            },
        )
        self.assertEqual(res2.status_code, 200)
        d2 = res2.json()
        self.assertEqual(d2["status"], "NEEDS_REVIEW")
        self.assertTrue(d2["validation"]["requires_confirmation"])

    def test_02_similar_skill_keywords_separate_intents_and_batch_correlation(self):
        res = self.client.post(
            "/engine/resolve-batch",
            json={
                "session_id": "session_002",
                "fields": [
                    {
                        "request_id": "req_tf_bool",
                        "session_id": "session_002",
                        "field_id": "f_tf_bool",
                        "job_context": {"title": "DevOps Engineer"},
                        "field_context": {"question": "Do you know Terraform?", "control_type": "radio", "options": ["Yes", "No"]},
                    },
                    {
                        "request_id": "req_tf_dur",
                        "session_id": "session_002",
                        "field_id": "f_missing",
                        "job_context": {"title": "DevOps Engineer"},
                        "field_context": {"question": "What is your passport number?", "control_type": "text"},
                    },
                    {
                        "request_id": "req_pulumi_dur",
                        "session_id": "session_002",
                        "field_id": "f_pulumi_dur",
                        "job_context": {"title": "DevOps Engineer"},
                        "field_context": {"question": "How many years of Pulumi experience?", "control_type": "number"},
                    },
                    {
                        "request_id": "req_tf_desc",
                        "session_id": "session_002",
                        "field_id": "f_tf_desc",
                        "job_context": {"title": "DevOps Engineer"},
                        "field_context": {"question": "Describe your Terraform experience.", "control_type": "textarea"},
                    },
                    {
                        "request_id": "req_gender",
                        "session_id": "session_002",
                        "field_id": "f_gender",
                        "job_context": {"title": "DevOps Engineer"},
                        "field_context": {"question": "Gender", "control_type": "select", "options": ["Male", "Female"]},
                    },
                    {
                        "request_id": "req_range",
                        "session_id": "session_002",
                        "field_id": "f_range",
                        "job_context": {"title": "DevOps Engineer"},
                        "field_context": {"question": "What is your expected CTC?", "control_type": "select", "options": ["10-15 LPA", "15-18 LPA", "Above 22 LPA"]},
                    },
                ],
            },
        )
        self.assertEqual(res.status_code, 200)
        by_fid = {r["field_id"]: r for r in res.json()["results"]}

        self.assertEqual(by_fid["f_tf_bool"]["analysis"]["intent"], "SKILL_EXPERIENCE_BOOLEAN")
        self.assertEqual(by_fid["f_pulumi_dur"]["analysis"]["intent"], "SKILL_EXPERIENCE_DURATION")
        self.assertEqual(by_fid["f_missing"]["status"], "NEEDS_CANDIDATE_INPUT")
        self.assertEqual(by_fid["f_tf_desc"]["analysis"]["intent"], "SKILL_EXPERIENCE_DESCRIPTION")

        self.assertEqual(by_fid["f_gender"]["status"], "RESOLVED")
        self.assertEqual(by_fid["f_gender"]["analysis"]["intent"], "GENDER")
        self.assertEqual(by_fid["f_gender"]["browser_action"]["formatted_value"], "Male")

        self.assertEqual(by_fid["f_range"]["status"], "RESOLVED")
        self.assertEqual(by_fid["f_range"]["analysis"]["intent"], "COMPENSATION_RANGE")
        self.assertEqual(by_fid["f_range"]["browser_action"]["formatted_value"], "15-18 LPA")


if __name__ == "__main__":
    unittest.main()
