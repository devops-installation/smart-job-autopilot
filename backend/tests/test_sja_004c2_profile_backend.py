"""SJA-004C2 Tests: Extended 9-Section Profile Backend, References, Ordering, Streaming Video & Completion."""

from __future__ import annotations

from contextlib import closing
import io
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import db
from migrations.sja_004c_profile_expansion import apply_sja_004c_migration
from routers import auth as auth_router
from routers import candidates as candidates_router
from routers import candidates_ext as candidates_ext_router


class TestSJA004C2ProfileBackend(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._old_db_path = db.DB_PATH
        self._old_up1 = candidates_router.PRIVATE_UPLOADS_DIR
        self._old_up2 = candidates_ext_router.PRIVATE_UPLOADS_DIR
        db.DB_PATH = Path(self._tmpdir.name) / "test_sja004c2.db"
        up_dir = Path(self._tmpdir.name) / "private_uploads"
        candidates_router.PRIVATE_UPLOADS_DIR = up_dir
        candidates_ext_router.PRIVATE_UPLOADS_DIR = up_dir
        db.init_db()

        app = FastAPI()
        app.include_router(auth_router.router)
        app.include_router(candidates_ext_router.router)
        app.include_router(candidates_router.router)
        self.client = TestClient(app)

        self.ha = self._reg_login("c2.a@example.com", "c2_user_a", "Devika Rao")
        self.hb = self._reg_login("c2.b@example.com", "c2_user_b", "Devika Rao")

    def tearDown(self) -> None:
        db.DB_PATH = self._old_db_path
        candidates_router.PRIVATE_UPLOADS_DIR = self._old_up1
        candidates_ext_router.PRIVATE_UPLOADS_DIR = self._old_up2
        self._tmpdir.cleanup()

    def _reg_login(self, email: str, username: str, full_name: str):
        pw = "StrongPass@2026!"
        self.assertEqual(
            self.client.post("/auth/register", json={"email": email, "username": username, "full_name": full_name, "password": pw, "confirm_password": pw}).status_code,
            200,
        )
        tok = self.client.post("/auth/login", json={"identifier": email, "password": pw}).json()["access_token"]
        return {"Authorization": f"Bearer {tok}"}

    def test_extended_profile_contacts_links_and_limits(self) -> None:
        r = self.client.put(
            "/api/candidates/me/extended",
            headers=self.ha,
            json={"timezone": "Asia/Kolkata", "headline": "Senior Cloud Engineer", "about_you": "Focused on Kubernetes.", "include_photo_in_applications": True, "send_cover_letter": True},
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["headline"], "Senior Cloud Engineer")
        self.assertEqual(r.json()["include_photo_in_applications"], 1)

        # Length limits enforced
        self.assertEqual(self.client.put("/api/candidates/me/extended", headers=self.ha, json={"about_you": "x" * 3001}).status_code, 400)
        self.assertEqual(self.client.put("/api/candidates/me/extended", headers=self.ha, json={"cover_letter_template": "y" * 5001}).status_code, 400)

        # Contact/link update + cross-user denial
        cnt = self.client.post("/api/candidates/me/contacts", headers=self.ha, json={"contact_type": "portfolio", "contact_value": "https://example.dev"}).json()
        upd = self.client.put(f"/api/candidates/me/contacts/{cnt['contact_id']}", headers=self.ha, json={"link_label": "Personal Site"})
        self.assertEqual(upd.status_code, 200)
        self.assertEqual(upd.json()["link_label"], "Personal Site")
        self.assertEqual(self.client.put(f"/api/candidates/me/contacts/{cnt['contact_id']}", headers=self.hb, json={"link_label": "Hacked"}).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/candidates/me/contacts/{cnt['contact_id']}", headers=self.hb).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/candidates/me/contacts/{cnt['contact_id']}", headers=self.ha).status_code, 200)

    def test_references_crud_and_isolation(self) -> None:
        self.assertEqual(self.client.post("/api/candidates/me/references", headers=self.ha, json={"name": " "}).status_code, 400)
        ref = self.client.post(
            "/api/candidates/me/references",
            headers=self.ha,
            json={"reference_type": "professional", "name": "Manager One", "company": "Acme", "designation": "VP Eng"},
        )
        self.assertEqual(ref.status_code, 200)
        rid = ref.json()["reference_id"]
        self.assertEqual(self.client.get("/api/candidates/me/references", headers=self.hb).json()["items"], [])
        self.assertEqual(self.client.put(f"/api/candidates/me/references/{rid}", headers=self.hb, json={"name": "Spoof"}).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/candidates/me/references/{rid}", headers=self.hb).status_code, 403)
        self.assertEqual(self.client.put(f"/api/candidates/me/references/{rid}", headers=self.ha, json={"name": "Manager Updated", "company": "Acme"}).status_code, 200)
        self.assertEqual(self.client.delete(f"/api/candidates/me/references/{rid}", headers=self.ha).status_code, 200)

    def test_reorder_documents_download_video_workprefs_demographics_completion(self) -> None:
        # Education reorder
        e1 = self.client.post("/api/candidates/me/education", headers=self.ha, json={"qualification": "B.E.", "degree": "B.E.", "institution": "Uni A"}).json()
        e2 = self.client.post("/api/candidates/me/education", headers=self.ha, json={"qualification": "M.Tech", "degree": "M.Tech", "institution": "Uni B"}).json()
        self.assertEqual(self.client.put("/api/candidates/me/education/reorder", headers=self.ha, json={"ordered_ids": [e2["record_id"], e1["record_id"]]}).status_code, 200)

        # Resume upload, primary toggle, authorized download, cross-user 403
        d1 = self.client.post("/api/candidates/me/documents/upload", headers=self.ha, files={"file": ("cv1.pdf", io.BytesIO(b"%PDF-1.4\n1\n"), "application/pdf")}).json()
        d2 = self.client.post("/api/candidates/me/documents/upload", headers=self.ha, files={"file": ("cv2.pdf", io.BytesIO(b"%PDF-1.4\n2\n"), "application/pdf")}).json()
        self.assertEqual(self.client.put(f"/api/candidates/me/documents/{d2['doc_id']}/primary", headers=self.hb).status_code, 403)
        self.assertEqual(self.client.put(f"/api/candidates/me/documents/{d2['doc_id']}/primary", headers=self.ha).json()["is_primary"], 1)
        self.assertEqual(self.client.get(f"/api/candidates/me/documents/{d1['doc_id']}/download", headers=self.ha).status_code, 200)
        self.assertEqual(self.client.get(f"/api/candidates/me/documents/{d1['doc_id']}/download", headers=self.hb).status_code, 403)

        # Streaming video upload
        self.assertEqual(self.client.post("/api/candidates/me/documents/upload-video", headers=self.ha, files={"file": ("bad.exe", io.BytesIO(b"MZ"), "application/octet-stream")}).status_code, 400)
        vid = self.client.post("/api/candidates/me/documents/upload-video", headers=self.ha, files={"file": ("intro.mp4", io.BytesIO(b"\x00\x00\x00\x18ftypmp42"), "video/mp4")})
        self.assertEqual(vid.status_code, 200)

        # Work preferences extended & demographics withdrawal
        wp = self.client.put("/api/candidates/me/work-preferences-ext", headers=self.ha, json={"security_clearance": "None", "willing_to_relocate": "Yes", "no_work_authorization": False})
        self.assertEqual(wp.status_code, 200)
        self.client.put("/api/candidates/me/onboarding", headers=self.ha, json={"current_step": 9, "eeo_declarations": {"gender": "Prefer not to say"}})
        self.assertEqual(self.client.delete("/api/candidates/me/demographics", headers=self.ha).json()["eeo_declarations"], {})

        # Dynamic completion breakdown
        comp = self.client.get("/api/candidates/me/completion", headers=self.ha).json()
        self.assertIn("components", comp)
        self.assertTrue(comp["components"]["education_or_experience"])
        self.assertTrue(comp["components"]["documents"])
        self.assertTrue(comp["components"]["work_preferences"])

    def test_sja004c_migration_safe_copy_idempotent(self) -> None:
        real_db = BACKEND_DIR / "naukri_applier.db"
        if not real_db.exists():
            self.skipTest("Live DB missing")
        safe_copy = Path(self._tmpdir.name) / "real_copy_c2.db"
        shutil.copy2(real_db, safe_copy)
        with closing(sqlite3.connect(safe_copy)) as conn:
            before = {
                r[0]: conn.execute(f"SELECT COUNT(*) FROM [{r[0]}]").fetchone()[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
            }
            apply_sja_004c_migration(conn)
            rep2 = apply_sja_004c_migration(conn)
            self.assertEqual(rep2["columns_added"], [])
            conn.commit()
            for tbl, cnt in before.items():
                if tbl != "schema_migrations":
                    self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM [{tbl}]").fetchone()[0], cnt)
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])


if __name__ == "__main__":
    unittest.main()
