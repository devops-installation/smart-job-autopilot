import os
import sys
import tempfile
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import db
from adapters.workday_adapter import WORKDAY_STAGES, WorkdayAdapter
from engine.answer_engine import resolve_education_card_fields, resolve_employment_card_fields
from engine.models import NormalizedQuestion
from engine.question_matcher import hybrid_match


class TestRelationalWorkday(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_db_path = db.DB_PATH
        self._tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = Path(self._tmp.name) / "test_relational.db"
        db.init_db()
        db.seed_relational_career_records()

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db_path
        self._tmp.cleanup()

    def test_five_correlated_employment_cards_no_cross_mixing(self) -> None:
        bundles = db.list_employment_bundles()
        self.assertEqual(len(bundles), 5)
        expected = {
            "EMP_001": ("WhiteOak Capital Asset Management Limited", "Cloud Infrastructure & DevOps Engineer", "2024-03", "2025-12-10"),
            "EMP_002": ("Teleperformance", "Cloud & DevOps Engineer", "2023-07", "2024-02"),
            "EMP_003": ("63 moons technologies limited", "DevOps & Cloud Engineer", "2022-07", "2023-07"),
            "EMP_004": ("Ixsight Technologies Pvt Ltd", "Linux & Infrastructure Engineer", "2021-10", "2022-07"),
            "EMP_005": ("Surya Systems", "Systems & Infrastructure Engineer", "2020-02", "2021-09"),
        }
        labels = ["Company", "Job Title", "Location", "Start Date", "End Date", "I currently work here", "Role Description"]
        for eid, (comp, title, sdate, edate) in expected.items():
            res = resolve_employment_card_fields(eid, labels)
            self.assertTrue(res["found"])
            self.assertEqual(res["fields"]["Company"], comp)
            self.assertEqual(res["fields"]["Job Title"], title)
            self.assertEqual(res["fields"]["Start Date"], sdate)
            self.assertEqual(res["fields"]["End Date"], edate)
            self.assertFalse(res["fields"]["I currently work here"])
            self.assertIn("-", res["fields"]["Role Description"])

    def test_education_and_certifications_strictly_separate(self) -> None:
        edus = db.list_education_bundles()
        certs = db.list_certifications()
        self.assertEqual(len(edus), 1)
        self.assertEqual(edus[0]["education_id"], "EDU_001")
        self.assertEqual(edus[0]["university"], "University of Mumbai")
        self.assertEqual(edus[0]["course"], "Bachelor of Engineering (B.E.)")
        self.assertEqual(edus[0]["branch"], "Mechanical Engineering")
        self.assertGreaterEqual(len(certs), 2)
        cert_names = [c["name"] for c in certs]
        self.assertIn("AWS Certified Solutions Architect - Associate", cert_names)

        card = resolve_education_card_fields("EDU_001", ["School or University", "Degree", "Field of Study", "Start Date", "End Date"])
        self.assertTrue(card["found"])
        self.assertEqual(card["fields"]["School or University"], "University of Mumbai")
        self.assertEqual(card["fields"]["Degree"], "Bachelor of Engineering (B.E.)")
        self.assertNotIn("AWS Certified", card["fields"]["Degree"])

    def test_dynamic_company_history_and_workday_india_fields(self) -> None:
        def _ask(text: str, company: str = "Acme Cloud Corp", opts: list[str] | None = None):
            q = NormalizedQuestion(
                platform="workday",
                company=company,
                job_title="Senior Cloud Engineer",
                job_description="Cloud & DevOps role",
                question_id="q_test",
                question_text=text,
                field_label=text,
                field_type="radio" if opts else "text",
                available_options=opts or [],
            )
            return hybrid_match(q, facts_by_key={}, qa_rows=[], profile={})

        self.assertEqual(_ask("Have you previously worked for Teleperformance?", opts=["Yes", "No"]).answer, "Yes")
        self.assertEqual(_ask("Have you previously worked for TP?", opts=["Yes", "No"]).answer, "Yes")
        self.assertEqual(_ask("Have you previously worked for Acme Cloud Corp?", opts=["Yes", "No"]).answer, "No")
        self.assertEqual(_ask("Are you currently employed by Teleperformance?", opts=["Yes", "No"]).answer, "No")
        self.assertEqual(_ask("Do you have any relatives working at Acme Cloud Corp?", opts=["Yes", "No"]).answer, "No")

        self.assertEqual(_ask("Father's name").answer, "Dilip Kumar")
        self.assertEqual(_ask("Preferred name").answer, "")
        self.assertEqual(_ask("Primary nationality").answer, "India")
        self.assertEqual(_ask("Phone device type").answer, "Mobile")
        self.assertEqual(_ask("Language").answer, "English")
        self.assertEqual(_ask("Language proficiency").answer, "Advanced")

    def test_workday_stages_reconciliation_and_review_validation(self) -> None:
        self.assertEqual(len(WORKDAY_STAGES), 6)
        self.assertEqual(WorkdayAdapter.detect_stage("Step 2: My Information"), "My Information")
        self.assertEqual(WorkdayAdapter.detect_stage("My Experience - Work Experience"), "My Experience")
        trans = WorkdayAdapter.verify_stage_transition("My Information", "My Experience", page_errors=[])
        self.assertTrue(trans["progressed"])

        rec = WorkdayAdapter.reconcile_parsed_resume_fields(
            parsed_fields={"first_name": "Dilipkumar", "email": "shubham.phanse.engineer@gmail.com"},
            verified_facts={"first_name": "Shubham", "email": "shubham.phanse.engineer@gmail.com"},
        )
        self.assertEqual(rec["final_values"]["first_name"], "Shubham")
        self.assertEqual(len(rec["conflicts"]), 1)

        review = WorkdayAdapter.validate_application_review({
            "personal": db.get_candidate_master_profile(),
            "employment_records": db.list_employment_bundles(),
            "education_records": db.list_education_bundles(),
        })
        self.assertTrue(review["ready_for_user_submit"])
        self.assertFalse(review["auto_submit_allowed"])
        self.assertEqual(review["blocking_errors"], [])


if __name__ == "__main__":
    unittest.main()
