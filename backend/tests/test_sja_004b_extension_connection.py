"""SJA-004B Tests: Extension Handoff, Replay/Expiry Protection, Isolation & Session Lifecycle."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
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
from routers import auth as auth_router
from routers import candidates as candidates_router
from routers import extension as extension_router


class TestSJA004BExtensionConnection(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._old_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmpdir.name) / "test_sja004b.db"
        db.init_db()

        app = FastAPI()
        app.include_router(auth_router.router)
        app.include_router(candidates_router.router)
        app.include_router(extension_router.router)
        self.client = TestClient(app)

    def tearDown(self) -> None:
        db.DB_PATH = self._old_db_path
        self._tmpdir.cleanup()

    def _register_and_login(self, email: str, username: str, full_name: str, password: str = "StrongPass@2026!"):
        self.assertEqual(
            self.client.post(
                "/auth/register",
                json={
                    "email": email,
                    "username": username,
                    "full_name": full_name,
                    "password": password,
                    "confirm_password": password,
                },
            ).status_code,
            200,
        )
        r = self.client.post("/auth/login", json={"identifier": email, "password": password})
        self.assertEqual(r.status_code, 200)
        return r.json()

    def test_unauthenticated_rejected_and_hashed_storage(self) -> None:
        self.assertEqual(self.client.post("/api/extension/connect/request").status_code, 401)
        self.assertEqual(self.client.get("/api/extension/status").status_code, 401)
        self.assertEqual(self.client.get("/api/extension/me").status_code, 401)

        s = self._register_and_login("ext.a@example.com", "ext_a", "Kiran Patel")
        h = {"Authorization": f"Bearer {s['access_token']}"}
        req = self.client.post("/api/extension/connect/request", headers=h).json()
        raw_code = req["handoff_code"]

        # Plaintext code must NOT be stored in DB
        with closing(sqlite3.connect(db.DB_PATH)) as conn:
            row = conn.execute("SELECT code_hash FROM extension_handoff_codes WHERE code_id = ?", (req["code_id"],)).fetchone()
            self.assertIsNotNone(row)
            self.assertNotEqual(row[0], raw_code)

        comp = self.client.post("/api/extension/connect/complete", json={"handoff_code": raw_code}).json()
        ext_tok = comp["extension_token"]
        with closing(sqlite3.connect(db.DB_PATH)) as conn:
            srow = conn.execute("SELECT session_token_hash FROM extension_sessions WHERE session_id = ?", (comp["session_id"],)).fetchone()
            self.assertNotEqual(srow[0], ext_tok)

    def test_identical_names_isolation_and_cross_user_disconnect_denied(self) -> None:
        sa = self._register_and_login("kiran.1@example.com", "kiran_1", "Kiran Patel")
        sb = self._register_and_login("kiran.2@example.com", "kiran_2", "Kiran Patel")
        ha = {"Authorization": f"Bearer {sa['access_token']}"}
        hb = {"Authorization": f"Bearer {sb['access_token']}"}

        code_a = self.client.post("/api/extension/connect/request", headers=ha).json()["handoff_code"]
        comp_a = self.client.post("/api/extension/connect/complete", json={"handoff_code": code_a}).json()
        ext_a = {"Authorization": f"Bearer {comp_a['extension_token']}"}

        me_a = self.client.get("/api/extension/me", headers=ext_a).json()
        self.assertEqual(me_a["email"], "kiran.1@example.com")
        self.assertEqual(me_a["user_id"], sa["user"]["user_id"])

        # User B cannot see or disconnect User A's session
        self.assertEqual(self.client.get("/api/extension/status", headers=hb).json()["connection_status"], "NOT_CONNECTED")
        self.assertEqual(
            self.client.post("/api/extension/disconnect", headers=hb, json={"session_id": comp_a["session_id"]}).status_code,
            403,
        )

    def test_replay_expiry_and_concurrent_handoff_protection(self) -> None:
        s = self._register_and_login("conc.ext@example.com", "conc_ext", "Neha Kulkarni")
        h = {"Authorization": f"Bearer {s['access_token']}"}

        # Expired handoff code rejected
        c_exp = self.client.post("/api/extension/connect/request", headers=h).json()
        past = (datetime.now(timezone.utc) - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with closing(sqlite3.connect(db.DB_PATH)) as conn:
            conn.execute("UPDATE extension_handoff_codes SET expires_at = ? WHERE code_id = ?", (past, c_exp["code_id"]))
            conn.commit()
        self.assertEqual(self.client.post("/api/extension/connect/complete", json={"handoff_code": c_exp["handoff_code"]}).status_code, 400)

        # Concurrent consumption of single-use code -> exactly 1 succeeds (200), others get 409
        c_race = self.client.post("/api/extension/connect/request", headers=h).json()["handoff_code"]
        with ThreadPoolExecutor(max_workers=4) as pool:
            res = list(pool.map(lambda _: self.client.post("/api/extension/connect/complete", json={"handoff_code": c_race}), range(5)))
        codes = [r.status_code for r in res]
        self.assertEqual(codes.count(200), 1, codes)
        self.assertEqual(codes.count(409), 4, codes)

        # Replay rejected (409)
        self.assertEqual(self.client.post("/api/extension/connect/complete", json={"handoff_code": c_race}).status_code, 409)

    def test_disconnect_expired_session_and_reconnect_lifecycle(self) -> None:
        s = self._register_and_login("life.ext@example.com", "life_ext", "Ritu Sharma")
        h = {"Authorization": f"Bearer {s['access_token']}"}

        c1 = self.client.post("/api/extension/connect/request", headers=h).json()["handoff_code"]
        comp1 = self.client.post("/api/extension/connect/complete", json={"handoff_code": c1}).json()
        ext1 = {"Authorization": f"Bearer {comp1['extension_token']}"}
        self.assertEqual(self.client.post("/api/extension/heartbeat", headers=ext1).status_code, 200)

        # Disconnect revokes access immediately
        disc = self.client.post("/api/extension/disconnect", headers=h).json()
        self.assertEqual(disc["connection_status"], "DISCONNECTED")
        self.assertEqual(self.client.get("/api/extension/me", headers=ext1).status_code, 401)

        # Reconnect creates new CONNECTED session
        c2 = self.client.post("/api/extension/connect/request", headers=h).json()["handoff_code"]
        comp2 = self.client.post("/api/extension/connect/complete", json={"handoff_code": c2}).json()
        ext2 = {"Authorization": f"Bearer {comp2['extension_token']}"}
        self.assertEqual(self.client.get("/api/extension/me", headers=ext2).status_code, 200)

        # Expired session cannot authenticate
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with closing(sqlite3.connect(db.DB_PATH)) as conn:
            conn.execute("UPDATE extension_sessions SET expires_at = ? WHERE session_id = ?", (past, comp2["session_id"]))
            conn.commit()
        self.assertEqual(self.client.get("/api/extension/me", headers=ext2).status_code, 401)
        self.assertEqual(self.client.get("/api/extension/status", headers=h).json()["connection_status"], "EXPIRED")


if __name__ == "__main__":
    unittest.main()
