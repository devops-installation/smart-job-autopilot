import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from playwright.async_api import async_playwright

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import db
import main
from adapters.generic_adapter import GenericAdapter
from engine.models import AnswerDecision
from engine.universal_pipeline import (
    PROTECTED_CONTROLS,
    UNIVERSAL_CONTROL_TAXONOMY,
    AnswerRepresentationEngine,
    CandidateFactRepository,
    ReviewAndLearningEngine,
    UniversalDOMIntelligence,
    UniversalFieldDescriptor,
    UniversalFormPipeline,
)


SYNTHETIC_PORTAL_A_HTML = """<!DOCTYPE html>
<html>
<body>
  <form id="portal_a">
    <input id="a_phone_sep" type="tel" data-sja-uid="a1" />
    <input id="a_dob" type="date" data-sja-uid="a2" />
    <select id="a_notice" data-sja-uid="a3">
      <option value="">Select</option>
      <option value="0">Immediate (0 days)</option>
      <option value="30">30 days</option>
    </select>
    <select id="a_multi" multiple data-sja-uid="a4">
      <option value="aws">AWS</option>
      <option value="k8s">Kubernetes</option>
    </select>
    <div class="dropzone">
      <input id="a_resume" type="file" accept=".pdf,.docx" data-sja-uid="a5" />
    </div>
    <input id="a_captcha" type="text" aria-label="Enter CAPTCHA code" data-sja-uid="a6" />
    <input id="a_pwd" type="password" aria-label="Password" data-sja-uid="a7" />
    <input id="a_otp" type="text" aria-label="One-time password (OTP)" data-sja-uid="a8" />
    <input id="a_hidden" type="hidden" value="secret" />
    <input id="a_disabled" type="text" disabled value="locked" />
    <button type="submit">Submit</button>
  </form>
</body>
</html>"""

SYNTHETIC_PORTAL_B_HTML = """<!DOCTYPE html>
<html>
<body>
  <form id="portal_b">
    <input id="b_phone_comb" type="tel" data-sja-uid="b1" />
    <input id="b_dob_mask" type="text" placeholder="DD/MM/YYYY" data-sja-uid="b2" />
    <input id="b_notice_num" type="number" min="0" max="120" data-sja-uid="b3" />
    <input id="b_skills_ac" type="text" role="combobox" aria-autocomplete="list" data-sja-uid="b4" />
  </form>
</body>
</html>"""


class TestUniversalFormEngine(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._orig_db_path = db.DB_PATH
        self._tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = Path(self._tmp.name) / "test_universal.db"
        db.init_db()
        db.seed_relational_career_records()
        # Seed canonical single-source-of-truth facts
        db.upsert_user_candidate_fact("user_owner", fact_key="phone", fact_value="8087577789", category="contact")
        db.upsert_user_candidate_fact("user_owner", fact_key="date_of_birth", fact_value="1994-01-08", category="personal")
        db.upsert_user_candidate_fact("user_owner", fact_key="notice_period_days", fact_value="0", category="availability")
        db.upsert_user_candidate_fact("user_owner", fact_key="expected_ctc", fact_value="18 LPA", category="compensation")
        db.upsert_user_candidate_fact("user_owner", fact_key="email", fact_value="candidate.test@example.com", category="contact")
        self.client = TestClient(main.app)

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db_path
        self._tmp.cleanup()

    def test_01_control_taxonomy_and_protected_controls(self) -> None:
        self.assertGreaterEqual(len(UNIVERSAL_CONTROL_TAXONOMY), 20)
        for p in ("CAPTCHA", "PASSWORD", "OTP", "HIDDEN_INPUT", "DISABLED_INPUT"):
            self.assertIn(p, PROTECTED_CONTROLS)

        cases = [
            (UniversalFieldDescriptor("s1", "https://a.example/apply", "f1", input_type="hidden", hidden=True), "HIDDEN_INPUT"),
            (UniversalFieldDescriptor("s1", "https://a.example/apply", "f2", input_type="text", disabled=True), "DISABLED_INPUT"),
            (UniversalFieldDescriptor("s1", "https://a.example/apply", "f3", input_type="text", accessible_label="CAPTCHA verification"), "CAPTCHA"),
            (UniversalFieldDescriptor("s1", "https://a.example/apply", "f4", input_type="password"), "PASSWORD"),
            (UniversalFieldDescriptor("s1", "https://a.example/apply", "f5", input_type="text", question_text="Enter OTP code"), "OTP"),
            (UniversalFieldDescriptor("s1", "https://a.example/apply", "f6", input_type="file"), "FILE_UPLOAD"),
            (UniversalFieldDescriptor("s1", "https://a.example/apply", "f7", input_type="text", associated_upload_widget=True), "CUSTOM_UPLOAD_WIDGET"),
            (UniversalFieldDescriptor("s1", "https://a.example/apply", "f8", tag_name="select", constraints={"multiple": True}), "MULTI_SELECT"),
            (UniversalFieldDescriptor("s1", "https://a.example/apply", "f9", input_type="text", role="combobox"), "AUTOCOMPLETE"),
            (UniversalFieldDescriptor("s1", "https://a.example/apply", "f10", tag_name="textarea"), "TEXTAREA"),
        ]
        for desc, expected in cases:
            self.assertEqual(UniversalDOMIntelligence.classify_control(desc), expected)

        # Protected control must never be injected
        res_cap = UniversalFormPipeline.analyze_field(
            UniversalFieldDescriptor("s1", "https://a.example/apply", "f3", input_type="text", accessible_label="CAPTCHA"),
            user_id="user_owner",
        )
        self.assertEqual(res_cap["status"], "PROTECTED_SKIP")
        self.assertTrue(res_cap["requires_review"])

    def test_02_canonical_fact_multiple_representations_without_duplication(self) -> None:
        # One canonical phone fact represented for Site A (separate selector -> national) and Site B (combined -> E.164)
        res_sep = UniversalFormPipeline.analyze_field(
            UniversalFieldDescriptor(
                snapshot_id="snap_site_a",
                page_url="https://site-a.example/job/1",
                field_id="a_phone",
                input_type="tel",
                question_text="Mobile phone number",
                has_separate_country_selector=True,
                country_code="+91",
                selector_hint="#a_phone_sep",
            ),
            user_id="user_owner",
        )
        res_comb = UniversalFormPipeline.analyze_field(
            UniversalFieldDescriptor(
                snapshot_id="snap_site_b",
                page_url="https://site-b.example/job/2",
                field_id="b_phone",
                input_type="tel",
                question_text="Phone",
                has_separate_country_selector=False,
                country_code="+91",
                selector_hint="#b_phone_comb",
            ),
            user_id="user_owner",
        )
        self.assertEqual(res_sep["status"], "READY_TO_INJECT")
        self.assertEqual(res_sep["formatted_answer"], "8087577789")
        self.assertEqual(res_comb["status"], "READY_TO_INJECT")
        self.assertEqual(res_comb["formatted_answer"], "+918087577789")

        # Canonical fact remains unchanged and stored once
        phone_facts = [r for r in db.list_candidate_facts() if r["fact_key"] == "phone"]
        self.assertEqual(len(phone_facts), 1)
        self.assertEqual(phone_facts[0]["fact_value"], "8087577789")

        # Multiple representations stored separately
        reprs = db.list_fact_representations(user_id="user_owner", fact_key="phone")
        self.assertGreaterEqual(len(reprs), 1)

        # Control metadata snapshots stay scoped to each snapshot_id / page_url
        snaps_a = db.list_control_metadata_snapshots(user_id="user_owner", snapshot_id="snap_site_a")
        snaps_b = db.list_control_metadata_snapshots(user_id="user_owner", snapshot_id="snap_site_b")
        self.assertEqual(len(snaps_a), 1)
        self.assertEqual(snaps_a[0]["selector_hint"], "#a_phone_sep")
        self.assertEqual(len(snaps_b), 1)
        self.assertEqual(snaps_b[0]["selector_hint"], "#b_phone_comb")

    def test_03_compatibility_matrix_and_conflict_or_missing_review(self) -> None:
        # Incompatible combinations MUST be rejected
        self.assertFalse(AnswerRepresentationEngine.check_compatibility(answer_value="true", answer_type="boolean", control_type="NUMBER_INPUT")[0])
        self.assertFalse(AnswerRepresentationEngine.check_compatibility(answer_value="5", answer_type="integer", control_type="CHECKBOX")[0])
        self.assertFalse(AnswerRepresentationEngine.check_compatibility(answer_value="/tmp/cv.pdf", answer_type="file", control_type="TEXT_INPUT")[0])
        self.assertFalse(AnswerRepresentationEngine.check_compatibility(answer_value="5", answer_type="integer", control_type="FILE_UPLOAD")[0])
        self.assertFalse(AnswerRepresentationEngine.check_compatibility(answer_value="not-an-email", answer_type="text", control_type="EMAIL_INPUT")[0])
        self.assertFalse(AnswerRepresentationEngine.check_compatibility(answer_value="Maybe", answer_type="text", control_type="RADIO_GROUP", options=["Yes", "No"])[0])
        self.assertFalse(AnswerRepresentationEngine.check_compatibility(answer_value="18", answer_type="number", control_type="NUMBER_INPUT", constraints={"currency": "USD"})[0])

        # Compatible numeric zero & checkbox boolean
        self.assertTrue(AnswerRepresentationEngine.check_compatibility(answer_value="0", answer_type="integer", control_type="NUMBER_INPUT", constraints={"min": 0, "max": 90})[0])
        self.assertTrue(AnswerRepresentationEngine.check_compatibility(answer_value="Yes", answer_type="boolean", control_type="CHECKBOX")[0])

        # Conflicting fact -> CONFLICT_REVIEW
        db.upsert_candidate_fact("notice_period_days", "30", source="resume")
        with __import__("contextlib").closing(__import__("sqlite3").connect(db.DB_PATH)) as conn:
            conn.execute("UPDATE candidate_facts SET conflict_status = 'conflict' WHERE fact_key = 'notice_period_days'")
            conn.commit()
        res_conf = UniversalFormPipeline.analyze_field(
            UniversalFieldDescriptor("s_conf", "https://c.example/apply", "c1", input_type="number", question_text="Notice period in days"),
            user_id="user_owner",
        )
        self.assertEqual(res_conf["status"], "CONFLICT_REVIEW")
        self.assertTrue(res_conf["requires_review"])

        # Unknown question / missing fact -> REVIEW_REQUIRED (never invented)
        res_unk = UniversalFormPipeline.analyze_field(
            UniversalFieldDescriptor("s_unk", "https://c.example/apply", "c2", input_type="text", question_text="What is your favorite internal security framework?"),
            user_id="user_owner",
        )
        self.assertEqual(res_unk["status"], "REVIEW_REQUIRED")
        self.assertTrue(res_unk["requires_review"])

    def test_04_cross_site_learning_and_refusal_of_unverified_values(self) -> None:
        # Unverified / failed injection MUST NOT be learned
        bad = ReviewAndLearningEngine.record_verification_outcome(
            user_id="user_owner",
            question_text="Earliest joining availability in days",
            semantic_intent="NOTICE_PERIOD",
            fact_key="notice_period_days",
            expected_answer_type="INTEGER",
            control_type="NUMBER_INPUT",
            verification_status="FAILED",
            portal="portal_a",
        )
        self.assertFalse(bad["learned"])
        self.assertIsNone(db.lookup_semantic_mapping("Earliest joining availability in days", user_id="user_owner"))

        # Verified mapping IS learned (without DOM selector) and reused on Site B with a different control!
        good = ReviewAndLearningEngine.record_verification_outcome(
            user_id="user_owner",
            question_text="Earliest joining availability in days",
            semantic_intent="NOTICE_PERIOD",
            fact_key="notice_period_days",
            expected_answer_type="INTEGER",
            control_type="NUMBER_INPUT",
            verification_status="VERIFIED",
            portal="portal_a",
        )
        self.assertTrue(good["learned"])
        reused_b = UniversalFormPipeline.analyze_field(
            UniversalFieldDescriptor(
                snapshot_id="snap_b",
                page_url="https://site-b.example/apply",
                field_id="b_avail",
                tag_name="select",
                input_type="select",
                question_text="Earliest joining availability in days",
                options=["Immediate (0 days)", "15 days", "30 days"],
                portal="portal_b",
            ),
            user_id="user_owner",
        )
        self.assertTrue(reused_b["reused_cross_site_mapping"])
        self.assertEqual(reused_b["status"], "READY_TO_INJECT")
        self.assertEqual(reused_b["formatted_answer"], "Immediate (0 days)")

        # Learning history records both rejected and accepted entries
        hist = db.list_learning_history(user_id="user_owner")
        self.assertTrue(any(h["learned"] == 0 for h in hist))
        self.assertTrue(any(h["learned"] == 1 for h in hist))

    async def test_05_synthetic_portals_injection_and_universal_api(self) -> None:
        # API endpoints work end-to-end without any AI API key
        r_an = self.client.post("/api/v1/universal/analyze-field", json={
            "snapshot_id": "api_snap_1",
            "page_url": "https://generic-ats.example/apply",
            "field_id": "f_email",
            "input_type": "email",
            "question_text": "Email address",
        })
        self.assertEqual(r_an.status_code, 200)
        self.assertEqual(r_an.json()["status"], "READY_TO_INJECT")
        self.assertEqual(r_an.json()["formatted_answer"], "candidate.test@example.com")

        self.assertEqual(self.client.get("/api/v1/universal/representations").status_code, 200)
        self.assertEqual(self.client.get("/api/v1/universal/mappings").status_code, 200)
        self.assertEqual(self.client.get("/api/v1/universal/learning-history").status_code, 200)

        # Playwright cross-site synthetic DOM verification (Portals A & B)
        adapter = GenericAdapter()
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            page = await browser.new_page()

            # Portal A: separate phone, native date, native select
            await page.set_content(SYNTHETIC_PORTAL_A_HTML)
            r_ph_a = {"question_id": "a_phone_sep", "question_text": "Phone", "field_type": "tel", "uid": "a1", "locator": page.locator("#a_phone_sep")}
            d_ph_a = AnswerDecision(question_id="a_phone_sep", question_text="Phone", answer="8087577789", category="phone", source="profile_verified", verification_status="verified")
            self.assertTrue((await adapter.fill_single_field(page, d_ph_a, r_ph_a))[0])
            self.assertTrue((await adapter.verify_single_field(page, d_ph_a, r_ph_a))[0])

            r_dob_a = {"question_id": "a_dob", "question_text": "Date of Birth", "field_type": "date", "uid": "a2", "locator": page.locator("#a_dob")}
            d_dob_a = AnswerDecision(question_id="a_dob", question_text="Date of Birth", answer="1994-01-08", category="date", source="profile_verified", verification_status="verified")
            self.assertTrue((await adapter.fill_single_field(page, d_dob_a, r_dob_a))[0])
            self.assertTrue((await adapter.verify_single_field(page, d_dob_a, r_dob_a))[0])

            # Portal B: combined E.164 phone, masked text DOB, numeric notice period 0 + idempotent rescan
            await page.set_content(SYNTHETIC_PORTAL_B_HTML)
            r_ph_b = {"question_id": "b_phone_comb", "question_text": "Phone", "field_type": "tel", "uid": "b1", "locator": page.locator("#b_phone_comb")}
            d_ph_b = AnswerDecision(question_id="b_phone_comb", question_text="Phone", answer="+918087577789", category="phone", source="profile_verified", verification_status="verified")
            self.assertTrue((await adapter.fill_single_field(page, d_ph_b, r_ph_b))[0])
            self.assertTrue((await adapter.verify_single_field(page, d_ph_b, r_ph_b))[0])

            r_dob_b = {"question_id": "b_dob_mask", "question_text": "Date of Birth", "field_type": "text", "uid": "b2", "locator": page.locator("#b_dob_mask")}
            d_dob_b = AnswerDecision(question_id="b_dob_mask", question_text="Date of Birth", answer="08/01/1994", category="date", source="profile_verified", verification_status="verified")
            self.assertTrue((await adapter.fill_single_field(page, d_dob_b, r_dob_b))[0])
            ok_idem, msg_idem = await adapter.fill_single_field(page, d_dob_b, r_dob_b)
            self.assertTrue(ok_idem)
            self.assertEqual(msg_idem, "ALREADY_VERIFIED_IDEMPOTENT")

            r_np_b = {"question_id": "b_notice_num", "question_text": "Notice period in days", "field_type": "number", "uid": "b3", "locator": page.locator("#b_notice_num")}
            d_np_b = AnswerDecision(question_id="b_notice_num", question_text="Notice period in days", answer="0", category="notice_period", expected_answer_type="number", source="profile_verified", verification_status="verified")
            self.assertTrue((await adapter.fill_single_field(page, d_np_b, r_np_b))[0])
            ver_np, val_np = await adapter.verify_single_field(page, d_np_b, r_np_b)
            self.assertTrue(ver_np)
            self.assertEqual(val_np, "0")

            await browser.close()


if __name__ == "__main__":
    unittest.main()
