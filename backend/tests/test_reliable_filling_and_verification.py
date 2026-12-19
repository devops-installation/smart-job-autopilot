import asyncio
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent
FIXTURES_DIR = BACKEND_DIR / "tests" / "fixtures"
CHAT_TURN_JS_PATH = REPO_DIR / "chrome-extension" / "chat_turn.js"
CONTENT_JS_PATH = REPO_DIR / "chrome-extension" / "content.js"
POPUP_JS_PATH = REPO_DIR / "chrome-extension" / "popup.js"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient
from playwright.async_api import async_playwright

import db
import main
import workday_portal
from adapters.generic_adapter import GenericAdapter
from engine.answer_engine import SharedAnswerEngine


class _FakeCDPBrowser:
    def __init__(self, context):
        self.contexts = [context]

    async def close(self):
        return None


def _fake_pw_factory(context):
    fake_browser = _FakeCDPBrowser(context)

    class _FakePWManager:
        async def __aenter__(self):
            class _FakeChrome:
                async def connect_over_cdp(self, url):
                    return fake_browser

            class _FakePW:
                chromium = _FakeChrome()

            return _FakePW()

        async def __aexit__(self, exc_type, exc, tb):
            return None

    return _FakePWManager()


class ReliableFillingAndVerificationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmp.name) / "test_reliable.db"
        db.init_db()

    async def asyncTearDown(self):
        db.DB_PATH = self._old_db_path
        self._tmp.cleanup()

    async def _load_fixture(self, context, url: str, fixture_name: str):
        html = (FIXTURES_DIR / fixture_name).read_text(encoding="utf-8")
        page = await context.new_page()
        base = url.split("?")[0]
        await page.route(
            f"{base}*",
            lambda route: route.fulfill(status=200, content_type="text/html", body=html),
        )
        await page.goto(url, wait_until="domcontentloaded")
        return page

    async def test_1_custom_shadow_oj_input_step3_and_recipe_reuse(self):
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                ctx = await browser.new_context()
                page1 = await self._load_fixture(
                    ctx, "https://careers.example.com/apply/step1", "fake_framework_form.html"
                )
                adapter = GenericAdapter()
                raw_fields = await adapter.extract_form_fields(page1)

                # Hidden copies MUST be ignored; check stamped UIDs exclude #hid_first, #hid_last, #zero_notice
                raw_ids = [f["question_id"] for f in raw_fields]
                self.assertNotIn("hid_first", raw_ids)
                self.assertNotIn("hid_last", raw_ids)
                self.assertNotIn("zero_notice", raw_ids)

                # First Name inside <oj-input-text> shadow root
                first_raw = next(f for f in raw_fields if "First Name" in f["field_label"])
                self.assertEqual(first_raw["selector_metadata"]["host_tag"], "oj-input-text")

                engine = SharedAnswerEngine()
                norms = adapter.normalize_questions(raw_fields, {"company": "Example", "job_title": "Cloud Engineer", "job_description": ""})
                first_q = next(q for q in norms if "First Name" in q.field_label)
                dec = await engine.decide(first_q, context=None, use_ai=False)
                self.assertEqual(dec.answer, "Shubham")

                # Run 1: Step 1 fails -> Step 2 fails -> Step 3 passes & saves recipe step=3!
                ok, err = await adapter.fill_single_field(page1, dec, first_raw)
                self.assertTrue(ok, err)
                self.assertEqual(first_raw.get("_steps_attempted"), [1, 2, 3])
                self.assertEqual(first_raw.get("_winning_step"), 3)
                self.assertEqual(db.get_portal_recipe("generic", "text"), 3)

                # Check outer custom element <oj-input-text>.value & inner shadow input match
                host_val = await page1.evaluate("() => document.getElementById('ojFirstName').value")
                self.assertEqual(host_val, "Shubham")

                # Run 2 on fresh page: MUST start directly at Step 3 because recipe=3 was persisted
                page2 = await self._load_fixture(
                    ctx, "https://careers.example.com/apply/step2", "fake_framework_form.html"
                )
                raw_fields2 = await adapter.extract_form_fields(page2)
                first_raw2 = next(f for f in raw_fields2 if "First Name" in f["field_label"])
                ok2, err2 = await adapter.fill_single_field(page2, dec, first_raw2)
                self.assertTrue(ok2, err2)
                self.assertEqual(first_raw2.get("_steps_attempted"), [3])
            finally:
                await browser.close()

    async def test_2_last_before_first_prefilled_optional_title_and_composite_phone(self):
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                ctx = await browser.new_context()
                page = await self._load_fixture(
                    ctx, "https://careers.example.com/apply/full", "fake_framework_form.html"
                )
                with patch("workday_portal.async_playwright", return_value=_fake_pw_factory(ctx)):
                    res = await workday_portal.run_portal_autofill(
                        target_url="https://careers.example.com/apply/full",
                        auto_click_next=False,
                        use_chatgpt_fallback=False,
                        semi_auto=True,
                    )

                self.assertEqual(res["status"], "filled", res)
                self.assertFalse(res["has_errors"], res)
                self.assertEqual(res["failed_count"], 0, res)
                self.assertTrue(res["submit_highlighted"])
                self.assertEqual(res["highlighted_button_kind"], "final")
                self.assertEqual(res["highlighted_button_text"], "Submit Application")

                # Check Last Name vs First Name order accuracy
                self.assertEqual(await page.locator("#lastNameInput").input_value(), "Phanse")
                self.assertEqual(await page.evaluate("() => document.getElementById('ojFirstName').value"), "Shubham")
                # Optional Title left empty
                self.assertEqual(await page.locator("#titleSelect").input_value(), "")
                # Prefilled Email preserved
                self.assertEqual(await page.locator("#emailInput").input_value(), "shubham.phanse.engineer@gmail.com")
                # Composite phone: Country Code +91 AND Phone 8087577789
                self.assertEqual(await page.locator("#country-codes-dropdownphoneNumber").input_value(), "+91")
                self.assertEqual(await page.locator("#phoneNumberMain").input_value(), "8087577789")
            finally:
                await browser.close()

    async def test_3_prefilled_mismatch_marks_review_without_overwriting(self):
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                ctx = await browser.new_context()
                page = await self._load_fixture(
                    ctx, "https://careers.example.com/apply/mismatch?mismatch=1", "fake_framework_form.html"
                )
                adapter = GenericAdapter()
                raw_fields = await adapter.extract_form_fields(page)
                city_raw = next(f for f in raw_fields if "Current City" in f["field_label"])
                city_q = adapter.normalize_questions([city_raw], {"company": "Ex", "job_title": "DevOps", "job_description": ""})[0]
                dec = await SharedAnswerEngine().decide(city_q, context=None, use_ai=False)
                self.assertEqual(dec.source, "review")
                self.assertEqual(dec.answer, "Delhi")
                self.assertIn("differs", dec.validation_note)
                # Value on page must NOT be overwritten
                self.assertEqual(await page.locator("#cityInput").input_value(), "Delhi")
            finally:
                await browser.close()

    async def test_4_visible_error_blocks_ready_for_review_and_marks_orange(self):
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                ctx = await browser.new_context()
                page = await self._load_fixture(
                    ctx, "https://careers.example.com/apply/err?force_last_error=1", "fake_framework_form.html"
                )
                with patch("workday_portal.async_playwright", return_value=_fake_pw_factory(ctx)):
                    res = await workday_portal.run_portal_autofill(
                        target_url="https://careers.example.com/apply/err?force_last_error=1",
                        auto_click_next=False,
                        use_chatgpt_fallback=False,
                        semi_auto=True,
                    )

                self.assertTrue(res["has_errors"], res)
                self.assertGreaterEqual(res["failed_count"], 1, res)
                self.assertFalse(res["submit_highlighted"])
                self.assertFalse(res["semi_auto_paused"])
                self.assertNotIn("READY FOR SUBMIT", res["state"]["execution_status"])
                # Orange outline (#f97316 -> rgb(249, 115, 22)) on failed field
                outline = await page.locator("#lastNameInput").evaluate("el => getComputedStyle(el).outlineColor")
                self.assertIn("249, 115, 22", outline)
                self.assertEqual(await page.locator("#lastNameInput").get_attribute("data-sja-failed"), "true")

                # Also verify content.js blocks green Submit highlight when error is visible
                await page.add_script_tag(content=CONTENT_JS_PATH.read_text(encoding="utf-8"))
                hl = await page.evaluate("() => window.__AUTOPILOT_CONTENT__.highlightReviewState()")
                self.assertTrue(hl["blockedByErrors"])
                self.assertFalse(hl["submitHighlighted"])
            finally:
                await browser.close()

    async def test_5_step_button_classified_as_step_not_submit(self):
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                ctx = await browser.new_context()
                page = await self._load_fixture(
                    ctx, "https://careers.example.com/apply/step-only?only_step=1", "fake_framework_form.html"
                )
                with patch("workday_portal.async_playwright", return_value=_fake_pw_factory(ctx)):
                    res = await workday_portal.run_portal_autofill(
                        target_url="https://careers.example.com/apply/step-only?only_step=1",
                        auto_click_next=False,
                        use_chatgpt_fallback=False,
                        semi_auto=True,
                    )
                self.assertFalse(res["has_errors"], res)
                self.assertFalse(res["submit_highlighted"])
                self.assertTrue(res["step_highlighted"])
                self.assertEqual(res["highlighted_button_kind"], "step")
                self.assertEqual(res["highlighted_button_text"], "Next")
            finally:
                await browser.close()

    async def test_6_real_oracle_apply_page_fixture_fields_and_tab_isolation(self):
        oracle_html = (FIXTURES_DIR / "oracle_apply_page.html").read_text(encoding="utf-8")
        self.assertIn("lastName-", oracle_html)
        self.assertIn("firstName-", oracle_html)
        self.assertTrue(oracle_html.rstrip().endswith("</html>"))

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                ctx = await browser.new_context(viewport={"width": 1280, "height": 900})
                page = await ctx.new_page()
                await page.route(
                    "https://fa-etvl-saasfaprod1.fa.ocs.oraclecloud.com/**",
                    lambda route: route.fulfill(status=200, content_type="text/html", body=oracle_html),
                )
                await page.goto(
                    "https://fa-etvl-saasfaprod1.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/148036/apply/section/1",
                    wait_until="domcontentloaded",
                )
                await page.add_script_tag(content=CHAT_TURN_JS_PATH.read_text(encoding="utf-8"))
                await page.add_script_tag(content=CONTENT_JS_PATH.read_text(encoding="utf-8"))

                # Must NOT misclassify Oracle Personal Info form as a chat overlay
                ov = await page.evaluate("() => window.__AUTOPILOT_CHAT_TURN__.findActiveOverlay()")
                self.assertIsNone(ov)

                snap = await page.evaluate("() => window.__AUTOPILOT_CONTENT__.buildPageSnapshot()")
                self.assertEqual(snap["stage"], "page_form")
                # Must see ONLY the 10 visible controls, ignoring hidden Step 2/3 fields
                self.assertEqual(len(snap["fields"]), 10, [f["label"] for f in snap["fields"]])
                labels = [f["label"] for f in snap["fields"]]
                self.assertEqual(labels[:7], ["Last Name", "First Name", "Title", "Middle Name", "Email Address", "Country code", "Phone Number"])
                self.assertEqual(snap["buttons"]["next"][0]["text"].lower(), "next")
                self.assertEqual(snap["buttons"]["submit"], [])

                # Check backend GenericAdapter + SharedAnswerEngine accuracy on captured Oracle fixture
                adapter = GenericAdapter()
                raw_fields = await adapter.extract_form_fields(page)
                self.assertEqual(len(raw_fields), 10)
                norms = adapter.normalize_questions(raw_fields, {"company": "Zensar", "job_title": "DevOps", "job_description": ""})
                eng = SharedAnswerEngine()
                decs = await eng.decide_batch(norms, context=None, use_ai=False)
                by_label = {d.question_text: d for d in decs}
                self.assertEqual(by_label["Last Name"].answer, "Phanse")
                self.assertEqual(by_label["First Name"].answer, "Shubham")
                self.assertEqual(by_label["Title"].source, "skipped_optional")
                self.assertEqual(by_label["Middle Name"].answer, "Dilipkumar")
                self.assertEqual(by_label["Email Address"].source, "prefilled")
                self.assertEqual(by_label["Country code"].source, "prefilled")
                self.assertEqual(by_label["Country code"].answer, "+91")
                self.assertEqual(by_label["Phone Number"].source, "prefilled")
                self.assertEqual(by_label["Phone Number"].answer, "8087577789")
                self.assertEqual(by_label["Month"].source, "skipped_optional")
                self.assertEqual(by_label["Day"].source, "skipped_optional")
                self.assertEqual(by_label["Year"].source, "skipped_optional")
            finally:
                await browser.close()

        # Verify popup.js contains strict active-tab isolation and synchronous tab-switch clear
        popup_src = POPUP_JS_PATH.read_text(encoding="utf-8")
        self.assertIn("senderTabId !== currentActiveTabId", popup_src)
        self.assertIn("_clearTabSnapshotUi", popup_src)
        self.assertIn("TAB_STATE_RESET", popup_src)

    def test_7_portal_recipes_endpoints_and_find_page_by_url(self):
        client = TestClient(main.app)
        resp = client.post(
            "/portal-recipes",
            json={"portal": "oracle", "field_type": "text", "winning_step": 3},
        )
        self.assertEqual(resp.status_code, 200)
        get_resp = client.get("/portal-recipes", params={"portal": "oracle", "field_type": "text"})
        self.assertEqual(get_resp.status_code, 200)
        self.assertEqual(get_resp.json()["winning_step"], 3)

        class _FakePg:
            def __init__(self, url):
                self.url = url

            def is_closed(self):
                return False

        class _FakeCtx:
            def __init__(self, urls):
                self.pages = [_FakePg(u) for u in urls]

        ctx = _FakeCtx([
            "https://www.naukri.com/jobs",
            "https://chatgpt.com/c/123",
            "https://fa-etvl-saasfaprod1.fa.ocs.oraclecloud.com/apply/section/1",
        ])
        picked = main.find_page_by_url(ctx, "https://fa-etvl-saasfaprod1.fa.ocs.oraclecloud.com/apply/section/1")
        self.assertIn("oraclecloud.com", picked.url)


if __name__ == "__main__":
    unittest.main()
