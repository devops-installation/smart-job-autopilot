"""SJA-003 Tests: Registration Policy, Onboarding State, Languages, Secure Uploads & Isolation."""

from __future__ import annotations

import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import db
from db_config import get_security_config
from routers import auth as auth_router
from routers import candidates as candidates_router


class TestSJA003Onboarding(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._old_db_path = db.DB_PATH
        self._old_uploads = candidates_router.PRIVATE_UPLOADS_DIR
        db.DB_PATH = Path(self._tmpdir.name) / "test_sja003.db"
        candidates_router.PRIVATE_UPLOADS_DIR = Path(self._tmpdir.name) / "private_uploads"
        db.init_db()

        app = FastAPI()
        app.include_router(auth_router.router)
        app.include_router(candidates_router.router)
        self.client = TestClient(app)

    def tearDown(self) -> None:
        db.DB_PATH = self._old_db_path
        candidates_router.PRIVATE_UPLOADS_DIR = self._old_uploads
        self._tmpdir.cleanup()

    def _register_and_login(self, email: str, username: str, full_name: str, password: str = "StrongPass@2026!"):
        r = self.client.post(
            "/auth/register",
            json={
                "email": email,
                "username": username,
                "full_name": full_name,
                "mobile_number": "+919876543210",
                "password": password,
                "confirm_password": password,
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        login = self.client.post("/auth/login", json={"identifier": email, "password": password})
        self.assertEqual(login.status_code, 200, login.text)
        return login.json()

    def test_registration_password_policy_and_duplicates(self) -> None:
        # Weak / short
        r = self.client.post("/auth/register", json={"email": "a@ex.com", "username": "user_a", "password": "short", "confirm_password": "short"})
        self.assertEqual(r.status_code, 400)
        # Common password
        r = self.client.post("/auth/register", json={"email": "a@ex.com", "username": "user_a", "password": "Password123!", "confirm_password": "Password123!"})
        self.assertEqual(r.status_code, 400)
        # Mismatch
        r = self.client.post("/auth/register", json={"email": "a@ex.com", "username": "user_a", "password": "StrongPass@2026!", "confirm_password": "OtherPass@2026!"})
        self.assertEqual(r.status_code, 400)
        # Valid
        s = self._register_and_login("first@example.com", "first_user", "Rohan Mehta")
        self.assertIn("access_token", s)
        # Duplicate email -> 409
        r = self.client.post("/auth/register", json={"email": "first@example.com", "username": "other_user", "password": "StrongPass@2026!", "confirm_password": "StrongPass@2026!"})
        self.assertEqual(r.status_code, 409)
        # Duplicate username -> 409
        r = self.client.post("/auth/register", json={"email": "second@example.com", "username": "first_user", "password": "StrongPass@2026!", "confirm_password": "StrongPass@2026!"})
        self.assertEqual(r.status_code, 409)

    def test_onboarding_draft_resume_after_logout_and_confirm(self) -> None:
        s1 = self._register_and_login("onboard@example.com", "onboard_u", "Sneha Kulkarni")
        h1 = {"Authorization": f"Bearer {s1['access_token']}"}

        # Initial draft is IN_PROGRESS step 1 with empty EEO
        ob0 = self.client.get("/api/candidates/me/onboarding", headers=h1).json()
        self.assertEqual(ob0["current_step"], 1)
        self.assertEqual(ob0["onboarding_status"], "IN_PROGRESS")
        self.assertEqual(ob0["eeo_declarations"], {})

        # Save draft at step 4 with steps 1,2,3 complete
        saved = self.client.put(
            "/api/candidates/me/onboarding",
            headers=h1,
            json={"current_step": 4, "completed_steps": [1, 2, 3], "optional_steps": [6, 8], "eeo_declarations": {}},
        ).json()
        self.assertEqual(saved["current_step"], 4)
        self.assertEqual(saved["completed_steps"], [1, 2, 3])

        # Add language
        lang = self.client.post("/api/candidates/me/languages", headers=h1, json={"language_name": "English", "proficiency": "Native", "is_native": True}).json()
        self.assertEqual(lang["language_name"], "English")

        # Logout revokes refresh token
        self.assertEqual(self.client.post("/auth/logout", json={"refresh_token": s1["refresh_token"]}).status_code, 200)
        self.assertEqual(self.client.post("/auth/refresh", json={"refresh_token": s1["refresh_token"]}).status_code, 401)

        # Log back in and verify draft resumed
        s2 = self.client.post("/auth/login", json={"identifier": "onboard@example.com", "password": "StrongPass@2026!"}).json()
        h2 = {"Authorization": f"Bearer {s2['access_token']}"}
        ob_resumed = self.client.get("/api/candidates/me/onboarding", headers=h2).json()
        self.assertEqual(ob_resumed["current_step"], 4)
        self.assertEqual(ob_resumed["completed_steps"], [1, 2, 3])

        # Confirm onboarding completes without requiring optional fields
        conf = self.client.post("/api/candidates/me/onboarding/confirm", headers=h2).json()
        self.assertEqual(conf["onboarding_status"], "COMPLETED")
        self.assertEqual(conf["profile_status"], "COMPLETE")

    def test_secure_upload_and_cross_candidate_isolation(self) -> None:
        sa = self._register_and_login("same.a@example.com", "same_a", "Ananya Joshi")
        sb = self._register_and_login("same.b@example.com", "same_b", "Ananya Joshi")
        ha = {"Authorization": f"Bearer {sa['access_token']}"}
        hb = {"Authorization": f"Bearer {sb['access_token']}"}

        # Reject bad extension
        bad_ext = self.client.post("/api/candidates/me/documents/upload", headers=ha, files={"file": ("malware.exe", io.BytesIO(b"MZ"), "application/octet-stream")})
        self.assertEqual(bad_ext.status_code, 400)
        # Reject fake PDF header
        fake_pdf = self.client.post("/api/candidates/me/documents/upload", headers=ha, files={"file": ("resume.pdf", io.BytesIO(b"NOTAPDF"), "application/pdf")})
        self.assertEqual(fake_pdf.status_code, 400)
        # Accept valid PDF
        up1 = self.client.post(
            "/api/candidates/me/documents/upload",
            headers=ha,
            files={"file": ("../traversal_resume.pdf", io.BytesIO(b"%PDF-1.4\n%test\n"), "application/pdf")},
            data={"document_type": "resume", "replace_primary": "false"},
        )
        self.assertEqual(up1.status_code, 200, up1.text)
        doc1 = up1.json()
        self.assertEqual(doc1["is_primary"], 1)
        self.assertTrue(doc1["secure_storage_ref"].startswith("local_private://"))

        # Upload second resume without replace_primary -> keeps first primary
        up2 = self.client.post(
            "/api/candidates/me/documents/upload",
            headers=ha,
            files={"file": ("resume_v2.pdf", io.BytesIO(b"%PDF-1.4\n%test2\n"), "application/pdf")},
            data={"document_type": "resume", "replace_primary": "false"},
        )
        self.assertEqual(up2.status_code, 200)
        self.assertEqual(up2.json()["is_primary"], 0)

        # User B cannot see or delete User A's document or language
        self.assertEqual(self.client.get("/api/candidates/me/documents", headers=hb).json()["items"], [])
        self.assertEqual(self.client.delete(f"/api/candidates/me/documents/{doc1['doc_id']}", headers=hb).status_code, 403)

    def test_security_config_fails_closed_in_production(self) -> None:
        with patch.dict(os.environ, {"SJA_ENV": "production", "SJA_SECRET_KEY": ""}, clear=False):
            with self.assertRaises(RuntimeError):
                get_security_config()
        with patch.dict(os.environ, {"SJA_ENV": "production", "SJA_SECRET_KEY": "sja-dev-secret-change-in-production-32bytes"}, clear=False):
            with self.assertRaises(RuntimeError):
                get_security_config()


if __name__ == "__main__":
    unittest.main()
