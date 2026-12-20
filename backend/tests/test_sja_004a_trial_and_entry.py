"""SJA-004A Tests: Registration Gate, Onboarding Gate, UTC 7-Day Trial Lifecycle & Concurrency."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import shutil
import sqlite3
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
from candidate.trial_service import get_trial_duration_days
from migrations.sja_004_trial_entitlement import apply_sja_004a_migration
from routers import auth as auth_router
from routers import candidates as candidates_router
from routers import trial as trial_router


class TestSJA004ATrialLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._old_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmpdir.name) / "test_sja004a.db"
        db.init_db()

        app = FastAPI()
        app.include_router(auth_router.router)
        app.include_router(candidates_router.router)
        app.include_router(trial_router.router)
        self.client = TestClient(app)

    def tearDown(self) -> None:
        db.DB_PATH = self._old_db_path
        self._tmpdir.cleanup()

    def _register_and_login(self, email: str, username: str, full_name: str, password: str = "StrongPass@2026!"):
        reg = self.client.post(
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
        self.assertEqual(reg.status_code, 200, reg.text)
        tok = self.client.post("/auth/login", json={"identifier": email, "password": password})
        self.assertEqual(tok.status_code, 200, tok.text)
        return tok.json()

    def test_registration_does_not_start_trial_and_incomplete_onboarding_blocked(self) -> None:
        # Unauthenticated rejected
        self.assertEqual(self.client.get("/api/trial/status").status_code, 401)
        self.assertEqual(self.client.post("/api/trial/activate").status_code, 401)

        s = self._register_and_login("trial.a@example.com", "trial_a", "Vikram Rao")
        h = {"Authorization": f"Bearer {s['access_token']}"}

        # Registration alone leaves trial NOT_STARTED and ineligible
        st = self.client.get("/api/trial/status", headers=h).json()
        self.assertEqual(st["trial_status"], "NOT_STARTED")
        self.assertFalse(st["eligibility"]["eligible"])
        self.assertFalse(st["eligibility"]["onboarding_completed"])

        # Cannot activate before onboarding is confirmed
        act_fail = self.client.post("/api/trial/activate", headers=h)
        self.assertEqual(act_fail.status_code, 400)

        # Even if onboarding_status is saved without confirm endpoint (no confirmed_at), still blocked
        self.client.put(
            "/api/candidates/me/onboarding",
            headers=h,
            json={"current_step": 9, "completed_steps": [1, 2], "onboarding_status": "COMPLETED"},
        )
        act_unconfirmed = self.client.post("/api/trial/activate", headers=h)
        self.assertEqual(act_unconfirmed.status_code, 400)

    def test_confirmed_onboarding_activates_7day_utc_trial_idempotently(self) -> None:
        sa = self._register_and_login("same.v1@example.com", "vikram_1", "Vikram Rao")
        sb = self._register_and_login("same.v2@example.com", "vikram_2", "Vikram Rao")
        ha = {"Authorization": f"Bearer {sa['access_token']}"}
        hb = {"Authorization": f"Bearer {sb['access_token']}"}

        # Confirm onboarding for A (optional demographics/references omitted)
        self.assertEqual(self.client.post("/api/candidates/me/onboarding/confirm", headers=ha).status_code, 200)

        # Client tries to spoof candidate_id and expires_at -> ignored
        act1 = self.client.post(
            "/api/trial/activate",
            headers=ha,
            json={"candidate_id": "cand_spoofed", "expires_at": "2099-01-01T00:00:00Z"},
        )
        self.assertEqual(act1.status_code, 200, act1.text)
        d1 = act1.json()
        self.assertEqual(d1["trial_status"], "ACTIVE")
        self.assertEqual(d1["duration_days"], 7)
        self.assertTrue(d1["activated_at"].endswith("Z"))
        self.assertTrue(d1["expires_at"].endswith("Z"))

        t_act = datetime.fromisoformat(d1["activated_at"].replace("Z", "+00:00"))
        t_exp = datetime.fromisoformat(d1["expires_at"].replace("Z", "+00:00"))
        self.assertEqual(t_exp - t_act, timedelta(days=7))

        # Repeated activation is idempotent — same timestamps & trial_id
        act2 = self.client.post("/api/trial/activate", headers=ha).json()
        self.assertEqual(act2["trial_id"], d1["trial_id"])
        self.assertEqual(act2["activated_at"], d1["activated_at"])
        self.assertEqual(act2["expires_at"], d1["expires_at"])

        # Account B with identical name remains completely isolated (NOT_STARTED)
        sb_status = self.client.get("/api/trial/status", headers=hb).json()
        self.assertEqual(sb_status["trial_status"], "NOT_STARTED")
        self.assertNotEqual(sb_status["candidate_id"], d1["candidate_id"])

    def test_concurrent_activation_creates_single_trial_and_expiry_enforced(self) -> None:
        s = self._register_and_login("conc@example.com", "conc_u", "Meera Nair")
        h = {"Authorization": f"Bearer {s['access_token']}"}
        self.assertEqual(self.client.post("/api/candidates/me/onboarding/confirm", headers=h).status_code, 200)

        def _hit():
            return self.client.post("/api/trial/activate", headers=h)

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: _hit(), range(6)))

        self.assertTrue(all(r.status_code == 200 for r in results), [r.text for r in results])
        trial_ids = {r.json()["trial_id"] for r in results}
        self.assertEqual(len(trial_ids), 1)

        # Simulate elapsed 7 days -> status transitions to EXPIRED and reactivation is blocked (409)
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with closing(sqlite3.connect(db.DB_PATH)) as conn:
            conn.execute("UPDATE candidate_trials SET expires_at = ?", (past,))
            conn.commit()

        expired = self.client.get("/api/trial/status", headers=h).json()
        self.assertEqual(expired["trial_status"], "EXPIRED")
        self.assertEqual(expired["remaining_seconds"], 0)
        self.assertEqual(self.client.post("/api/trial/activate", headers=h).status_code, 409)

    def test_sja004a_migration_safe_copy_and_idempotent(self) -> None:
        real_db = BACKEND_DIR / "naukri_applier.db"
        if not real_db.exists():
            self.skipTest("Live DB not present")
        safe_copy = Path(self._tmpdir.name) / "real_copy_004a.db"
        shutil.copy2(real_db, safe_copy)

        with closing(sqlite3.connect(safe_copy)) as conn:
            before_counts = {
                r[0]: conn.execute(f"SELECT COUNT(*) FROM [{r[0]}]").fetchone()[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
            }
            from migrations.sja_002_candidate_foundation import apply_sja_002_migration
            from migrations.sja_003_onboarding import apply_sja_003_migration

            apply_sja_002_migration(conn)
            apply_sja_003_migration(conn)
            apply_sja_004a_migration(conn)
            apply_sja_004a_migration(conn)  # idempotent rerun
            conn.commit()

            for tbl, cnt in before_counts.items():
                if tbl == "schema_migrations":
                    self.assertGreaterEqual(conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0], cnt)
                else:
                    self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM [{tbl}]").fetchone()[0], cnt)
            self.assertIsNotNone(conn.execute("SELECT 1 FROM schema_migrations WHERE version = 'sja_004a_v1'").fetchone())
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_production_staging_trial_duration_guard_and_auth_me_full_name(self) -> None:
        # Production/staging enforce 7 days and fail closed on overrides
        for env_name in ("production", "prod", "staging"):
            with patch.dict(os.environ, {"SJA_ENV": env_name, "SJA_TRIAL_DURATION_DAYS": ""}, clear=False):
                self.assertEqual(get_trial_duration_days(), 7)
            with patch.dict(os.environ, {"SJA_ENV": env_name, "SJA_TRIAL_DURATION_DAYS": "7"}, clear=False):
                self.assertEqual(get_trial_duration_days(), 7)
            for bad in ("14", "1", "0", "abc"):
                with patch.dict(os.environ, {"SJA_ENV": env_name, "SJA_TRIAL_DURATION_DAYS": bad}, clear=False):
                    with self.assertRaises(RuntimeError):
                        get_trial_duration_days()

        # Development allows configurable positive override and falls back cleanly on invalid
        with patch.dict(os.environ, {"SJA_ENV": "development", "SJA_TRIAL_DURATION_DAYS": "3"}, clear=False):
            self.assertEqual(get_trial_duration_days(), 3)
        with patch.dict(os.environ, {"SJA_ENV": "development", "SJA_TRIAL_DURATION_DAYS": "not-int"}, clear=False):
            self.assertEqual(get_trial_duration_days(), 7)

        # /auth/me returns persisted full_name (and preserves username fallback)
        s = self._register_and_login("me.name@example.com", "me_name_u", "Aditi Verma")
        me = self.client.get("/auth/me", headers={"Authorization": f"Bearer {s['access_token']}"})
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["user"]["full_name"], "Aditi Verma")
        self.assertEqual(me.json()["user"]["username"], "me_name_u")


if __name__ == "__main__":
    unittest.main()
