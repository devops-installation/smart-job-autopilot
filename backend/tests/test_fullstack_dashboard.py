import sys
import tempfile
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient

import db
import main


class FullStackDashboardAPITests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db = db.DB_PATH
        db.DB_PATH = Path(self._tmp.name) / "test_dashboard.db"
        db.init_db()
        self.client = TestClient(main.app)

    def tearDown(self):
        db.DB_PATH = self._old_db
        self._tmp.cleanup()

    def test_dashboard_metrics_applications_crm_and_timeline(self):
        app1_id = db.log_job(
            title="Cloud Platform Engineer",
            company="Virtusa",
            location="Mumbai",
            url="https://www.hirist.com/job/1684762/screening",
            status="APPLIED",
            qa_pairs=[{"q": "Notice period", "a": "Immediate"}],
            sync_sheet=False,
        )
        db.log_job(
            title="DevOps Engineer",
            company="NPCI",
            location="Mumbai",
            url="https://www.naukri.com/job-listings-1",
            status="NOT_CONFIRMED",
            qa_pairs=[],
            sync_sheet=False,
        )

        res_dash = self.client.get("/dashboard")
        self.assertEqual(res_dash.status_code, 200)
        dash = res_dash.json()
        self.assertEqual(dash["metrics"]["total_records"], 2)
        self.assertEqual(dash["metrics"]["applied_count"], 1)
        self.assertEqual(dash["metrics"]["pending_count"], 1)

        # Search and filter applications
        apps_res = self.client.get("/applications?search=Virtusa&stage=APPLIED")
        self.assertEqual(apps_res.status_code, 200)
        self.assertEqual(apps_res.json()["total"], 1)
        self.assertEqual(apps_res.json()["items"][0]["portal"], "hirist")

        # Update CRM pipeline stage to INTERVIEW with notes
        patch_res = self.client.patch(
            f"/applications/{app1_id}",
            json={"pipeline_stage": "INTERVIEW", "notes": "Technical round scheduled", "resume_used": "Shubham_Phanse_DevOps_Resume.pdf"},
        )
        self.assertEqual(patch_res.status_code, 200)
        detail = patch_res.json()
        self.assertEqual(detail["pipeline_stage"], "INTERVIEW")
        self.assertEqual(detail["notes"], "Technical round scheduled")
        self.assertGreaterEqual(len(detail["events"]), 2)

        ev_res = self.client.get("/events")
        self.assertEqual(ev_res.status_code, 200)
        self.assertTrue(any(e["event_type"] == "PIPELINE_UPDATED" for e in ev_res.json()["items"]))

    def test_knowledge_base_pending_resolution_and_resumes_endpoint(self):
        # Record pending question -> verify listed -> resolve -> stored in qa_bank
        pq_res = self.client.post(
            "/questions/pending",
            json={
                "question_text": "Explain your Kubernetes production troubleshooting experience",
                "field_type": "textarea",
                "portal": "hirist",
                "company": "Virtusa",
                "job_title": "Cloud Platform Engineer",
                "reason": "Needs domain answer",
            },
        )
        self.assertEqual(pq_res.status_code, 200)
        pq_id = pq_res.json()["id"]

        listed_pq = self.client.get("/questions/pending").json()["items"]
        self.assertEqual(len(listed_pq), 1)
        self.assertEqual(listed_pq[0]["id"], pq_id)

        res_resolve = self.client.post(
            f"/questions/pending/{pq_id}/resolve",
            json={"answer": "Managed multi-cluster EKS production workloads with Helm and Prometheus.", "category": "skill_experience"},
        )
        self.assertEqual(res_resolve.status_code, 200)
        self.assertEqual(self.client.get("/questions/pending").json()["items"], [])

        qa_items = self.client.get("/qa?search=Kubernetes&category=skill_experience").json()["items"]
        self.assertEqual(len(qa_items), 1)
        self.assertEqual(qa_items[0]["answer_source"], "user_approved")

        # Edit QA item inline
        qa_id = qa_items[0]["id"]
        patched = self.client.patch(f"/qa/{qa_id}", json={"answer": "Updated Kubernetes EKS answer."})
        self.assertEqual(patched.status_code, 200)
        self.assertEqual(patched.json()["answer"], "Updated Kubernetes EKS answer.")

        # Resumes endpoint
        resumes_out = self.client.get("/resumes?job_title=Senior+AWS+Cloud+Engineer").json()
        self.assertEqual(resumes_out["recommendation"]["track"], "AWS")

    def test_websocket_dashboard_connection(self):
        with self.client.websocket_connect("/ws/dashboard") as ws:
            hello = ws.receive_json()
            self.assertEqual(hello["event"], "connected")
            ws.send_text("ping")
            pong = ws.receive_json()
            self.assertEqual(pong["event"], "pong")

        root_res = self.client.get("/")
        self.assertEqual(root_res.status_code, 200)
        self.assertIn("Smart Job Autopilot", root_res.text)


if __name__ == "__main__":
    unittest.main()
