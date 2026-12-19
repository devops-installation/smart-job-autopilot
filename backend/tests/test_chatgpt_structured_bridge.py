import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import ai_chat_bridge
import db
from adapters.generic_adapter import GenericAdapter
from engine.ai_contract import parse_and_validate_ai_response
from engine.ai_engine import query_shared_ai, query_structured_ai
from engine.answer_engine import SharedAnswerEngine
from engine.models import AnswerDecision, NormalizedQuestion

CHROME_EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def _sample_json(
    *,
    request_id: str = "REQ-100",
    field_id: str = "f_shift",
    decision: str = "ANSWER",
    answer_type: str = "radio",
    answer_value: str = "Yes",
    evidence: list[str] | None = None,
    extra_results: list[dict] | None = None,
) -> str:
    results = [
        {
            "field_id": field_id,
            "decision": decision,
            "answer_type": answer_type,
            "answer_value": answer_value,
            "confidence": 0.94,
            "evidence": ["fact_willing_to_relocate"] if evidence is None else evidence,
            "requires_review": decision == "REVIEW",
            "reason": "Verified from candidate profile",
        }
    ]
    if extra_results:
        results.extend(extra_results)
    return json.dumps(
        {
            "schema_version": "1.0",
            "request_id": request_id,
            "status": "completed",
            "results": results,
        }
    )


class TestChatGPTStructuredBridge(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db = db.DB_PATH
        db.DB_PATH = Path(self._tmp.name) / "test_bridge.db"
        db.init_db()
        db.seed_canonical_knowledge(seed_qa_bank=True)

    def tearDown(self):
        db.DB_PATH = self._old_db
        self._tmp.cleanup()

    def test_01_valid_json_and_markdown_code_fences(self):
        raw = _sample_json()
        parsed, err = parse_and_validate_ai_response(
            raw,
            expected_request_id="REQ-100",
            expected_field_ids=["f_shift"],
            allowed_evidence_ids={"fact_willing_to_relocate"},
            field_options_by_id={"f_shift": ["Yes", "No"]},
            field_types_by_id={"f_shift": "radio"},
        )
        self.assertIsNotNone(parsed, err)
        self.assertEqual(parsed.results[0].answer_value, "Yes")

        fenced = f"Here is the output:\n```json\n{raw}\n```"
        parsed2, err2 = parse_and_validate_ai_response(
            fenced,
            expected_request_id="REQ-100",
            expected_field_ids=["f_shift"],
            allowed_evidence_ids={"fact_willing_to_relocate"},
            field_options_by_id={"f_shift": ["Yes", "No"]},
            field_types_by_id={"f_shift": "radio"},
        )
        self.assertIsNotNone(parsed2, err2)
        self.assertEqual(parsed2.results[0].decision, "ANSWER")

    def test_02_reject_malformed_json_and_wrong_request_id(self):
        bad, err = parse_and_validate_ai_response(
            "{not valid json}",
            expected_request_id="REQ-100",
            expected_field_ids=["f_shift"],
            allowed_evidence_ids={"fact_willing_to_relocate"},
        )
        self.assertIsNone(bad)
        self.assertIn("Malformed JSON", err)

        wrong_id, err2 = parse_and_validate_ai_response(
            _sample_json(request_id="REQ-099"),
            expected_request_id="REQ-100",
            expected_field_ids=["f_shift"],
            allowed_evidence_ids={"fact_willing_to_relocate"},
        )
        self.assertIsNone(wrong_id)
        self.assertIn("Wrong request_id", err2)

    def test_03_reject_missing_duplicate_and_unknown_field_ids(self):
        dup_json = _sample_json(
            extra_results=[
                {
                    "field_id": "f_shift",
                    "decision": "ANSWER",
                    "answer_type": "radio",
                    "answer_value": "Yes",
                    "confidence": 0.9,
                    "evidence": ["fact_willing_to_relocate"],
                    "requires_review": False,
                    "reason": "Duplicate",
                }
            ]
        )
        res_dup, err_dup = parse_and_validate_ai_response(
            dup_json,
            expected_request_id="REQ-100",
            expected_field_ids=["f_shift"],
            allowed_evidence_ids={"fact_willing_to_relocate"},
        )
        self.assertIsNone(res_dup)
        self.assertIn("Duplicate field_id", err_dup)

        res_miss, err_miss = parse_and_validate_ai_response(
            _sample_json(field_id="f_shift"),
            expected_request_id="REQ-100",
            expected_field_ids=["f_shift", "f_other"],
            allowed_evidence_ids={"fact_willing_to_relocate"},
        )
        self.assertIsNone(res_miss)
        self.assertIn("Missing expected field_id", err_miss)

        res_unk, err_unk = parse_and_validate_ai_response(
            _sample_json(field_id="f_unknown"),
            expected_request_id="REQ-100",
            expected_field_ids=["f_shift"],
            allowed_evidence_ids={"fact_willing_to_relocate"},
        )
        self.assertIsNone(res_unk)
        self.assertIn("Unknown field_id", err_unk)

    def test_04_reject_invalid_options_and_missing_or_unsupported_evidence(self):
        res_opt, err_opt = parse_and_validate_ai_response(
            _sample_json(answer_value="Maybe"),
            expected_request_id="REQ-100",
            expected_field_ids=["f_shift"],
            allowed_evidence_ids={"fact_willing_to_relocate"},
            field_options_by_id={"f_shift": ["Yes", "No"]},
            field_types_by_id={"f_shift": "radio"},
        )
        self.assertIsNone(res_opt)
        self.assertIn("Invalid option", err_opt)

        res_no_ev, err_no_ev = parse_and_validate_ai_response(
            _sample_json(evidence=[]),
            expected_request_id="REQ-100",
            expected_field_ids=["f_shift"],
            allowed_evidence_ids={"fact_willing_to_relocate"},
        )
        self.assertIsNone(res_no_ev)
        self.assertIn("verified evidence", err_no_ev)

        res_bad_ev, err_bad_ev = parse_and_validate_ai_response(
            _sample_json(evidence=["invented_fact"]),
            expected_request_id="REQ-100",
            expected_field_ids=["f_shift"],
            allowed_evidence_ids={"fact_willing_to_relocate"},
        )
        self.assertIsNone(res_bad_ev)
        self.assertIn("Unsupported evidence", err_bad_ev)

    def test_05_browser_unavailable_and_disconnect_states(self):
        res = asyncio.run(query_shared_ai(None, "hello", request_id="REQ-201"))
        self.assertFalse(res.ok)
        self.assertEqual(res.state, "Disconnected")

        st = asyncio.run(ai_chat_bridge.get_chatgpt_bridge_status(None))
        self.assertEqual(st["status"], "Disconnected")

        closed_page = MagicMock()
        closed_page.is_closed.return_value = True
        ctx = MagicMock()
        ctx.pages = [closed_page]
        res_disc = asyncio.run(ai_chat_bridge.chatgpt_bridge.generate(ctx, "hello", request_id="REQ-202"))
        self.assertFalse(res_disc.ok)
        self.assertEqual(res_disc.state, "Disconnected")

    @unittest.skipUnless(Path(CHROME_EXE).exists(), "Chrome executable not found")
    def test_06_auth_required_generation_timeout_no_blind_resend_and_serialization(self):
        async def _run():
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(executable_path=CHROME_EXE, headless=True)
                try:
                    ctx = await browser.new_context()
                    page = await ctx.new_page()
                    await page.route(
                        "https://chatgpt.com/**",
                        lambda route: route.fulfill(
                            status=200,
                            content_type="text/html",
                            body="<html><body><button>Log in</button><button>Sign up for free</button></body></html>",
                        ),
                    )
                    await page.goto("https://chatgpt.com/")
                    st = await ai_chat_bridge.get_chatgpt_bridge_status(ctx)
                    self.assertEqual(st["status"], "Authentication Required")
                    res_auth = await ai_chat_bridge.chatgpt_bridge.generate(ctx, "hi", request_id="REQ-301")
                    self.assertFalse(res_auth.ok)
                    self.assertEqual(res_auth.state, "Authentication Required")

                    # Authenticated mock ChatGPT page that times out on generation -> must NOT blindly resend
                    await page.unroute("https://chatgpt.com/**")
                    await page.route(
                        "https://chatgpt.com/**",
                        lambda route: route.fulfill(
                            status=200,
                            content_type="text/html",
                            body="""
                            <html><body>
                              <div id="prompt-textarea" contenteditable="true" class="ProseMirror" role="textbox"></div>
                              <button data-testid="send-button" onclick="window.__sendCount = (window.__sendCount||0)+1;">Send</button>
                            </body></html>
                            """,
                        ),
                    )
                    await page.goto("https://chatgpt.com/")
                    res_to = await ai_chat_bridge.chatgpt_bridge.generate(
                        ctx, "REQ-302 prompt", request_id="REQ-302", timeout_sec=1, retries=2
                    )
                    self.assertFalse(res_to.ok)
                    self.assertEqual(res_to.state, "Error")
                    send_count = await page.evaluate("() => window.__sendCount || 0")
                    self.assertEqual(send_count, 1, "Must NEVER blindly resend after submission timeout")

                    # Concurrent request serialization via _BRIDGE_LOCK
                    order = []

                    async def fake_wait(*args, **kwargs):
                        req = kwargs.get("request_id", "")
                        order.append(f"start:{req}")
                        await asyncio.sleep(0.15)
                        order.append(f"end:{req}")
                        return f"{req} ok", f"t_{req}", ""

                    with patch("ai_chat_bridge._wait_for_completed_dom_reply", side_effect=fake_wait):
                        r1, r2 = await asyncio.gather(
                            ai_chat_bridge.chatgpt_bridge.generate(ctx, "p1", request_id="REQ-401", retries=0),
                            ai_chat_bridge.chatgpt_bridge.generate(ctx, "p2", request_id="REQ-402", retries=0),
                        )
                    self.assertTrue(r1.ok and r2.ok)
                    self.assertEqual(order[1].split(":")[1], order[0].split(":")[1], f"Requests overlapped: {order}")
                finally:
                    await browser.close()

        asyncio.run(_run())

    def test_07_stale_response_rejection(self):
        ok, err = ai_chat_bridge.validate_response_for_request("REQ-998 stale answer", "REQ-999")
        self.assertFalse(ok)
        self.assertIn("REQ-998", err)

    @unittest.skipUnless(Path(CHROME_EXE).exists(), "Chrome executable not found")
    def test_08_mocked_chatgpt_e2e_single_form_playwright(self):
        form_html = """
        <!DOCTYPE html>
        <html>
        <head><title>CoverGo Test Application</title></head>
        <body>
          <form>
            <div class="q-block"><label for="fn">First name *</label><input id="fn" type="text" required /></div>
            <div class="q-block"><label for="dob">Date of Birth *</label><input id="dob" type="date" required /></div>
            <div class="q-block"><label for="custom_hw">Specify your laptop specs for remote work *</label><input id="custom_hw" type="text" required /></div>
            <button type="button" onclick="window.__submitted = true">Submit Application</button>
          </form>
        </body>
        </html>
        """

        async def _run():
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(executable_path=CHROME_EXE, headless=True)
                try:
                    page = await browser.new_page()
                    await page.set_content(form_html)
                    adapter = GenericAdapter()
                    raw_fields = await adapter.extract_form_fields(page)
                    norms = adapter.normalize_questions(raw_fields, {"company": "CoverGo", "job_title": "Cloud Engineer"})

                    engine = SharedAnswerEngine()
                    ai_calls = []

                    async def fake_ai(**kwargs):
                        req_id = kwargs.get("request_id", "")
                        ai_calls.append(req_id)
                        payload = json.dumps(
                            {
                                "schema_version": "1.0",
                                "request_id": req_id,
                                "status": "completed",
                                "results": [
                                    {
                                        "field_id": "custom_hw",
                                        "decision": "ANSWER",
                                        "answer_type": "text",
                                        "answer_value": "Personal laptop 16GB RAM 512GB SSD",
                                        "confidence": 0.9,
                                        "evidence": ["fact_willing_to_relocate"],
                                        "requires_review": False,
                                        "reason": "Mocked structured AI answer",
                                    }
                                ],
                            }
                        )
                        return ai_chat_bridge.BridgeResult(ok=True, text=payload, raw_text=payload, provider="chatgpt", request_id=req_id, state="Connected")

                    with patch("engine.answer_engine.query_shared_ai", side_effect=fake_ai):
                        for idx, (nq, raw) in enumerate(zip(norms, raw_fields), start=1):
                            nq.question_number = idx
                            nq.request_id = f"REQ-{idx:03d}"
                            dec = await engine.decide(nq, use_ai=True)
                            self.assertTrue(dec.valid, dec.error_message)
                            ok_fill, err = await adapter.fill_single_field(page, dec, raw)
                            self.assertTrue(ok_fill, err)
                            ok_ver, ver_val = await adapter.verify_single_field(page, dec, raw)
                            self.assertTrue(ok_ver, ver_val)
                            db.record_application_field_result(
                                original_question=nq.question_text,
                                answer_value=dec.answer,
                                dom_readback_value=ver_val,
                                canonical_fact_key=dec.canonical_fact_key,
                                field_type=nq.field_type,
                                answer_source=dec.answer_source,
                                verification_status="verified",
                                confidence=dec.confidence,
                                portal="generic",
                                company="CoverGo",
                            )

                    # Only the 1 truly unknown field hit AI; First Name & DOB resolved locally!
                    self.assertEqual(len(ai_calls), 1)
                    self.assertEqual(await page.locator("#fn").input_value(), "Shubham")
                    self.assertEqual(await page.locator("#dob").input_value(), "1994-01-08")
                    self.assertEqual(await page.locator("#custom_hw").input_value(), "Personal laptop 16GB RAM 512GB SSD")
                    self.assertFalse(await page.evaluate("() => Boolean(window.__submitted)"))
                    self.assertEqual(len(db.list_application_field_results(limit=10)), 3)
                finally:
                    await browser.close()

        asyncio.run(_run())

    @unittest.skipUnless(os.getenv("RUN_LIVE_CHATGPT_TESTS") == "1", "Opt-in live signed-in ChatGPT CDP test")
    def test_09_optional_live_signed_in_chatgpt_session(self):
        async def _run():
            async with async_playwright() as pw:
                browser = await pw.chromium.connect_over_cdp("http://localhost:9222")
                ctx = browser.contexts[0]
                st = await ai_chat_bridge.get_chatgpt_bridge_status(ctx)
                self.assertEqual(st["status"], "Connected", st)
                q = NormalizedQuestion(
                    platform="generic",
                    company="LiveTest",
                    job_title="DevOps Engineer",
                    job_description="",
                    question_id="live_q1",
                    question_text="Briefly state candidate primary cloud skill.",
                    field_label="Primary cloud skill",
                    field_type="text",
                )
                parsed, bridge_res, err = await query_structured_ai(
                    ctx,
                    [q],
                    db.get_runtime_profile_data(),
                    facts_by_key={f["fact_key"]: f for f in db.list_candidate_facts()},
                    request_id="REQ-LIVE-001",
                )
                self.assertTrue(bridge_res.ok, bridge_res.error)
                self.assertIsNotNone(parsed, err)

        asyncio.run(_run())

    def test_10_phase1_contract_edge_cases_and_naukri_separation(self):
        from engine.ai_engine import build_chat_turn_prompt

        # Missing request_id
        missing_req = json.dumps({"schema_version": "1.0", "status": "completed", "results": []})
        res, err = parse_and_validate_ai_response(missing_req, expected_request_id="REQ-1", expected_field_ids=["f1"], allowed_evidence_ids={"fact_1"})
        self.assertIsNone(res)
        self.assertIn("Schema validation failed", err)

        # profile_none forbidden as affirmative evidence
        pnone = _sample_json(evidence=["profile_none"])
        res_pn, err_pn = parse_and_validate_ai_response(pnone, expected_request_id="REQ-100", expected_field_ids=["f_shift"], allowed_evidence_ids={"profile_none"})
        self.assertIsNone(res_pn)
        self.assertIn("profile_none", err_pn)

        # Incomplete status != completed rejected for ANSWER
        partial_json = json.dumps({
            "schema_version": "1.0", "request_id": "REQ-100", "status": "partial",
            "results": [{"field_id": "f_shift", "decision": "ANSWER", "answer_type": "radio", "answer_value": "Yes", "confidence": 0.95, "evidence": ["fact_1"], "requires_review": False, "reason": "Partial"}],
        })
        res_st, err_st = parse_and_validate_ai_response(partial_json, expected_request_id="REQ-100", expected_field_ids=["f_shift"], allowed_evidence_ids={"fact_1"}, field_options_by_id={"f_shift": ["Yes", "No"]}, field_types_by_id={"f_shift": "radio"})
        self.assertIsNone(res_st)
        self.assertIn("Incomplete AI response status", err_st)

        # Mismatched answer_type (number field receiving date)
        bad_type = _sample_json(field_id="f_yrs", answer_type="date", answer_value="2025-01-01", evidence=["fact_1"])
        res_t, err_t = parse_and_validate_ai_response(bad_type, expected_request_id="REQ-100", expected_field_ids=["f_yrs"], allowed_evidence_ids={"fact_1"}, field_types_by_id={"f_yrs": "number"})
        self.assertIsNone(res_t)
        self.assertIn("Mismatched answer_type", err_t)

        # Invalid checkbox selection
        bad_cb = _sample_json(field_id="f_cb", answer_type="checkbox", answer_value="Not an option", evidence=["fact_1"])
        res_cb, err_cb = parse_and_validate_ai_response(bad_cb, expected_request_id="REQ-100", expected_field_ids=["f_cb"], allowed_evidence_ids={"fact_1"}, field_options_by_id={"f_cb": ["AWS", "GCP"]}, field_types_by_id={"f_cb": "checkbox"})
        self.assertIsNone(res_cb)
        self.assertIn("Invalid option", err_cb)

        # Low-confidence and REVIEW decision routed to manual review in SharedAnswerEngine
        engine = SharedAnswerEngine()
        q = NormalizedQuestion(platform="generic", company="Test", job_title="DevOps", job_description="", question_id="q_unk", question_number=1, question_text="Do you have proprietary hardware lab access?", field_label="Hardware lab access", field_type="text", required=True)
        low_conf_json = json.dumps({
            "schema_version": "1.0", "request_id": "REQ-001", "status": "completed",
            "results": [{"field_id": "q_unk", "decision": "ANSWER", "answer_type": "text", "answer_value": "Yes", "confidence": 0.45, "evidence": ["fact_willing_to_relocate"], "requires_review": False, "reason": "Uncertain"}],
        })
        with patch("engine.answer_engine.query_shared_ai", new=AsyncMock(return_value=ai_chat_bridge.BridgeResult(ok=True, text=low_conf_json, raw_text=low_conf_json, provider="chatgpt", request_id="REQ-001"))):
            dec_low = asyncio.run(engine.decide(q, context=object(), use_ai=True))
        self.assertTrue(dec_low.unresolved)
        self.assertEqual(dec_low.verification_status, "REVIEW")

        # Naukri conversational chat workflow stays separate (uses <<<REQ ...>>> marker prompt, NOT JSON schema)
        naukri_prompt = build_chat_turn_prompt({"question": "Describe CI/CD", "type": "short_text"}, db.get_runtime_profile_data(), {"job_title": "DevOps"}, request_id="R_N1")
        self.assertIn("<<<R_N1", naukri_prompt)
        self.assertNotIn('"schema_version"', naukri_prompt)

    @unittest.skipUnless(Path(CHROME_EXE).exists(), "Chrome executable not found")
    def test_11_phase2_partial_stream_timeout_and_no_gemini_fallback(self):
        async def _run():
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(executable_path=CHROME_EXE, headless=True)
                try:
                    ctx = await browser.new_context()
                    page = await ctx.new_page()
                    # Only Gemini open -> preferred='chatgpt' must NOT fall back to Gemini!
                    await page.route("https://gemini.google.com/**", lambda r: r.fulfill(status=200, content_type="text/html", body="<html><body><div contenteditable='true'></div></body></html>"))
                    await page.goto("https://gemini.google.com/app")
                    found_pg, found_prov = await ai_chat_bridge.find_ai_tab(ctx, preferred="chatgpt")
                    self.assertIsNone(found_pg)
                    self.assertEqual(found_prov, "")

                    # Streaming ChatGPT turn that never stops -> partial text MUST NOT be returned on timeout
                    await page.route("https://chatgpt.com/**", lambda r: r.fulfill(
                        status=200,
                        content_type="text/html",
                        body="""
                        <html><body>
                          <div id="prompt-textarea" contenteditable="true" class="ProseMirror" role="textbox"></div>
                          <button data-testid="send-button">Send</button>
                          <button data-testid="stop-button">Stop generating</button>
                          <div data-message-author-role="user">REQ-PARTIAL prompt</div>
                          <div data-message-author-role="assistant" data-message-id="m_partial"><div class="markdown">{"schema_version":"1.0","partial_streaming":</div></div>
                        </body></html>
                        """,
                    ))
                    await page.goto("https://chatgpt.com/")
                    txt, tid, err = await ai_chat_bridge._wait_for_completed_dom_reply(
                        page, provider="chatgpt", before_count=0, before_turn_ids=[], request_id="REQ-PARTIAL", timeout_sec=1
                    )
                    self.assertEqual(txt, "")
                    self.assertIn("timed out", err.lower())
                finally:
                    await browser.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
