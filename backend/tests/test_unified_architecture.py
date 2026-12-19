import asyncio
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent
FIXTURES_DIR = BACKEND_DIR / "tests" / "fixtures"
CONTENT_JS_PATH = REPO_DIR / "chrome-extension" / "content.js"
POPUP_HTML_PATH = REPO_DIR / "chrome-extension" / "popup.html"
MANIFEST_PATH = REPO_DIR / "chrome-extension" / "manifest.json"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from playwright.async_api import async_playwright

import db
import main
import portal_adapters
import workday_portal
from ai_chat_bridge import BridgeResult, chatgpt_bridge
from engine.answer_validator import validate_answer
from engine.models import NormalizedQuestion


class _FakeCDPBrowser:
    def __init__(self, context):
        self.contexts = [context]

    async def close(self):
        return None


class UnifiedArchitectureAcceptanceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmp.name) / "test_unified.db"
        db.init_db()

    async def asyncTearDown(self):
        db.DB_PATH = self._old_db_path
        self._tmp.cleanup()

    def test_defaults_and_unified_switcher_structure(self):
        req = main.BatchRequest()
        self.assertEqual(req.max_jobs, 2)
        self.assertTrue(req.semi_auto)

        step_req = main.WorkdayStepRequest()
        self.assertTrue(step_req.semi_auto)

        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        self.assertTrue(manifest["content_scripts"][0].get("all_frames"))

        html = POPUP_HTML_PATH.read_text(encoding="utf-8")
        for portal_label in ("Co-Pilot", "Workday", "Naukri (2)", "LinkedIn", "Indeed / Hirist / Instahyre", "Profile / Q&amp;A"):
            self.assertIn(portal_label, html)
        self.assertIn('id="semiAutoMode" type="checkbox" checked', html)
        self.assertIn('id="max_jobs" type="number" min="1" max="50" value="2"', html)

    async def test_content_js_snapshot_limits_shadow_dom_buttons_and_submit_highlight(self):
        form_html = (FIXTURES_DIR / "form.html").read_text(encoding="utf-8")
        content_js = CONTENT_JS_PATH.read_text(encoding="utf-8")

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.set_content(form_html)
                await page.add_script_tag(content=content_js)

                snap = await page.evaluate("() => window.__AUTOPILOT_CONTENT__.buildPageSnapshot()")
                self.assertEqual(snap["platform"], "hirist")

                q_texts = [f["question_text"] for f in snap["fields"]]
                self.assertTrue(any("What is your notice period?" in q for q in q_texts))
                self.assertTrue(any("AWS experience" in q for q in q_texts))  # Shadow DOM captured!

                notice_f = next(f for f in snap["fields"] if "notice period" in f["question_text"].lower())
                self.assertEqual(notice_f["field_type"], "single_choice")
                self.assertEqual(len(notice_f["options"]), 6)
                self.assertEqual(notice_f["options"][0]["option_id"], "o1")
                self.assertEqual(notice_f["options"][0]["text"], "Immediate")
                # Ensure question text is kept separate from option labels
                self.assertNotIn("Serving Notice Period", notice_f["question_text"])

                k8s_f = next(f for f in snap["fields"] if "Kubernetes" in f["question_text"])
                self.assertEqual(k8s_f["field_type"], "number")
                self.assertEqual(k8s_f["constraints"]["min"], 0)
                self.assertEqual(k8s_f["constraints"]["max"], 20)
                self.assertTrue(k8s_f["constraints"]["integer_only"])

                overall_f = next(f for f in snap["fields"] if "overall experience" in f["question_text"].lower())
                self.assertEqual(overall_f["field_type"], "long_text")
                self.assertEqual(overall_f["constraints"]["max_chars"], 250)

                submit_texts = [b["text"] for b in snap["buttons"]["submit"]]
                blocked_texts = [b["text"] for b in snap["buttons"]["blocked"]]
                self.assertIn("Submit Application", submit_texts)
                for blocked in ("Sign in", "Back", "Close", "Cancel"):
                    self.assertIn(blocked, blocked_texts)

                hl = await page.evaluate("() => window.__AUTOPILOT_CONTENT__.highlightReviewState()")
                self.assertTrue(hl["submitHighlighted"])
                self.assertFalse(await page.evaluate("() => window.__submitClicked"))
                self.assertIsNone(await page.evaluate("() => window.__blockedClicked"))
            finally:
                await browser.close()

    async def test_fake_chatgpt_bridge_sequential_request_id_without_stale_reuse(self):
        fake_gpt_html = (FIXTURES_DIR / "fake_chatgpt.html").read_text(encoding="utf-8")
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                context = await browser.new_context()
                page = await context.new_page()
                await page.route(
                    "https://chatgpt.com/**",
                    lambda route: route.fulfill(status=200, content_type="text/html", body=fake_gpt_html),
                )
                await page.goto("https://chatgpt.com/c/test-thread", wait_until="domcontentloaded")

                res1 = await chatgpt_bridge.generate(
                    context=context,
                    prompt="[Request ID: REQ-001] What is your overall experience?",
                    request_id="REQ-001",
                    preferred="chatgpt",
                    single_line=False,
                    timeout_sec=10,
                )
                self.assertTrue(res1.ok, res1.error)
                self.assertNotEqual(res1.text, "Immediate")
                self.assertIn("5 years of overall experience", res1.text)

                res2 = await chatgpt_bridge.generate(
                    context=context,
                    prompt="[Request ID: REQ-002] Please mention your preferred locations?",
                    request_id="REQ-002",
                    preferred="chatgpt",
                    single_line=True,
                    timeout_sec=10,
                )
                self.assertTrue(res2.ok, res2.error)
                self.assertIn("Mumbai", res2.text)
                self.assertNotEqual(res2.text, res1.text)
            finally:
                await browser.close()

    async def test_unified_autofill_semi_auto_on_form_fixture(self):
        form_html = (FIXTURES_DIR / "form.html").read_text(encoding="utf-8")
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                context = await browser.new_context()
                page = await context.new_page()
                await page.route(
                    "https://www.hirist.com/job/999001/screening*",
                    lambda route: route.fulfill(status=200, content_type="text/html", body=form_html),
                )
                await page.goto("https://www.hirist.com/job/999001/screening", wait_until="domcontentloaded")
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

                import json

                async def _fake_ai(context, prompt, **kwargs):
                    req_id = kwargs.get("request_id", "REQ-001")
                    ev_match = re.search(r"\[(fact_total_experience_years|profile_total_experience_years|fact_preferred_locations|profile_preferred_locations|fact_[a-z0-9_]+|profile_[a-z0-9_]+)\]", prompt)
                    ev_id = ev_match.group(1) if ev_match else "fact_total_experience_years"
                    m_json = re.search(r"Target Fields JSON:\s*(\[.*?\])\n\nReturn ONLY", prompt, re.S)
                    specs = json.loads(m_json.group(1)) if m_json else [{"field_id": "overall_exp", "question": prompt, "answer_type": "textarea"}]
                    results = []
                    for sp in specs:
                        fid = sp["field_id"]
                        qtxt = sp.get("question", "")
                        if "Preferred Work Mode" in qtxt and sp.get("answer_type") == "select":
                            results.append({"field_id": fid, "decision": "ANSWER", "answer_type": "select", "answer_value": "Hybrid", "confidence": 0.9, "evidence": [ev_id], "requires_review": False, "reason": "Matches hybrid preference"})
                        elif sp.get("answer_type") == "checkbox":
                            cb_opts = sp.get("available_options") or ["Yes"]
                            results.append({"field_id": fid, "decision": "ANSWER", "answer_type": "checkbox", "answer_value": cb_opts[0], "confidence": 0.9, "evidence": [ev_id], "requires_review": False, "reason": "Confirmed"})
                        else:
                            results.append({"field_id": fid, "decision": "ANSWER", "answer_type": sp.get("answer_type") or "textarea", "answer_value": "I have 5 years of overall experience in Cloud and DevOps engineering.", "confidence": 0.92, "evidence": [ev_id], "requires_review": False, "reason": "Verified profile total experience"})
                    payload = json.dumps({"schema_version": "1.0", "request_id": req_id, "status": "completed", "results": results})
                    return BridgeResult(ok=True, text=payload, raw_text=payload, provider="chatgpt", request_id=req_id)

                db.upsert_skill_evidence("Kubernetes", experience_level="production", experience_years=5, evidence_sources=["resume_verified"])
                with patch("workday_portal.async_playwright", return_value=_FakePWManager()), patch(
                    "engine.answer_engine.query_shared_ai", side_effect=_fake_ai
                ):
                    result = await workday_portal.run_portal_autofill(
                        target_url="https://www.hirist.com/job/999001/screening",
                        auto_click_next=False,
                        use_chatgpt_fallback=True,
                        preferred_ai="chatgpt",
                        semi_auto=True,
                        portal_hint="board",
                    )

                self.assertEqual(result["status"], "filled", result)
                self.assertTrue(result["semi_auto_paused"], result)
                self.assertTrue(result["submit_highlighted"])
                self.assertTrue(await page.locator("#np-1").is_checked())
                self.assertEqual(await page.locator("#q_k8s").input_value(), "5")
                self.assertIn("5 years", await page.locator("#q_overall").input_value())
                self.assertEqual(await page.locator("#submitBtn").get_attribute("data-autopilot-highlighted"), "submit")
                self.assertFalse(await page.evaluate("() => window.__submitClicked"))
                self.assertIsNone(await page.evaluate("() => window.__blockedClicked"))
            finally:
                await browser.close()

    async def test_portal_adapters_and_validator_constraints(self):
        prefs = portal_adapters.normalize_preferences({})
        self.assertEqual(prefs["max_jobs"], 2)
        self.assertTrue(prefs["semi_auto"])

        ok_role, _ = portal_adapters.is_preferred_role("Senior Cloud DevOps Engineer")
        bad_role, _ = portal_adapters.is_preferred_role("Python Backend Developer")
        self.assertTrue(ok_role)
        self.assertFalse(bad_role)

        q_num = NormalizedQuestion(
            platform="generic",
            company="Test",
            job_title="DevOps",
            job_description="",
            question_id="n1",
            question_text="Years in Kubernetes",
            field_label="Years in Kubernetes",
            field_type="number",
            selector_metadata={"constraints": {"min": 0, "max": 10, "integer_only": True}},
        )
        ok_n, val_n, _ = validate_answer(q_num, "5")
        bad_n, _, _ = validate_answer(q_num, "25")
        self.assertTrue(ok_n)
        self.assertEqual(val_n, "5")
        self.assertFalse(bad_n)

        q_long = NormalizedQuestion(
            platform="generic",
            company="Test",
            job_title="DevOps",
            job_description="",
            question_id="l1",
            question_text="Describe your experience",
            field_label="Describe your experience",
            field_type="textarea",
            selector_metadata={"constraints": {"max_chars": 20}},
        )
        ok_l, val_l, _ = validate_answer(q_long, "I have 5 years of Cloud and DevOps experience.")
        self.assertTrue(ok_l)
        self.assertLessEqual(len(val_l), 20)

        # Verify LinkedIn semantic filter adapter on a mock semantic DOM
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.set_content("""
                <input placeholder="Search by title, skill, or company" />
                <input placeholder="City, state, or zip code" />
                <button type="button" aria-pressed="false">Easy Apply</button>
                """)
                adapter = portal_adapters.get_portal_filter_adapter("https://www.linkedin.com/jobs/search/")
                out = await adapter.apply_filters(page, prefs)
                self.assertEqual(out["portal"], "linkedin")
                self.assertIn("keywords", out["actions"])
                self.assertIn("easy_apply_filter", out["actions"])
            finally:
                await browser.close()


if __name__ == "__main__":
    unittest.main()
