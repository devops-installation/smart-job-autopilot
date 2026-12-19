import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from playwright.async_api import async_playwright

import db
import workday_portal
from adapters.base_adapter import BasePlatformAdapter
from adapters.hirist_adapter import HiristAdapter

# Digit-leading group ID matching live Hirist DOM (must stay valid with CSS [id="..."] / CSS.escape)
Q3_GID = "6afeee5165f95f745225b5e8"


class _DummyAdapter(BasePlatformAdapter):
    platform_name = "dummy"

    async def detect_platform(self, page):
        return True

    async def extract_job_details(self, page):
        return {"platform": "dummy", "company": "Test", "job_title": "DevOps Engineer", "job_description": ""}

    async def extract_form_fields(self, page):
        return []

    def normalize_questions(self, raw_fields, job_details):
        return []


class _FakeCDPBrowser:
    def __init__(self, context):
        self.contexts = [context]

    async def close(self):
        return None


def _hirist_6opt_html(*, broken_immediate: bool = False, precheck_q1_alt: bool = False) -> str:
    options = [
        "Immediate",
        "15 Days or less",
        "1 Months",
        "2 Months",
        "3 Months",
        "Serving Notice Period",
    ]
    extra_css = (
        f"label[for='{Q3_GID}-op-1'] {{ pointer-events: none; }}"
        if broken_immediate
        else ""
    )
    opt_blocks = []
    for idx, label in enumerate(options, start=1):
        op_id = f"{Q3_GID}-op-{idx}"
        disabled_attr = " disabled" if (broken_immediate and idx == 1) else ""
        checked_attr = " checked" if (precheck_q1_alt and idx == 2) else ""
        opt_blocks.append(
            f'        <div class="radio-container-hirist radio-container">\n'
            f'          <input type="radio" id="{op_id}" name="{Q3_GID}" value="{idx - 1}"{disabled_attr}{checked_attr}>\n'
            f'          <label for="{op_id}">{label}</label>\n'
            f'        </div>'
        )
    options_html = "\n".join(opt_blocks)
    return f"""<!DOCTYPE html>
<html>
<head>
  <title>Job Application Screening | Virtusa - Cloud Platform Engineer | 1684762</title>
  <style>
    .single-answer-question-container {{ width: 640px; margin: 16px 0; }}
    .radio-container-hirist {{ width: 640px; display: block; padding: 6px 0; }}
    .radio-container-hirist input[type="radio"] {{ display: none; }}
    .radio-container-hirist label {{ display: inline-block; width: 140px; cursor: pointer; }}
    {extra_css}
  </style>
</head>
<body>
  <div id="app">
    <div class="single-answer-question-container" id="{Q3_GID}">
      <div class="question-text "><div class="question-num">3. </div><div class="mandatory-question">What is your notice period?</div></div>
      <div class="answer-options">
{options_html}
      </div>
    </div>

    <div style="margin-top: 24px;">
      <button type="button" id="cancelBtn" onclick="window.__cancelClicked = true;">Cancel</button>
      <button type="submit" id="submitBtn" onclick="window.__submitClicked = true;">Submit Application</button>
    </div>
  </div>
  <script>
    window.__cancelClicked = false;
    window.__submitClicked = false;
  </script>
</body>
</html>"""


class RadioSelectionRegressionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmp.name) / "test_radio.db"
        db.init_db()

    async def asyncTearDown(self):
        db.DB_PATH = self._old_db_path
        self._tmp.cleanup()

    async def test_1_native_visible_html_radio_selection(self):
        html = """<!DOCTYPE html><html><body>
        <fieldset data-autopilot-container-qid="q_native">
          <legend>What is your notice period?</legend>
          <input type="radio" id="n1" name="np" value="Immediate"><label for="n1">Immediate</label>
          <input type="radio" id="n2" name="np" value="1 Month"><label for="n2">1 Month</label>
          <input type="radio" id="n3" name="np" value="2 Months"><label for="n3">2 Months</label>
        </fieldset>
        </body></html>"""
        adapter = _DummyAdapter()
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.set_content(html)
                ok, reason = await adapter.select_radio_option(
                    page,
                    "q_native",
                    "Immediate",
                    {"container_locator": "[data-autopilot-container-qid='q_native']"},
                )
                self.assertTrue(ok, reason)
                self.assertTrue(await page.locator("#n1").is_checked())
                self.assertFalse(await page.locator("#n2").is_checked())
                self.assertFalse(await page.locator("#n3").is_checked())
            finally:
                await browser.close()

    async def test_2_hidden_radio_selection_via_associated_label(self):
        adapter = HiristAdapter()
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.set_content(_hirist_6opt_html())
                fields = await adapter.extract_form_fields(page)
                self.assertEqual(len(fields), 1)
                q3 = fields[0]
                op2 = page.locator(f"[id='{Q3_GID}-op-2']")
                self.assertFalse(await op2.is_visible())

                ok, reason = await adapter.select_radio_option(
                    page,
                    q3["question_id"],
                    "15 Days or less",
                    q3,
                )
                self.assertTrue(ok, reason)
                self.assertTrue(await op2.is_checked())
            finally:
                await browser.close()

    async def test_3_custom_aria_radio_selection(self):
        html = """<!DOCTYPE html><html><body>
        <div role="radiogroup" data-autopilot-container-qid="q_aria">
          <div>What is your notice period?</div>
          <div id="a1" role="radio" aria-checked="false" tabindex="0">Immediate</div>
          <div id="a2" role="radio" aria-checked="false" tabindex="0">15 Days or less</div>
          <div id="a3" role="radio" aria-checked="false" tabindex="0">1 Months</div>
        </div>
        <script>
          document.querySelectorAll('[role="radio"]').forEach((el) => {
            el.addEventListener('click', () => {
              document.querySelectorAll('[role="radio"]').forEach((peer) => {
                peer.setAttribute('aria-checked', 'false');
              });
              el.setAttribute('aria-checked', 'true');
            });
          });
        </script>
        </body></html>"""
        adapter = _DummyAdapter()
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.set_content(html)
                ok, reason = await adapter.select_radio_option(
                    page,
                    "q_aria",
                    "Immediate",
                    {"container_locator": "[data-autopilot-container-qid='q_aria']"},
                )
                self.assertTrue(ok, reason)
                self.assertEqual(await page.locator("#a1").get_attribute("aria-checked"), "true")
                self.assertEqual(await page.locator("#a2").get_attribute("aria-checked"), "false")
                self.assertEqual(await page.locator("#a3").get_attribute("aria-checked"), "false")
            finally:
                await browser.close()

    async def test_4_and_5_hirist_immediate_and_other_five_unselected(self):
        adapter = HiristAdapter()
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.set_content(_hirist_6opt_html())
                fields = await adapter.extract_form_fields(page)
                self.assertEqual(len(fields), 1)
                q3 = fields[0]
                self.assertIn("notice period", q3["question_text"].lower())

                ok, reason = await adapter.select_radio_option(
                    page,
                    q3["question_id"],
                    "Immediate",
                    q3,
                )
                self.assertTrue(ok, reason)

                states = await page.evaluate(
                    """() => Array.from(document.querySelectorAll('input[type="radio"]')).map((el) => ({
                        id: el.id,
                        label: (document.querySelector(`label[for="${CSS.escape(el.id)}"]`)?.innerText || '').trim(),
                        checked: !!el.checked
                    }))"""
                )
                self.assertEqual(len(states), 6)
                checked_labels = [s["label"] for s in states if s["checked"]]
                unchecked_labels = [s["label"] for s in states if not s["checked"]]
                self.assertEqual(checked_labels, ["Immediate"])
                self.assertEqual(
                    unchecked_labels,
                    ["15 Days or less", "1 Months", "2 Months", "3 Months", "Serving Notice Period"],
                )
            finally:
                await browser.close()

    async def test_6_wrong_question_radio_group_never_modified(self):
        html = """<!DOCTYPE html><html><head><style>
        .radio-container-hirist input[type="radio"] { display: none; }
        </style></head><body>
        <div class="single-answer-question-container" id="q1_wrap">
          <div class="question-text"><div class="question-num">1. </div><div class="mandatory-question">What is your notice period?</div></div>
          <div class="answer-options">
            <div class="radio-container-hirist"><input type="radio" id="q1-op1" name="q1" value="0"><label for="q1-op1">Immediate</label></div>
            <div class="radio-container-hirist"><input type="radio" id="q1-op2" name="q1" value="1" checked><label for="q1-op2">15 Days or less</label></div>
          </div>
        </div>
        <div class="single-answer-question-container" id="q2_wrap">
          <div class="question-text"><div class="question-num">2. </div><div class="mandatory-question">Availability for Mumbai hybrid onboarding?</div></div>
          <div class="answer-options">
            <div class="radio-container-hirist"><input type="radio" id="q2-op1" name="q2" value="0"><label for="q2-op1">Immediate</label></div>
            <div class="radio-container-hirist"><input type="radio" id="q2-op2" name="q2" value="1"><label for="q2-op2">15 Days or less</label></div>
          </div>
        </div>
        </body></html>"""
        adapter = HiristAdapter()
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.set_content(html)
                fields = await adapter.extract_form_fields(page)
                self.assertEqual(len(fields), 2)
                q2 = next(f for f in fields if "Mumbai hybrid" in f["question_text"])

                ok, reason = await adapter.select_radio_option(
                    page,
                    q2["question_id"],
                    "Immediate",
                    q2,
                )
                self.assertTrue(ok, reason)
                # Q2 updated to Immediate
                self.assertTrue(await page.locator("#q2-op1").is_checked())
                self.assertFalse(await page.locator("#q2-op2").is_checked())
                # Q1 completely untouched: 15 Days or less stays checked, Immediate stays unchecked
                self.assertFalse(await page.locator("#q1-op1").is_checked())
                self.assertTrue(await page.locator("#q1-op2").is_checked())
            finally:
                await browser.close()

    async def test_7_and_8_fields_verified_increments_only_on_success_and_submit_cancel_untouched(self):
        async def _run_fixture(html_str: str):
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(headless=True)
                try:
                    context = await browser.new_context()
                    page = await context.new_page()
                    # Load on a real URL-like route so hirist.com hostname matches HiristAdapter
                    await page.route(
                        "https://www.hirist.com/job/1684762/screening*",
                        lambda route: route.fulfill(status=200, content_type="text/html", body=html_str),
                    )
                    await page.goto("https://www.hirist.com/job/1684762/screening", wait_until="domcontentloaded")
                    fake_browser = _FakeCDPBrowser(context)

                    class _FakePWManager:
                        async def __aenter__(self):
                            class _FakeChromium:
                                async def connect_over_cdp(self, url):
                                    return fake_browser
                            class _FakePW:
                                chromium = _FakeChromium()
                            return _FakePW()

                        async def __aexit__(self, exc_type, exc, tb):
                            return None

                    with patch("workday_portal.async_playwright", return_value=_FakePWManager()):
                        result = await workday_portal.run_portal_autofill(
                            target_url="https://www.hirist.com/job/1684762/screening",
                            auto_click_next=False,
                            use_chatgpt_fallback=False,
                            preferred_ai="chatgpt",
                        )
                    cancel_clicked = await page.evaluate("() => !!window.__cancelClicked")
                    submit_clicked = await page.evaluate("() => !!window.__submitClicked")
                    op1_checked = await page.locator(f"[id='{Q3_GID}-op-1']").is_checked()
                    return result, cancel_clicked, submit_clicked, op1_checked
                finally:
                    await browser.close()

        # Failure case: disabled radio prevents selection -> fields_verified MUST stay 0
        res_fail, cancel_f, submit_f, op1_f = await _run_fixture(_hirist_6opt_html(broken_immediate=True))
        st_fail = res_fail["state"]
        self.assertEqual(st_fail["fields_verified"], 0, res_fail)
        self.assertGreaterEqual(st_fail["fields_failed"], 1, res_fail)
        self.assertEqual(res_fail["filled_count"], 0, res_fail)
        self.assertFalse(op1_f)
        self.assertFalse(cancel_f)
        self.assertFalse(submit_f)

        # Success case: Hirist Immediate selects cleanly -> fields_verified increments to 1, buttons untouched
        res_ok, cancel_ok, submit_ok, op1_ok = await _run_fixture(_hirist_6opt_html(broken_immediate=False))
        st_ok = res_ok["state"]
        self.assertEqual(st_ok["fields_verified"], 1, res_ok)
        self.assertEqual(st_ok["fields_filled"], 1, res_ok)
        self.assertEqual(st_ok["fields_failed"], 0, res_ok)
        self.assertEqual(st_ok["step"], "COMPLETED", res_ok)
        self.assertEqual(res_ok["filled_count"], 1, res_ok)
        self.assertTrue(op1_ok)
        self.assertFalse(cancel_ok)
        self.assertFalse(submit_ok)


if __name__ == "__main__":
    unittest.main()
