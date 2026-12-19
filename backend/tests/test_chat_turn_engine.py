import asyncio
import json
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

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from playwright.async_api import async_playwright

import chat_turn_engine
import db
from ai_chat_bridge import BridgeResult
from adapters.naukri_adapter import NaukriAdapter


class ChatTurnEngineAcceptanceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmp.name) / "test_chat_turns.db"
        db.init_db()
        self._old_debug_dir = chat_turn_engine.DEBUG_LOGS_DIR
        chat_turn_engine.DEBUG_LOGS_DIR = Path(self._tmp.name) / "debug"

    async def asyncTearDown(self):
        db.DB_PATH = self._old_db_path
        chat_turn_engine.DEBUG_LOGS_DIR = self._old_debug_dir
        self._tmp.cleanup()

    async def _load_fixture(self, context, url: str, fixture_name: str):
        html = (FIXTURES_DIR / fixture_name).read_text(encoding="utf-8")
        page = await context.new_page()
        base_url = url.split("?")[0]
        await page.route(
            f"{base_url}*",
            lambda route: route.fulfill(status=200, content_type="text/html", body=html),
        )
        await page.goto(url, wait_until="domcontentloaded")
        return page

    async def test_1_to_5_and_11_full_naukri_chat_flow_and_sqlite_second_run(self):
        prompts_seen = []

        async def fake_ai(context, prompt, request_id="", **kwargs):
            prompts_seen.append((request_id, prompt))
            if "CI/CD" in prompt or "pipeline" in prompt:
                # Longer than 300 chars -> must be validated & trimmed to <= 300 chars
                long_txt = (
                    "I designed and operated end-to-end CI/CD pipelines across GitHub Actions, GitLab CI, Jenkins, "
                    "and Argo CD with automated Docker builds, Helm deployments to EKS/AKS clusters, Terraform IaC "
                    "validation gates, rollback hooks, and production observability alerts across multi-account AWS "
                    "environments for over five years."
                )
                return BridgeResult(ok=True, text=long_txt, provider="chatgpt", request_id=request_id)
            return BridgeResult(ok=True, text="5", provider="chatgpt", request_id=request_id)

        db.upsert_skill_evidence("Kubernetes", experience_level="production", experience_years=5, evidence_sources=["resume_verified"])
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                ctx = await browser.new_context()
                page = await self._load_fixture(ctx, "https://www.naukri.com/job-listings-demo-1", "fake_naukri_chat.html")

                # Inject extension scripts directly to check snapshot BEFORE & AFTER drawer opens
                await page.add_script_tag(content=CHAT_TURN_JS_PATH.read_text(encoding="utf-8"))
                await page.add_script_tag(content=CONTENT_JS_PATH.read_text(encoding="utf-8"))

                snap_before = await page.evaluate("() => window.__AUTOPILOT_CONTENT__.buildPageSnapshot()")
                self.assertEqual(snap_before["scope"], "page")
                self.assertGreaterEqual(len(snap_before["fields"]), 40)

                apply_btn = page.locator("#apply-button")
                before_pages = list(ctx.pages)
                await apply_btn.click()

                adapter = NaukriAdapter()
                outcome = await chat_turn_engine.watch_apply_outcome(
                    ctx, page, before_pages, apply_btn, "naukri", cfg_overrides={"overlay_watch_timeout_sec": 4}
                )
                self.assertEqual(outcome["outcome"], "overlay", outcome)

                # With drawer open, content.js snapshot reports Scope: overlay & 4 separate city options
                snap_overlay = await page.evaluate("() => window.__AUTOPILOT_CONTENT__.buildPageSnapshot()")
                self.assertEqual(snap_overlay["scope"], "overlay")
                self.assertEqual(snap_overlay["scope_summary"], "Scope: overlay (4 options)")
                turn1_f = snap_overlay["fields"][0]
                self.assertEqual(turn1_f["type"], "multi_choice")
                self.assertEqual(turn1_f["constraints"]["pick"], "exactly_one")
                self.assertEqual([o["text"] for o in turn1_f["options"]], ["Bengaluru", "Thiruvananthapuram, Kerala", "Pune, Maharashtra", "Gurgaon"])
                self.assertNotIn("Bengaluru", turn1_f["question"])
                self.assertFalse(snap_overlay["buttons"][0]["enabled"])  # Pale disabled Save retained in scan!

                telemetry_logs = []
                with patch("chat_turn_engine.query_shared_ai", side_effect=fake_ai):
                    res = await chat_turn_engine.run_chat_turn_loop(
                        ctx,
                        page,
                        initial_target=outcome["target"],
                        initial_turn=outcome["turn"],
                        portal_name="naukri",
                        job_title="Cloud Platform Engineer",
                        company="DemoCorp",
                        location="Pune",
                        on_state=lambda st: telemetry_logs.append(st.get("log", "")) if st.get("log") else None,
                        cfg_overrides={"pause_before_chat_save": False, "turn_reaction_timeout_sec": 6},
                    )

                self.assertEqual(res["status"], "APPLIED", res)
                self.assertEqual(len(res["qa_pairs"]), 4, res["qa_pairs"])
                self.assertIn("Pune, Maharashtra", res["qa_pairs"][0]["a"])
                self.assertIn("Immediate", res["qa_pairs"][1]["a"])
                self.assertEqual(res["qa_pairs"][2]["a"], "5")
                self.assertLessEqual(len(res["qa_pairs"][3]["a"]), 300)

                # Verify prompt isolation: Turn 4 was the ONLY AI call (Turns 1-3 came from profile/rules!)
                # and it contains zero text from Turns 1 or 2
                self.assertEqual(len(prompts_seen), 1, prompts_seen)
                req_id_sent, prompt4 = prompts_seen[0]
                self.assertIn(f"<<<{req_id_sent}", prompt4)
                self.assertNotIn("Thiruvananthapuram", prompt4)
                self.assertNotIn("What is your notice period", prompt4)

                # Verify Turn telemetry lines were emitted
                self.assertTrue(any("Turn 1:" in ln and "Pune, Maharashtra" in ln for ln in telemetry_logs), telemetry_logs)

                # Run 2 on the exact same fake flow -> 0 AI calls (every answer resolved from SQLite / profile!)
                prompts_seen.clear()
                page2 = await self._load_fixture(ctx, "https://www.naukri.com/job-listings-demo-2", "fake_naukri_chat.html")
                await page2.locator("#apply-button").click()
                with patch("chat_turn_engine.query_shared_ai", side_effect=fake_ai):
                    res2 = await adapter.apply_and_run_chat_turns(
                        ctx,
                        page2,
                        list(ctx.pages),
                        page2.locator("#apply-button"),
                        job_title="Cloud Platform Engineer",
                        company="DemoCorp",
                        location="Pune",
                        cfg_overrides={"pause_before_chat_save": False, "overlay_watch_timeout_sec": 4, "turn_reaction_timeout_sec": 6},
                    )
                self.assertEqual(res2["status"], "APPLIED", res2)
                self.assertEqual(len(prompts_seen), 0, f"Expected 0 AI calls on 2nd run, got {prompts_seen}")
            finally:
                await browser.close()

    async def test_6_wrong_request_id_and_bad_reply_cause_exactly_one_retry(self):
        turn_field = {
            "field_id": "t1",
            "type": "number",
            "question": "How many enterprise migrations have you led?",
            "options": [],
            "constraints": {"min": 0, "max": 30, "integer_only": True},
        }
        calls = []

        async def fake_wrong_id_then_good(context, prompt, request_id="", **kwargs):
            calls.append(request_id)
            if len(calls) == 1:
                return BridgeResult(ok=True, text="99", provider="chatgpt", request_id="R_WRONG_999")
            return BridgeResult(ok=True, text="4", provider="chatgpt", request_id=request_id)

        with patch("chat_turn_engine.query_shared_ai", side_effect=fake_wrong_id_then_good):
            dec = await chat_turn_engine.decide_turn_answer(
                turn_field,
                json.loads(chat_turn_engine.PROFILE_PATH.read_text(encoding="utf-8")),
                {"platform": "naukri", "company": "Test", "job_title": "SRE", "turn_number": 3},
                context=object(),
                request_id="R_003_abc",
            )
        self.assertEqual(dec["action"], "fill", dec)
        self.assertEqual(dec["answer_text"], "4")
        self.assertEqual(len(calls), 2)

        # Bad reply (out of range 99 > max 30 twice) on an uncached question triggers exactly 1 retry then stops
        calls2 = []
        turn_field_uncached = {
            "field_id": "t1",
            "type": "number",
            "question": "How many multi-region Kubernetes clusters have you operated?",
            "options": [],
            "constraints": {"min": 0, "max": 30, "integer_only": True},
        }

        async def fake_bad_twice(context, prompt, request_id="", **kwargs):
            calls2.append(prompt)
            return BridgeResult(ok=True, text="99", provider="chatgpt", request_id=request_id)

        with patch("chat_turn_engine.query_shared_ai", side_effect=fake_bad_twice):
            dec_bad = await chat_turn_engine.decide_turn_answer(
                turn_field_uncached,
                json.loads(chat_turn_engine.PROFILE_PATH.read_text(encoding="utf-8")),
                {"platform": "naukri", "company": "Test", "job_title": "SRE", "turn_number": 3},
                context=object(),
                request_id="R_004_def",
            )
        self.assertEqual(dec_bad["action"], "error")
        self.assertEqual(len(calls2), 2)  # initial + 1 retry only

    async def test_7_no_matching_location_skips_without_ai(self):
        ai_called = []

        async def fail_if_ai_called(*args, **kwargs):
            ai_called.append(args)
            raise AssertionError("AI must NOT be called when location matches no preference under policy=skip")

        db.upsert_skill_evidence("Kubernetes", experience_level="production", experience_years=5, evidence_sources=["resume_verified"])
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                ctx = await browser.new_context()
                page = await self._load_fixture(
                    ctx, "https://www.naukri.com/job-listings-nomatch?cities=nomatch", "fake_naukri_chat.html"
                )
                await page.locator("#apply-button").click()
                with patch("chat_turn_engine.query_shared_ai", side_effect=fail_if_ai_called):
                    res = await NaukriAdapter().apply_and_run_chat_turns(
                        ctx,
                        page,
                        list(ctx.pages),
                        page.locator("#apply-button"),
                        job_title="Cloud Engineer",
                        company="DemoCorp",
                        cfg_overrides={"on_no_matching_location": "skip", "overlay_watch_timeout_sec": 3},
                    )
                self.assertEqual(res["status"], "SKIPPED_NO_MATCHING_OPTION", res)
                self.assertIn("residing", res["reason"].lower())
                self.assertEqual(len(ai_called), 0)
            finally:
                await browser.close()

    async def test_8_disabled_save_or_stuck_turn_fails_and_captures_debug(self):
        db.upsert_skill_evidence("Kubernetes", experience_level="production", experience_years=5, evidence_sources=["resume_verified"])
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                ctx = await browser.new_context()
                page1 = await self._load_fixture(
                    ctx, "https://www.naukri.com/job-disabled?mode=disabled_save", "fake_naukri_chat.html"
                )
                await page1.locator("#apply-button").click()
                res1 = await NaukriAdapter().apply_and_run_chat_turns(
                    ctx,
                    page1,
                    list(ctx.pages),
                    page1.locator("#apply-button"),
                    cfg_overrides={"pause_before_chat_save": False, "overlay_watch_timeout_sec": 3, "turn_reaction_timeout_sec": 2},
                )
                self.assertEqual(res1["status"], "FAILED", res1)
                self.assertTrue(res1.get("debug", {}).get("file"), res1)
                self.assertTrue(Path(res1["debug"]["file"]).exists())

                page2 = await self._load_fixture(
                    ctx, "https://www.naukri.com/job-stuck?mode=stuck", "fake_naukri_chat.html"
                )
                await page2.locator("#apply-button").click()
                res2 = await NaukriAdapter().apply_and_run_chat_turns(
                    ctx,
                    page2,
                    list(ctx.pages),
                    page2.locator("#apply-button"),
                    cfg_overrides={"pause_before_chat_save": False, "overlay_watch_timeout_sec": 3, "turn_reaction_timeout_sec": 1},
                )
                self.assertEqual(res2["status"], "FAILED", res2)
            finally:
                await browser.close()

    async def test_9_and_10_iframe_shadow_and_generic_markup_pass(self):
        db.upsert_skill_evidence("Kubernetes", experience_level="production", experience_years=5, evidence_sources=["resume_verified"])
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                ctx = await browser.new_context()
                adapter = NaukriAdapter()

                # Iframe variant
                p_iframe = await self._load_fixture(ctx, "https://www.naukri.com/job-iframe", "fake_naukri_chat_iframe.html")
                await p_iframe.locator("#apply-button").click()
                r_if = await adapter.apply_and_run_chat_turns(
                    ctx, p_iframe, list(ctx.pages), cfg_overrides={"pause_before_chat_save": False, "overlay_watch_timeout_sec": 4, "turn_reaction_timeout_sec": 4}
                )
                self.assertEqual(r_if["status"], "APPLIED", r_if)

                # Open Shadow Root variant
                p_shadow = await self._load_fixture(ctx, "https://www.naukri.com/job-shadow", "fake_naukri_chat_shadow.html")
                await p_shadow.locator("#apply-button").click()
                r_sh = await adapter.apply_and_run_chat_turns(
                    ctx, p_shadow, list(ctx.pages), cfg_overrides={"pause_before_chat_save": False, "overlay_watch_timeout_sec": 4, "turn_reaction_timeout_sec": 4}
                )
                self.assertEqual(r_sh["status"], "APPLIED", r_sh)

                # Non-Naukri generic dialog wizard with completely different classes & wording
                p_gen = await self._load_fixture(ctx, "https://www.linkedin.com/jobs/view/42", "fake_generic_chat.html")
                await p_gen.locator("#startApply").click()
                out_gen = await chat_turn_engine.watch_apply_outcome(
                    ctx, p_gen, list(ctx.pages), p_gen.locator("#startApply"), "linkedin", cfg_overrides={"overlay_watch_timeout_sec": 4}
                )
                self.assertEqual(out_gen["outcome"], "overlay", out_gen)
                r_gen = await chat_turn_engine.run_chat_turn_loop(
                    ctx,
                    p_gen,
                    initial_target=out_gen["target"],
                    initial_turn=out_gen["turn"],
                    portal_name="linkedin",
                    cfg_overrides={"pause_before_chat_save": False, "turn_reaction_timeout_sec": 4},
                )
                self.assertEqual(r_gen["status"], "APPLIED", r_gen)
            finally:
                await browser.close()

    async def test_outcome_watcher_external_redirect_and_debug_capture(self):
        db.upsert_skill_evidence("Kubernetes", experience_level="production", experience_years=5, evidence_sources=["resume_verified"])
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                ctx = await browser.new_context()
                page = await ctx.new_page()
                await page.route("https://www.naukri.com/job-ext", lambda r: r.fulfill(status=200, content_type="text/html", body="<button id='apply'>Apply</button><script>document.getElementById('apply').onclick = () => window.open('https://careers.externalcompany.com/apply');</script>"))
                await page.route("https://careers.externalcompany.com/*", lambda r: r.fulfill(status=200, content_type="text/html", body="<h1>Company Site</h1>"))
                await page.goto("https://www.naukri.com/job-ext", wait_until="domcontentloaded")

                before = list(ctx.pages)
                await page.locator("#apply").click()
                out = await chat_turn_engine.watch_apply_outcome(
                    ctx, page, before, page.locator("#apply"), "naukri", cfg_overrides={"overlay_watch_timeout_sec": 3}
                )
                self.assertEqual(out["outcome"], "external_redirect", out)
                # External tab must have been closed
                self.assertEqual(len([p for p in ctx.pages if not p.is_closed()]), 1)

                # Verify Debug capture produces JSON + PNG screenshot
                p_chat = await self._load_fixture(ctx, "https://www.naukri.com/job-dbg", "fake_naukri_chat.html")
                await p_chat.locator("#apply-button").click()
                await asyncio.sleep(0.3)
                dbg = await chat_turn_engine.save_debug_capture(p_chat, reason="unit_debug")
                self.assertEqual(dbg["status"], "ok")
                self.assertTrue(Path(dbg["file"]).exists())
                self.assertTrue(Path(dbg["screenshot"]).exists())
                dump = json.loads(Path(dbg["file"]).read_text(encoding="utf-8"))
                self.assertTrue(dump["overlay_found"])
                self.assertNotIn("<script", dump["overlay_html"].lower())
            finally:
                await browser.close()

    async def test_real_naukri_drawer_sibling_labels_and_parent_disabled_save(self):
        db.upsert_skill_evidence("Kubernetes", experience_level="production", experience_years=5, evidence_sources=["resume_verified"])
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                ctx = await browser.new_context()
                page = await self._load_fixture(
                    ctx,
                    "https://www.naukri.com/job-listings-devops-engineer-2026-infosys",
                    "real_naukri_drawer.html",
                )
                await page.add_script_tag(content=CHAT_TURN_JS_PATH.read_text(encoding="utf-8"))
                snap = await page.evaluate("() => window.__AUTOPILOT_CHAT_TURN__.readCurrentChatTurn()")
                self.assertIsNotNone(snap)
                self.assertEqual(snap["scope_summary"], "Scope: overlay (4 options)")
                field = snap["fields"][0]
                self.assertEqual(
                    [o["text"] for o in field["options"]],
                    ["Bengaluru", "Thiruvananthapuram, Kerala", "Pune, Maharashtra", "Gurgaon"],
                )
                self.assertFalse(snap["buttons"][0]["enabled"])
                self.assertEqual(snap["buttons"][0]["text"], "Save")

                # Run full loop without AI: must click <label for="Pune, Maharashtra">, verify input.checked,
                # wait for parent .disabled class to disappear, click div.sendMsg, and detect Applied confirmation
                res = await chat_turn_engine.run_chat_turn_loop(
                    ctx,
                    page,
                    initial_target=page,
                    initial_turn=snap,
                    portal_name="naukri",
                    job_title="DevOps Engineer 2026",
                    company="Infosys",
                    location="Pune",
                    cfg_overrides={"pause_before_chat_save": False, "turn_reaction_timeout_sec": 4},
                )
                self.assertEqual(res["status"], "APPLIED", res)
                self.assertEqual(res["qa_pairs"][0]["a"], "Pune, Maharashtra")
            finally:
                await browser.close()

    async def test_rejects_job_tile_overlay_and_uses_form_path_for_labelled_inputs(self):
        oracle_email_like_html = """<!DOCTYPE html>
        <html><head><style>
          .job-preview-bg { position: fixed; right: 20px; top: 20px; width: 420px; height: 480px; z-index: 200; background: #fff; }
          .chip { cursor: pointer; }
        </style></head><body>
          <div class="job-preview-bg">
            <h3>Ai Architect</h3>
            <div>
              <div class="chip">Bangalore, Karnataka, India</div>
              <div class="chip">Posted on 12/09/2026</div>
              <div class="chip">TRENDING</div>
            </div>
            <p>JOB DESCRIPTION</p><p>RESPONSIBILITIES</p>
            <button>APPLY NOW</button><button>SEE MORE JOBS</button><button>Zoom In</button><button>Zoom Out</button>
          </div>
          <form id="applyEmailForm">
            <label for="primary-email-0">Email Address *</label>
            <input id="primary-email-0" name="primary-email" type="email" autocomplete="email" aria-required="true" />
            <label for="legal-disclaimer-checkbox">I agree with the terms and conditions</label>
            <input id="legal-disclaimer-checkbox" type="checkbox" />
            <button type="button">NEXT</button>
          </form>
        </body></html>"""
        db.upsert_skill_evidence("Kubernetes", experience_level="production", experience_years=5, evidence_sources=["resume_verified"])
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                ctx = await browser.new_context()
                page = await ctx.new_page()
                await page.set_content(oracle_email_like_html)
                await page.add_script_tag(content=CHAT_TURN_JS_PATH.read_text(encoding="utf-8"))
                await page.add_script_tag(content=CONTENT_JS_PATH.read_text(encoding="utf-8"))

                ov = await page.evaluate("() => window.__AUTOPILOT_CHAT_TURN__.findActiveOverlay()")
                self.assertIsNone(ov)
                snap = await page.evaluate("() => window.__AUTOPILOT_CONTENT__.buildPageSnapshot()")
                self.assertEqual(snap["stage"], "page_form")
                self.assertEqual(snap["scope"], "page")
                labels = [f["label"] for f in snap["fields"]]
                self.assertTrue(any("Email Address" in lbl for lbl in labels), labels)
            finally:
                await browser.close()


if __name__ == "__main__":
    unittest.main()
