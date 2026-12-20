"""SJA-002 Review Verification Suite: Security, Data Consistency, Isolation & Full HTTP CRUD."""

from __future__ import annotations

from contextlib import closing
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import auth as auth_mod
import db
from candidate.normalization import (
    decrypt_sensitive,
    encrypt_sensitive,
    get_encryption_key_status,
)
from routers import auth as auth_router
from routers import candidates as candidates_router


class TestSJA002ReviewVerification(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._old_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmpdir.name) / "test_sja002_review.db"
        db.init_db()

        app = FastAPI()
        app.include_router(auth_router.router)
        app.include_router(candidates_router.router)
        self.client = TestClient(app)

        self.user_a = auth_mod.register_user(
            email="review.a@example.com",
            username="review_a",
            password="ValidPassword1!",
            full_name="Priya Deshmukh",
        )
        self.user_b = auth_mod.register_user(
            email="review.b@example.com",
            username="review_b",
            password="ValidPassword2!",
            full_name="Priya Deshmukh",
        )
        self.session_a = auth_mod.authenticate_user(identifier="review.a@example.com", password="ValidPassword1!")
        self.session_b = auth_mod.authenticate_user(identifier="review.b@example.com", password="ValidPassword2!")
        self.ha = {"Authorization": f"Bearer {self.session_a['access_token']}"}
        self.hb = {"Authorization": f"Bearer {self.session_b['access_token']}"}

    def tearDown(self) -> None:
        db.DB_PATH = self._old_db_path
        self._tmpdir.cleanup()

    def test_auth_disabled_suspended_lockout_and_rotation(self) -> None:
        # Scrypt hash format includes explicit params
        h = auth_mod.hash_password("SomeStrongPass1!")
        self.assertTrue(h.startswith("scrypt$16384$8$1$"))
        self.assertTrue(auth_mod.verify_password("SomeStrongPass1!", h))
        self.assertFalse(auth_mod.verify_password("WrongPass!", h))

        # Disable account A -> login, refresh, and active bearer token all rejected with 403
        with closing(sqlite3.connect(db.DB_PATH)) as conn:
            conn.execute("UPDATE users SET is_active = 0 WHERE user_id = ?", (self.user_a["user_id"],))
            conn.commit()
        self.assertEqual(self.client.get("/api/candidates/me", headers=self.ha).status_code, 403)
        with self.assertRaises(HTTPException) as ctx_login:
            auth_mod.authenticate_user(identifier="review.a@example.com", password="ValidPassword1!")
        self.assertEqual(ctx_login.exception.status_code, 403)
        with self.assertRaises(HTTPException) as ctx_ref:
            auth_mod.refresh_session(self.session_a["refresh_token"])
        self.assertEqual(ctx_ref.exception.status_code, 403)

        # Re-enable but set account_status='SUSPENDED' -> still blocked with 403
        with closing(sqlite3.connect(db.DB_PATH)) as conn:
            conn.execute("UPDATE users SET is_active = 1, account_status = 'SUSPENDED' WHERE user_id = ?", (self.user_a["user_id"],))
            conn.commit()
        self.assertEqual(self.client.get("/api/candidates/me", headers=self.ha).status_code, 403)

        # Lockout after 5 failed attempts on user B
        for _ in range(5):
            with self.assertRaises(HTTPException) as ctx:
                auth_mod.authenticate_user(identifier="review.b@example.com", password="wrong")
            self.assertEqual(ctx.exception.status_code, 401)
        with self.assertRaises(HTTPException) as ctx_lock:
            auth_mod.authenticate_user(identifier="review.b@example.com", password="ValidPassword2!")
        self.assertEqual(ctx_lock.exception.status_code, 429)

    def test_encryption_fail_closed_in_production_and_key_rotation(self) -> None:
        # Missing key in production raises RuntimeError
        with patch.dict(os.environ, {"SJA_ENV": "production", "SJA_DATA_KEY": ""}, clear=False):
            with self.assertRaises(RuntimeError):
                encrypt_sensitive("P9988776")

        # Short key in staging raises RuntimeError
        with patch.dict(os.environ, {"SJA_ENV": "staging", "SJA_DATA_KEY": "too-short"}, clear=False):
            with self.assertRaises(RuntimeError):
                encrypt_sensitive("P9988776")

        # Dev fallback string rejected in production
        with patch.dict(os.environ, {"SJA_ENV": "production", "SJA_DATA_KEY": "sja-dev-data-key-change-in-production-32b"}, clear=False):
            with self.assertRaises(RuntimeError):
                encrypt_sensitive("P9988776")

        # Rotation: encrypt with key1, decrypt with key2 + key1 in SJA_DATA_KEY_PREVIOUS
        key1 = "first-prod-key-1234567890-abcdef123456"
        key2 = "second-prod-key-0987654321-fedcba654321"
        with patch.dict(os.environ, {"SJA_ENV": "production", "SJA_DATA_KEY": key1, "SJA_DATA_KEY_PREVIOUS": ""}, clear=False):
            ct = encrypt_sensitive("P9988776")
            self.assertTrue(ct.startswith("enc1:"))
            self.assertNotIn("P9988776", ct)
            status = get_encryption_key_status()
            self.assertTrue(status["explicit_data_key_configured"])
            self.assertFalse(status["using_dev_fallback"])
            self.assertFalse(status["production_ready"])
            self.assertNotIn(key1, str(status))

        with patch.dict(os.environ, {"SJA_ENV": "production", "SJA_DATA_KEY": key2, "SJA_DATA_KEY_PREVIOUS": key1}, clear=False):
            self.assertEqual(decrypt_sensitive(ct), "P9988776")

    def test_education_and_employment_canonical_fact_lifecycle_consistency(self) -> None:
        # 1. Create education & generate canonical facts
        edu = self.client.post(
            "/api/candidates/me/education",
            headers=self.ha,
            json={
                "qualification": "B.E.",
                "degree": "Bachelor of Engineering",
                "specialization": "Mechanical Engineering",
                "institution": "Pune University",
                "completion_status": "completed",
            },
        ).json()
        synced = self.client.post(f"/api/candidates/me/education/{edu['record_id']}/sync-facts", headers=self.ha).json()["items"]
        spec_fact = next(f for f in synced if f["canonical_key"] == "specialization")
        self.assertEqual(spec_fact["fact_value"], "Mechanical Engineering")

        # 2. Add alias and representation
        self.assertEqual(
            self.client.post(f"/api/candidates/me/facts/{spec_fact['fact_id']}/aliases", headers=self.ha, json={"alias": "Branch of Study"}).status_code,
            200,
        )
        rep = self.client.post(
            f"/api/candidates/me/facts/{spec_fact['fact_id']}/representations",
            headers=self.ha,
            json={"representation_type": "short_code", "representation_value": "MECH", "control_type": "SELECT"},
        ).json()
        # Mark representation verified=1 explicitly to test invalidation
        with closing(sqlite3.connect(db.DB_PATH)) as conn:
            conn.execute("UPDATE fact_representations SET verified = 1 WHERE id = ?", (rep["id"],))
            conn.commit()

        # 3. Update education record -> canonical facts refresh & obsolete representation becomes stale (verified=0)
        upd = self.client.put(
            f"/api/candidates/me/education/{edu['record_id']}",
            headers=self.ha,
            json={
                "qualification": "B.E.",
                "degree": "Bachelor of Engineering",
                "specialization": "Computer Engineering",
                "institution": "Pune University",
                "completion_status": "completed",
            },
        )
        self.assertEqual(upd.status_code, 200)
        facts_after_upd = {f["canonical_key"]: f for f in self.client.get("/api/candidates/me/facts", headers=self.ha).json()["items"]}
        self.assertEqual(facts_after_upd["specialization"]["fact_value"], "Computer Engineering")
        reps_after_upd = self.client.get(f"/api/candidates/me/facts/{spec_fact['fact_id']}/representations", headers=self.ha).json()["items"]
        self.assertEqual(reps_after_upd[0]["verified"], 0)
        self.assertEqual(reps_after_upd[0]["source"], "stale_after_source_update")

        # 4. Delete education record -> no silently usable orphan facts remain; audit history retained
        self.assertEqual(self.client.delete(f"/api/candidates/me/education/{edu['record_id']}", headers=self.ha).status_code, 200)
        facts_after_del = {f["canonical_key"]: f for f in self.client.get("/api/candidates/me/facts", headers=self.ha).json()["items"]}
        self.assertEqual(facts_after_del["specialization"]["verification_status"], "MISSING")
        self.assertEqual(facts_after_del["specialization"]["verified"], 0)
        self.assertEqual(facts_after_del["specialization"]["fact_value"], "")
        reps_after_del = self.client.get(f"/api/candidates/me/facts/{spec_fact['fact_id']}/representations", headers=self.ha).json()["items"]
        self.assertEqual(reps_after_del[0]["source"], "stale_source_deleted")
        with closing(sqlite3.connect(db.DB_PATH)) as conn:
            hist = conn.execute("SELECT COUNT(*) FROM verification_history WHERE fact_id = ? AND new_status = 'MISSING'", (spec_fact["fact_id"],)).fetchone()[0]
            self.assertGreaterEqual(hist, 1)

        # 5. Employment lifecycle: create -> sync -> update -> delete (project preserved, facts invalidated)
        emp = self.client.post(
            "/api/candidates/me/employment",
            headers=self.ha,
            json={"employer_name": "Alpha Corp", "job_title": "DevOps Engineer", "start_date": "2022-01-01", "is_current": True},
        ).json()
        self.client.post(
            f"/api/candidates/me/employment/{emp['record_id']}/projects",
            headers=self.ha,
            json={"project_name": "K8s Platform", "client_name": "Acme Bank", "technologies": ["Kubernetes"]},
        )
        emp_facts = self.client.post(f"/api/candidates/me/employment/{emp['record_id']}/sync-facts", headers=self.ha).json()["items"]
        emp_keys = {f["canonical_key"]: f for f in emp_facts}
        self.assertEqual(emp_keys["current_employer"]["fact_value"], "Alpha Corp")

        self.client.put(
            f"/api/candidates/me/employment/{emp['record_id']}",
            headers=self.ha,
            json={"employer_name": "Omega Systems", "job_title": "Principal SRE", "start_date": "2022-01-01", "is_current": True},
        )
        facts_emp_upd = {f["canonical_key"]: f for f in self.client.get("/api/candidates/me/facts", headers=self.ha).json()["items"]}
        self.assertEqual(facts_emp_upd["current_employer"]["fact_value"], "Omega Systems")
        self.assertEqual(facts_emp_upd["current_job_title"]["fact_value"], "Principal SRE")

        self.assertEqual(self.client.delete(f"/api/candidates/me/employment/{emp['record_id']}", headers=self.ha).status_code, 200)
        facts_emp_del = {f["canonical_key"]: f for f in self.client.get("/api/candidates/me/facts", headers=self.ha).json()["items"]}
        self.assertEqual(facts_emp_del["current_employer"]["verification_status"], "MISSING")
        self.assertEqual(facts_emp_del["current_employer"]["fact_value"], "")
        with closing(sqlite3.connect(db.DB_PATH)) as conn:
            prj_emp = conn.execute("SELECT employment_id FROM employment_projects WHERE project_name = 'K8s Platform'").fetchone()[0]
            self.assertIsNone(prj_emp)

    def test_full_http_crud_matrix_and_cross_candidate_isolation(self) -> None:
        # Unauthenticated -> 401
        self.assertEqual(self.client.get("/api/candidates/me").status_code, 401)
        self.assertEqual(self.client.get("/api/candidates/me", headers={"Authorization": "Bearer invalid"}).status_code, 401)

        # Contacts, addresses, preferences, availability, compensation
        self.assertEqual(self.client.post("/api/candidates/me/contacts", headers=self.ha, json={"contact_type": "email", "contact_value": "priya@example.com", "is_primary": True}).status_code, 200)
        self.assertEqual(self.client.post("/api/candidates/me/contacts", headers=self.ha, json={"contact_type": "email", "contact_value": "bad-email"}).status_code, 400)
        self.assertEqual(self.client.post("/api/candidates/me/addresses", headers=self.ha, json={"address_type": "current", "city": "Pune", "country": "IN", "is_primary": True}).status_code, 200)
        self.assertEqual(self.client.put("/api/candidates/me/preferences", headers=self.ha, json={"pref_domain": "preferred_location", "values": ["Pune", "Remote"]}).status_code, 200)
        self.assertEqual(self.client.put("/api/candidates/me/availability", headers=self.ha, json={"notice_period_value": 30, "notice_period_unit": "days", "employment_status": "employed"}).status_code, 200)
        self.assertEqual(self.client.put("/api/candidates/me/compensation", headers=self.ha, json={"current_amount": 18, "expected_amount": 24, "currency": "INR", "period": "annual"}).status_code, 200)
        self.assertEqual(self.client.put("/api/candidates/me/compensation", headers=self.ha, json={"current_amount": 18, "currency": "", "period": "annual"}).status_code, 400)

        # Passport & visa isolation (masked only, never ciphertext)
        p_a = self.client.post("/api/candidates/me/passports", headers=self.ha, json={"has_passport": True, "holder_name": "Priya Deshmukh", "passport_number": "K8765432", "issuing_country": "India"}).json()
        self.assertEqual(p_a["passport_number_masked"], "****5432")
        self.assertNotIn("passport_number_encrypted", p_a)
        v_a = self.client.post("/api/candidates/me/visas", headers=self.ha, json={"has_visa": True, "visa_country": "Germany", "visa_type": "Blue Card", "visa_status": "active"}).json()
        # User B before profile creation -> 404 rejected (zero data leaked)
        self.assertEqual(self.client.get(f"/api/candidates/me/passports/{p_a['passport_id']}", headers=self.hb).status_code, 404)
        # Initialize User B profile -> cross-candidate requests return 403
        self.assertEqual(self.client.get("/api/candidates/me", headers=self.hb).status_code, 200)
        self.assertEqual(self.client.get(f"/api/candidates/me/passports/{p_a['passport_id']}", headers=self.hb).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/candidates/me/passports/{p_a['passport_id']}", headers=self.hb).status_code, 403)
        self.assertEqual(self.client.get(f"/api/candidates/me/visas/{v_a['visa_id']}", headers=self.hb).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/candidates/me/visas/{v_a['visa_id']}", headers=self.hb).status_code, 403)
        self.assertEqual(self.client.get("/api/candidates/me/passports", headers=self.hb).json()["items"], [])
        self.assertEqual(self.client.get("/api/candidates/me/visas", headers=self.hb).json()["items"], [])

        # Work auth non-inference
        self.assertEqual(self.client.get("/api/candidates/me/work-authorization/Germany", headers=self.ha).json()["verification_status"], "MISSING")
        self.assertEqual(self.client.put("/api/candidates/me/work-authorization", headers=self.ha, json={"country": "India", "authorization_status": "authorized", "requires_sponsorship": False}).status_code, 200)
        self.assertEqual(self.client.get("/api/candidates/me/work-authorization/India", headers=self.hb).json()["verification_status"], "MISSING")

        # Education, employment, project, skill, cert, document, fact cross-candidate 403 checks
        edu_a = self.client.post("/api/candidates/me/education", headers=self.ha, json={"qualification": "B.Tech", "degree": "B.Tech", "institution": "COEP"}).json()
        emp_a = self.client.post("/api/candidates/me/employment", headers=self.ha, json={"employer_name": "TechCorp", "job_title": "SRE", "start_date": "2021-01-01"}).json()
        skl_a = self.client.post("/api/candidates/me/skills", headers=self.ha, json={"skill_name": "AWS", "experience_years": 4}).json()
        crt_a = self.client.post("/api/candidates/me/certifications", headers=self.ha, json={"certification_name": "CKA", "issuing_organization": "CNCF"}).json()
        doc_a = self.client.post("/api/candidates/me/documents", headers=self.ha, json={"document_type": "resume", "original_filename": "priya.pdf", "secure_storage_ref": "vault://a/priya.pdf"}).json()
        fct_a = self.client.post("/api/candidates/me/facts", headers=self.ha, json={"canonical_key": "notice_days", "value": "30", "value_type": "integer"}).json()

        self.assertEqual(self.client.get(f"/api/candidates/me/education/{edu_a['record_id']}", headers=self.hb).status_code, 403)
        self.assertEqual(self.client.put(f"/api/candidates/me/education/{edu_a['record_id']}", headers=self.hb, json={"institution": "Hacked"}).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/candidates/me/education/{edu_a['record_id']}", headers=self.hb).status_code, 403)
        self.assertEqual(self.client.put(f"/api/candidates/me/employment/{emp_a['record_id']}", headers=self.hb, json={"employer_name": "Hacked", "job_title": "X"}).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/candidates/me/employment/{emp_a['record_id']}", headers=self.hb).status_code, 403)
        self.assertEqual(self.client.get(f"/api/candidates/me/employment/{emp_a['record_id']}/projects", headers=self.hb).status_code, 403)
        self.assertEqual(self.client.post(f"/api/candidates/me/employment/{emp_a['record_id']}/projects", headers=self.hb, json={"project_name": "X"}).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/candidates/me/skills/{skl_a['evidence_id']}", headers=self.hb).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/candidates/me/certifications/{crt_a['certification_id']}", headers=self.hb).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/candidates/me/documents/{doc_a['doc_id']}", headers=self.hb).status_code, 403)
        self.assertEqual(self.client.post(f"/api/candidates/me/facts/{fct_a['fact_id']}/aliases", headers=self.hb, json={"alias": "spoof"}).status_code, 403)
        self.assertEqual(self.client.get(f"/api/candidates/me/facts/{fct_a['fact_id']}/representations", headers=self.hb).status_code, 403)
        self.assertEqual(self.client.post(f"/api/candidates/me/facts/{fct_a['fact_id']}/representations", headers=self.hb, json={"representation_type": "x", "representation_value": "y"}).status_code, 403)
        self.assertEqual(self.client.post(f"/api/candidates/me/facts/{fct_a['fact_id']}/verify", headers=self.hb, json={"new_status": "VERIFIED"}).status_code, 403)

        # User A verify + data quality works cleanly
        self.assertEqual(self.client.post(f"/api/candidates/me/facts/{fct_a['fact_id']}/verify", headers=self.ha, json={"new_status": "VERIFIED"}).status_code, 200)
        self.assertEqual(self.client.post(f"/api/candidates/me/facts/{fct_a['fact_id']}/verify", headers=self.ha, json={"new_status": "INVALID_STATUS"}).status_code, 400)
        dq_a = self.client.get("/api/candidates/me/data-quality", headers=self.ha).json()
        self.assertEqual(dq_a["counts"]["VERIFIED"], 1)
        dq_b = self.client.get("/api/candidates/me/data-quality", headers=self.hb).json()
        self.assertEqual(dq_b["counts"]["VERIFIED"], 0)


if __name__ == "__main__":
    unittest.main()
