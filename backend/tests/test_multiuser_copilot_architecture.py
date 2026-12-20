import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import auth
import db
import main
from engine.ai_provider import AIProvider, AIProviderResult
from engine.copilot_orchestrator import CopilotOrchestrator, ExtractedFieldSpec, PageAnalysisRequest


class _MockServerAIProvider(AIProvider):
    provider_name = "mock_openai"

    async def generate_structured(self, *, prompt: str, request_id: str, timeout_sec: int = 25) -> AIProviderResult:
        return AIProviderResult(
            ok=True,
            provider=self.provider_name,
            request_id=request_id,
            parsed_json={
                "results": [
                    {
                        "field_id": "f_gcp_q",
                        "answer_value": "Use IAM roles attached to the Compute Engine VM service account instead of downloading JSON keys.",
                        "confidence": 0.94,
                        "requires_review": False,
                        "reason": "GCP security best practice",
                    }
                ]
            },
        )


class TestMultiUserCopilotArchitecture(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_db_path = db.DB_PATH
        self._tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = Path(self._tmp.name) / "test_multiuser.db"
        db.init_db()
        db.seed_relational_career_records()
        self.client = TestClient(main.app)

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db_path
        self._tmp.cleanup()

    def test_auth_rotation_revocation_and_tenant_isolation(self) -> None:
        # Register User A and User B with synthetic test data
        r_a = self.client.post("/auth/register", json={
            "email": "alice.test@example.com",
            "username": "alice_test",
            "password": "AliceStrong@2026!",
            "full_name": "Alice Test",
        })
        self.assertEqual(r_a.status_code, 200)
        r_b = self.client.post("/auth/register", json={
            "email": "bob.test@example.com",
            "username": "bob_test",
            "password": "BobStrong@2026!",
            "full_name": "Bob Test",
        })
        self.assertEqual(r_b.status_code, 200)

        # Duplicate email rejected
        r_dup = self.client.post("/auth/register", json={
            "email": "alice.test@example.com",
            "username": "alice2",
            "password": "AliceStrong@2026!",
        })
        self.assertEqual(r_dup.status_code, 409)

        # Login both users
        l_a = self.client.post("/auth/login", json={"identifier": "alice_test", "password": "AliceStrong@2026!", "device_name": "chrome-1"}).json()
        l_b = self.client.post("/auth/login", json={"identifier": "bob.test@example.com", "password": "BobStrong@2026!", "device_name": "chrome-2"}).json()
        hdr_a = {"Authorization": f"Bearer {l_a['access_token']}"}
        hdr_b = {"Authorization": f"Bearer {l_b['access_token']}"}

        # Multiple extension sessions for User A
        self.assertEqual(self.client.post("/extension/sessions/register", json={"session_id": "ext_a_1", "browser_info": "Win Chrome"}, headers=hdr_a).status_code, 200)
        self.assertEqual(self.client.post("/extension/sessions/register", json={"session_id": "ext_a_2", "browser_info": "Mac Chrome"}, headers=hdr_a).status_code, 200)
        sess_list_a = self.client.get("/extension/sessions", headers=hdr_a).json()["sessions"]
        self.assertEqual(len(sess_list_a), 2)

        # User A & User B store isolated candidate facts
        self.client.post("/api/v1/user/facts", json={"fact_key": "expected_ctc", "fact_value": "24 LPA", "category": "compensation"}, headers=hdr_a)
        self.client.post("/api/v1/user/facts", json={"fact_key": "expected_ctc", "fact_value": "30 LPA", "category": "compensation"}, headers=hdr_b)

        facts_a = self.client.get("/api/v1/user/facts", headers=hdr_a).json()["facts"]
        facts_b = self.client.get("/api/v1/user/facts", headers=hdr_b).json()["facts"]
        self.assertEqual([f["fact_value"] for f in facts_a], ["24 LPA"])
        self.assertEqual([f["fact_value"] for f in facts_b], ["30 LPA"])

        # User A creates a Copilot session; User B must NOT be able to access it
        an_a = self.client.post("/api/v1/copilot/analyze", json={
            "request_id": "req_a1",
            "session_id": "sess_a_only",
            "application_id": "app_a1",
            "portal": "GENERIC",
            "job_title": "Cloud Engineer",
            "company": "TestCorp",
            "fields": [
                {"field_id": "f_ctc", "question": "What is your expected CTC?", "label": "Expected CTC", "control_type": "TEXT_INPUT", "input_type": "text"}
            ],
        }, headers=hdr_a)
        self.assertEqual(an_a.status_code, 200)
        decs_a = an_a.json()["decisions"]
        self.assertEqual(decs_a[0]["formatted_answer"], "24 LPA")

        # Cross-tenant access blocked (404)
        cross = self.client.get("/api/v1/copilot/sessions/sess_a_only", headers=hdr_b)
        self.assertEqual(cross.status_code, 404)

        # Refresh token rotation + logout revocation
        ref = self.client.post("/auth/refresh", json={"refresh_token": l_a["refresh_token"]})
        self.assertEqual(ref.status_code, 200)
        # Reusing rotated refresh token fails
        ref_reuse = self.client.post("/auth/refresh", json={"refresh_token": l_a["refresh_token"]})
        self.assertEqual(ref_reuse.status_code, 401)
        # Logout revokes new refresh token
        new_rt = ref.json()["refresh_token"]
        self.client.post("/auth/logout", json={"refresh_token": new_rt})
        self.assertEqual(self.client.post("/auth/refresh", json={"refresh_token": new_rt}).status_code, 401)

    def test_copilot_outbound_pipeline_and_ai_provider(self) -> None:
        import asyncio

        async def _run():
            req = PageAnalysisRequest(
                request_id="req_aviato_1",
                session_id="sess_aviato_1",
                application_id="app_aviato_1",
                portal="GENERIC",
                page_url="https://jobs.example.com/aviato",
                job_title="GCP Security Engineer",
                company="Aviato Consulting",
                fields=[
                    ExtractedFieldSpec(field_id="f_exp", question="Total Years of Experience (Overall)", label="Total Years of Experience (Overall)", control_type="NUMBER_INPUT", input_type="number", answer_type="INTEGER", required=True),
                    ExtractedFieldSpec(field_id="f_gcp_q", question="How should a Compute Engine VM access Cloud Storage securely?", label="GCP Security", control_type="TEXTAREA", input_type="textarea", answer_type="LONG_TEXT", required=True),
                ],
            )
            out = await CopilotOrchestrator.analyze_page(req, user_id="user_owner", ai_provider=_MockServerAIProvider())
            self.assertEqual(out["workflow_state"], "ANSWER_READY")
            by_id = {d["field_id"]: d for d in out["decisions"]}
            self.assertEqual(by_id["f_exp"]["formatted_answer"], "5")
            self.assertEqual(by_id["f_gcp_q"]["source"], "ai:mock_openai")
            self.assertIn("IAM roles", by_id["f_gcp_q"]["formatted_answer"])

        asyncio.run(_run())

        # Execution result & duplicate protection
        ev1 = self.client.post("/api/v1/copilot/execution-result", json={
            "request_id": "req_aviato_1",
            "session_id": "sess_aviato_1",
            "application_id": "app_aviato_1",
            "field_id": "f_exp",
            "injection_status": "SUCCESS",
            "verification_status": "VERIFIED",
            "actual_value": "5",
        })
        self.assertEqual(ev1.status_code, 200)
        self.assertFalse(ev1.json()["duplicate"])

        ev1_dup = self.client.post("/api/v1/copilot/execution-result", json={
            "request_id": "req_aviato_1",
            "session_id": "sess_aviato_1",
            "application_id": "app_aviato_1",
            "field_id": "f_exp",
            "injection_status": "SUCCESS",
            "verification_status": "VERIFIED",
            "actual_value": "5",
        })
        self.assertTrue(ev1_dup.json()["duplicate"])

        ev2 = self.client.post("/api/v1/copilot/execution-result", json={
            "request_id": "req_aviato_1",
            "session_id": "sess_aviato_1",
            "application_id": "app_aviato_1",
            "field_id": "f_gcp_q",
            "injection_status": "SUCCESS",
            "verification_status": "VERIFIED",
            "actual_value": "Use IAM roles attached to the Compute Engine VM service account instead of downloading JSON keys.",
        })
        self.assertEqual(ev2.json()["workflow_state"], "APPLICATION_READY_FOR_REVIEW")


if __name__ == "__main__":
    unittest.main()
