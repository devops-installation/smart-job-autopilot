"""Comprehensive tests for SJA-002: Unified Candidate Data Foundation, Identity & Canonical Profile Model."""

from __future__ import annotations

from contextlib import closing
from datetime import date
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

import auth as auth_mod
import db
from candidate.normalization import (
    calculate_non_overlapping_experience,
    decrypt_sensitive,
    normalize_country,
    normalize_date,
    normalize_email,
    normalize_phone,
    normalize_skill_name,
    validate_grade,
)
from candidate.repository import CandidateRepository
from candidate.services import (
    CandidateConflictError,
    CandidateDocumentService,
    CandidateEducationService,
    CandidateEmploymentService,
    CandidateFactService,
    CandidateIdentityService,
    CandidateOwnershipError,
    CandidatePreferencesService,
    CandidateProfileService,
    CandidateSkillsService,
    CandidateValidationError,
    CandidateVerificationService,
)
from migrations.sja_002_candidate_foundation import run_migration_on_file
from routers import auth as auth_router
from routers import candidates as candidates_router


class TestCandidateFoundationSJA002(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._old_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmpdir.name) / "test_sja002.db"
        db.init_db()

        self.repo = CandidateRepository()
        self.identity = CandidateIdentityService(self.repo)
        self.profile_svc = CandidateProfileService(self.repo, self.identity)
        self.edu_svc = CandidateEducationService(self.repo, self.identity)
        self.emp_svc = CandidateEmploymentService(self.repo, self.identity)
        self.skill_svc = CandidateSkillsService(self.repo, self.identity)
        self.pref_svc = CandidatePreferencesService(self.repo, self.identity)
        self.doc_svc = CandidateDocumentService(self.repo, self.identity)
        self.fact_svc = CandidateFactService(self.repo, self.identity)
        self.verif_svc = CandidateVerificationService(self.repo, self.identity)

        self.user_a = auth_mod.register_user(
            email="aarav.one@example.com",
            username="aarav_one",
            password="StrongPassword1!",
            full_name="Aarav Sharma",
        )
        self.user_b = auth_mod.register_user(
            email="aarav.two@example.com",
            username="aarav_two",
            password="StrongPassword2!",
            full_name="Aarav Sharma",
        )
        self.tok_a = auth_mod.create_access_token(self.user_a)
        self.tok_b = auth_mod.create_access_token(self.user_b)

        app = FastAPI()
        app.include_router(auth_router.router)
        app.include_router(candidates_router.router)
        self.client = TestClient(app)

    def tearDown(self) -> None:
        db.DB_PATH = self._old_db_path
        self._tmpdir.cleanup()

    def test_duplicate_names_have_distinct_identities_and_isolation(self) -> None:
        pa = self.profile_svc.update_profile(self.user_a["user_id"], {"first_name": "Aarav", "last_name": "Sharma", "date_of_birth": "1994-05-10"})
        pb = self.profile_svc.update_profile(self.user_b["user_id"], {"first_name": "Aarav", "last_name": "Sharma", "date_of_birth": "1998-11-22"})

        self.assertNotEqual(self.user_a["user_id"], self.user_b["user_id"])
        self.assertNotEqual(pa["candidate_id"], pb["candidate_id"])
        self.assertEqual(pa["full_name"], pb["full_name"])
        self.assertNotEqual(pa["date_of_birth"], pb["date_of_birth"])

        # Same user always gets the exact same candidate_id (1:1 unified profile)
        self.assertEqual(
            self.identity.get_or_create_profile(self.user_a["user_id"])["candidate_id"],
            pa["candidate_id"],
        )

        # Cross-candidate access denial on education & facts & documents
        edu_a = self.edu_svc.add_education(
            self.user_a["user_id"],
            qualification="B.E.",
            degree="Bachelor of Engineering",
            specialization="Mechanical Engineering",
            institution="Pune University",
        )
        with self.assertRaises(CandidateOwnershipError):
            self.edu_svc.get_education(self.user_b["user_id"], edu_a["record_id"])
        with self.assertRaises(CandidateOwnershipError):
            self.edu_svc.delete_education(self.user_b["user_id"], edu_a["record_id"])

        fact_a = self.fact_svc.upsert_fact(self.user_a["user_id"], canonical_key="aws_experience", value="5", value_type="integer")
        with self.assertRaises(CandidateOwnershipError):
            self.fact_svc.add_alias(self.user_b["user_id"], fact_id=fact_a["fact_id"], alias="AWS years")
        with self.assertRaises(CandidateOwnershipError):
            self.fact_svc.upsert_representation(self.user_b["user_id"], fact_id=fact_a["fact_id"], representation_type="text", representation_value="5 years")
        with self.assertRaises(CandidateOwnershipError):
            self.verif_svc.transition_fact_status(self.user_b["user_id"], fact_id=fact_a["fact_id"], new_status="VERIFIED")

        doc_a = self.doc_svc.register_document(
            self.user_a["user_id"],
            document_type="resume",
            original_filename="aarav_devops.pdf",
            secure_storage_ref="s3://private-bucket/users/a/resume_v1.pdf",
            is_primary=True,
        )
        with self.assertRaises(CandidateOwnershipError):
            self.doc_svc.delete_document(self.user_b["user_id"], doc_a["doc_id"])

    def test_api_auth_enforcement_and_spoofed_candidate_id_ignored(self) -> None:
        # Missing/invalid auth -> 401
        self.assertEqual(self.client.get("/api/candidates/me").status_code, 401)
        self.assertEqual(self.client.get("/api/candidates/me", headers={"Authorization": "Bearer bad.token"}).status_code, 401)

        headers_a = {"Authorization": f"Bearer {self.tok_a}"}
        headers_b = {"Authorization": f"Bearer {self.tok_b}"}

        me_a = self.client.get("/api/candidates/me", headers=headers_a).json()["profile"]
        # User B sends User A's candidate_id in payload -> ignored; updates B's own profile!
        resp = self.client.put(
            "/api/candidates/me",
            headers=headers_b,
            json={"candidate_id": me_a["candidate_id"], "first_name": "Aarav", "last_name": "Sharma", "preferred_name": "B-Only"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["candidate_id"], self.identity.get_candidate_id(self.user_b["user_id"]))
        self.assertEqual(self.client.get("/api/candidates/me", headers=headers_a).json()["profile"]["preferred_name"], "")

        # Cross-candidate delete via API -> 403
        edu_a = self.client.post(
            "/api/candidates/me/education",
            headers=headers_a,
            json={"qualification": "B.E.", "degree": "Bachelor of Engineering", "specialization": "Computer Science", "institution": "IIT"},
        ).json()
        self.assertEqual(self.client.delete(f"/api/candidates/me/education/{edu_a['record_id']}", headers=headers_b).status_code, 403)

    def test_relational_education_employment_projects_skills_certs_docs(self) -> None:
        uid = self.user_a["user_id"]
        # Education keeps fields separate & does not auto-convert GPA to %
        edu = self.edu_svc.add_education(
            uid,
            qualification="B.E.",
            degree="Bachelor of Engineering",
            specialization="Mechanical Engineering",
            institution="Savitribai Phule Pune University",
            country="IND",
            start_date="2012-08-01",
            end_date="2016-05-30",
            completion_status="completed",
            grade_type="cgpa_10",
            grade_value="8.2",
        )
        self.assertEqual(edu["qualification"], "B.E.")
        self.assertEqual(edu["degree"], "Bachelor of Engineering")
        self.assertEqual(edu["specialization"], "Mechanical Engineering")
        self.assertEqual(edu["country"], "India")
        self.assertEqual(edu["grade_type"], "cgpa_10")
        self.assertEqual(edu["grade_value"], "8.2")

        # Employment + linked project keep employer, client, project separate
        emp1 = self.emp_svc.add_employment(uid, employer_name="Acme Corp", job_title="Cloud Engineer", start_date="2020-01-01", end_date="2022-12-31")
        emp2 = self.emp_svc.add_employment(uid, employer_name="Beta Tech", job_title="Senior DevOps", start_date="2022-01-01", end_date="2024-01-01")
        prj = self.emp_svc.add_project(
            uid,
            employment_id=emp1["record_id"],
            project_name="Zero-Trust Migration",
            client_name="Global Bank Ltd",
            project_role="Lead Infra Engineer",
            technologies=["AWS", "Terraform", "Kubernetes"],
            start_date="2021-01-01",
            end_date="2022-06-01",
        )
        self.assertEqual(prj["client_name"], "Global Bank Ltd")
        self.assertEqual(prj["employment_id"], emp1["record_id"])

        # Overlapping employment (2020-01..2022-12 + 2022-01..2024-01) -> merged 4.0 years, NOT 5.0!
        summary = self.emp_svc.get_experience_summary(uid, reference_date=date(2024, 1, 1))
        self.assertEqual(len(summary["merged_intervals"]), 1)
        self.assertAlmostEqual(summary["total_years"], 4.0, delta=0.05)

        # Deleting employment preserves project with employment_id = None (ON DELETE SET NULL)
        self.emp_svc.delete_employment(uid, emp1["record_id"])
        remaining = self.emp_svc.list_projects(uid)
        self.assertEqual(len(remaining), 1)
        self.assertIsNone(remaining[0]["employment_id"])

        # Skills preserve display name and normalize token; certifications separate from education
        s1 = self.skill_svc.add_skill(uid, skill_name="K8s", experience_years=4.0, proficiency_level="advanced")
        s2 = self.skill_svc.add_skill(uid, skill_name="AWS", experience_years=5.0, proficiency_level="expert")
        self.assertEqual(s1["skill"], "K8s")
        self.assertEqual(s1["normalized_skill"], "kubernetes")
        self.assertEqual(len(self.skill_svc.list_skills(uid)), 2)

        self.skill_svc.add_certification(uid, certification_name="AWS Solutions Architect", issuing_organization="AWS", issue_date="2023-01-10")
        self.assertEqual(len(self.skill_svc.list_certifications(uid)), 1)
        self.assertEqual(len(self.edu_svc.list_education(uid)), 1)

        # Multiple documents; public HTTP URLs rejected
        self.doc_svc.register_document(uid, document_type="resume", original_filename="v1.pdf", secure_storage_ref="vault://docs/u1/v1.pdf", is_primary=True)
        self.doc_svc.register_document(uid, document_type="resume", original_filename="v2.pdf", secure_storage_ref="vault://docs/u1/v2.pdf", is_primary=True)
        docs = self.doc_svc.list_documents(uid, document_type="resume")
        self.assertEqual(len(docs), 2)
        self.assertEqual(sum(1 for d in docs if d["is_primary"] == 1), 1)
        with self.assertRaises(CandidateValidationError):
            self.doc_svc.register_document(uid, document_type="resume", original_filename="bad.pdf", secure_storage_ref="https://public.example.com/cv.pdf")

        # User B can independently store the same normalized skill "kubernetes"
        sb = self.skill_svc.add_skill(self.user_b["user_id"], skill_name="Kubernetes", experience_years=1.0)
        self.assertEqual(sb["normalized_skill"], "kubernetes")
        self.assertNotEqual(s1["candidate_id"], sb["candidate_id"])

    def test_canonical_facts_aliases_representations_and_education_projection(self) -> None:
        uid = self.user_a["user_id"]
        edu = self.edu_svc.add_education(
            uid,
            qualification="Bachelor of Engineering",
            degree="B.E.",
            specialization="Mechanical Engineering",
            institution="VJTI",
            completion_status="completed",
        )
        projected = self.fact_svc.sync_education_facts(uid, edu["record_id"])
        keys = {f["canonical_key"]: f for f in projected}
        self.assertEqual(keys["degree_completed"]["fact_value"], "Yes")
        self.assertEqual(keys["highest_qualification"]["fact_value"], "Bachelor of Engineering")
        self.assertEqual(keys["degree_name"]["fact_value"], "B.E.")
        self.assertEqual(keys["specialization"]["fact_value"], "Mechanical Engineering")
        for f in projected:
            self.assertEqual(f["source_entity_type"], "education")
            self.assertEqual(f["source_entity_id"], edu["record_id"])

        # One canonical AWS fact -> multiple representations without mutating canonical value
        aws = self.fact_svc.upsert_fact(uid, canonical_key="aws_experience_years", value="5", value_type="integer", verification_status="VERIFIED")
        self.fact_svc.add_alias(uid, fact_id=aws["fact_id"], alias="How many years of AWS experience do you have?")
        self.fact_svc.add_alias(uid, fact_id=aws["fact_id"], alias="AWS Cloud Experience")
        # Adding same alias to another fact -> conflict
        with self.assertRaises(CandidateConflictError):
            self.fact_svc.add_alias(uid, fact_id=keys["specialization"]["fact_id"], alias="aws cloud experience")

        resolved = self.fact_svc.resolve_fact_by_alias_or_key(uid, "How many years of AWS experience do you have?")
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved["fact_id"], aws["fact_id"])

        self.fact_svc.upsert_representation(uid, fact_id=aws["fact_id"], representation_type="integer", representation_value="5", control_type="NUMBER_INPUT")
        self.fact_svc.upsert_representation(uid, fact_id=aws["fact_id"], representation_type="text", representation_value="5 years", control_type="TEXT_INPUT")
        self.fact_svc.upsert_representation(uid, fact_id=aws["fact_id"], representation_type="dropdown_option", representation_value="4-6 years", control_type="SELECT")
        reps = self.fact_svc.list_representations(uid, aws["fact_id"])
        self.assertEqual(len(reps), 3)
        # Source canonical value remains untouched
        refetched = self.fact_svc.resolve_fact_by_alias_or_key(uid, "aws_experience_years")
        self.assertEqual(refetched["fact_value"], "5")

    def test_data_quality_missing_conflicts_non_inference_and_sensitive_encryption(self) -> None:
        uid = self.user_a["user_id"]
        # Missing remains MISSING
        f_missing = self.fact_svc.upsert_fact(uid, canonical_key="notice_period_days", value="")
        self.assertEqual(f_missing["verification_status"], "MISSING")
        self.assertEqual(f_missing["fact_value"], "")

        # Conflict between two sources preserves original and flags CONFLICTED
        self.fact_svc.upsert_fact(uid, canonical_key="current_ctc", value="1500000", source_type="candidate_input", verification_status="VERIFIED")
        conf = self.fact_svc.upsert_fact(uid, canonical_key="current_ctc", value="1200000", source_type="resume_import", verification_status="UNVERIFIED")
        self.assertEqual(conf["verification_status"], "CONFLICTED")
        self.assertEqual(conf["fact_value"], "1500000")  # NOT silently overwritten!
        dq = self.fact_svc.get_data_quality_report(uid)
        self.assertEqual(dq["counts"]["CONFLICTED"], 1)
        self.assertEqual(dq["counts"]["MISSING"], 1)
        self.assertEqual(len(dq["open_conflicts"]), 1)

        # Work authorization is NOT inferred from nationality, passport, or visa
        self.profile_svc.update_profile(uid, {"primary_nationality": "India"})
        p_out = self.profile_svc.upsert_passport(uid, has_passport=True, holder_name="Aarav Sharma", passport_number="Z1234567", issuing_country="India")
        self.assertEqual(p_out["passport_number_masked"], "****4567")
        self.assertNotIn("passport_number_encrypted", p_out)
        self.profile_svc.add_visa(uid, has_visa=True, visa_country="United States", visa_type="B1/B2", visa_status="active")

        w_auth = self.profile_svc.get_work_authorization_for_country(uid, "United States")
        self.assertEqual(w_auth["verification_status"], "MISSING")
        self.assertIsNone(w_auth["authorization_status"])
        self.assertFalse(w_auth["inferred"])

        # Stored passport is encrypted and round-trips cleanly
        enc_row = self.repo.fetch_one("SELECT passport_number_encrypted FROM candidate_passports WHERE passport_id = ?", (p_out["passport_id"],))
        self.assertTrue(enc_row["passport_number_encrypted"].startswith("enc1:"))
        self.assertNotIn("Z1234567", enc_row["passport_number_encrypted"])
        self.assertEqual(decrypt_sensitive(enc_row["passport_number_encrypted"]), "Z1234567")

        # Compensation requires explicit currency & period
        comp = self.pref_svc.upsert_compensation(uid, current_amount=120000, expected_amount=145000, currency="usd", period="yearly")
        self.assertEqual(comp["currency"], "USD")
        self.assertEqual(comp["period"], "annual")
        with self.assertRaises(CandidateValidationError):
            self.pref_svc.upsert_compensation(uid, current_amount=100, currency="", period="annual")
        with self.assertRaises(CandidateValidationError):
            self.pref_svc.upsert_compensation(uid, current_amount=100, currency="EUR", period="invalid")

        # Multi-value preferences normalized cleanly
        items = self.pref_svc.set_preference_items(uid, pref_domain="preferred_location", values=["Pune", "Mumbai", "Remote"])
        self.assertEqual([i["pref_value"] for i in items], ["Pune", "Mumbai", "Remote"])

    def test_normalization_and_validation_rules(self) -> None:
        self.assertTrue(normalize_date("15/08/2020").valid)
        self.assertEqual(normalize_date("15/08/2020").normalized_value, "2020-08-15")
        self.assertFalse(normalize_date("not-a-date").valid)
        self.assertFalse(normalize_email("invalid-email").valid)
        self.assertEqual(normalize_email("User@Example.COM").normalized_value, "user@example.com")
        self.assertEqual(normalize_phone("9876543210", default_country_code="IN").normalized_value, "+919876543210")
        self.assertFalse(normalize_phone("98765ABC").valid)
        self.assertEqual(normalize_country("USA").normalized_value, "United States")
        self.assertEqual(normalize_skill_name("Postgres").normalized_value, "postgresql")
        self.assertFalse(validate_grade("cgpa_10", "11.5").valid)
        self.assertFalse(validate_grade("gpa_4", "4.5").valid)
        self.assertFalse(validate_grade("percentage", "120").valid)
        # Overlap merge test
        res = calculate_non_overlapping_experience([
            {"record_id": "1", "start_date": "2020-01-01", "end_date": "2021-12-31"},
            {"record_id": "2", "start_date": "2021-01-01", "end_date": "2022-12-31"},
            {"record_id": "3", "start_date": "2023-06-01", "end_date": "2024-06-01"},
        ])
        self.assertEqual(len(res["merged_intervals"]), 2)
        self.assertAlmostEqual(res["total_years"], 4.0, delta=0.05)

    def test_transaction_rollback_preserves_integrity(self) -> None:
        uid = self.user_a["user_id"]
        self.identity.get_or_create_profile(uid)
        before = len(self.fact_svc.list_facts(uid))
        with self.assertRaises(sqlite3.IntegrityError):
            with self.repo.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO candidate_facts (fact_id, fact_key, fact_value, data_type, updated_at, candidate_id)
                    VALUES ('f_ok', 'unique_tx_k', 'v', 'text', '2026-12-20', ?)
                    """,
                    (self.identity.require_candidate_id(uid),),
                )
                # Violate UNIQUE(fact_key) inside same tx
                conn.execute(
                    """
                    INSERT INTO candidate_facts (fact_id, fact_key, fact_value, data_type, updated_at, candidate_id)
                    VALUES ('f_dup', 'unique_tx_k', 'v2', 'text', '2026-12-20', ?)
                    """,
                    (self.identity.require_candidate_id(uid),),
                )
        after = len(self.fact_svc.list_facts(uid))
        self.assertEqual(before, after)

    def test_migration_on_safe_copy_of_real_db_preserves_all_data_and_is_idempotent(self) -> None:
        real_db = BACKEND_DIR / "naukri_applier.db"
        if not real_db.exists():
            self.skipTest("Live DB not present")
        safe_copy = Path(self._tmpdir.name) / "real_copy.db"
        shutil.copy2(real_db, safe_copy)

        # Capture exact pre-migration counts
        with closing(sqlite3.connect(safe_copy)) as conn:
            orig_tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            orig_counts = {t: conn.execute(f"SELECT COUNT(*) FROM [{t}]").fetchone()[0] for t in orig_tables}

        # Run migration with backup verification
        rep1 = run_migration_on_file(safe_copy, create_backup=True, backup_dir=Path(self._tmpdir.name) / "backups")
        self.assertTrue(Path(rep1["backup"]["backup_path"]).exists())
        self.assertEqual(rep1["invalid"], [])
        self.assertEqual(rep1["conflicting"], [])

        # Confirm EVERY original table and row count preserved
        with closing(sqlite3.connect(safe_copy)) as conn:
            for t, cnt in orig_counts.items():
                after_cnt = conn.execute(f"SELECT COUNT(*) FROM [{t}]").fetchone()[0]
                self.assertEqual(after_cnt, cnt, f"Row count mismatch after migration on table {t}")
            fk_issues = conn.execute("PRAGMA foreign_key_check").fetchall()
            self.assertEqual(fk_issues, [])

        # Re-run must be 100% idempotent
        rep2 = run_migration_on_file(safe_copy, create_backup=False)
        self.assertEqual(rep2["tables_created"], [])
        self.assertEqual(rep2["columns_added"], [])
        self.assertEqual(rep2["invalid"], [])


if __name__ == "__main__":
    unittest.main()
