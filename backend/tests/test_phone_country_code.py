import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from playwright.async_api import async_playwright

import db
from adapters.greenhouse_adapter import GreenhouseAdapter
from engine.answer_engine import SharedAnswerEngine
from engine.models import AnswerDecision


class TestPhoneCountryCodeSelection(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db = db.DB_PATH
        db.DB_PATH = Path(self.tmpdir.name) / "phone_cc_test.db"
        db.init_db()
        self.profile = {
            "personal": {
                "first_name": "Shubham",
                "last_name": "Phanse",
                "email": "shubham.phanse.engineer@gmail.com",
                "country": "India",
                "phone_country_code": "+91",
                "phone": "8087577789",
                "phone_with_code": "+91 8087577789",
                "city": "Thane",
            }
        }
        self.prof_path = Path(self.tmpdir.name) / "profile.json"
        self.prof_path.write_text(json.dumps(self.profile), encoding="utf-8")

    def tearDown(self):
        db.DB_PATH = self.orig_db
        self.tmpdir.cleanup()

    def test_01_native_select_iceland_default_switched_to_india_and_phone_filled(self):
        html = """<!doctype html><html><head><title>Momentum Financial Services Group - Greenhouse</title></head><body>
        <form>
          <div><label for="first_name">First Name</label><input id="first_name" type="text" autocomplete="given-name" /></div>
          <div class="phone-row">
            <div class="phone-row__prefix">
              <label for="country-codes">Country</label>
              <select id="country-codes" autocomplete="tel-country-code">
                <option value="IS" selected>Iceland (+354)</option>
                <option value="GB">United Kingdom (+44)</option>
                <option value="IN">India (+91)</option>
                <option value="US">United States (+1)</option>
              </select>
            </div>
            <div><label for="phone">Phone</label><input id="phone" type="tel" autocomplete="tel-national" /></div>
          </div>
          <div><label for="city">City</label><input id="city" type="text" /></div>
        </form></body></html>"""

        async def _run():
            adapter = GreenhouseAdapter()
            engine = SharedAnswerEngine(profile_path=self.prof_path)
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(headless=True)
                page = await browser.new_page()
                await page.set_content(html)

                raw = await adapter.extract_form_fields(page)
                norms = adapter.normalize_questions(raw, {"company": "Momentum", "job_title": "Cloud"})
                by_id = {n.question_id: (n, r) for n, r in zip(norms, raw)}

                cc_q, cc_r = by_id["country-codes"]
                ph_q, ph_r = by_id["phone"]
                ct_q, ct_r = by_id["city"]

                cc_dec = await engine.decide(cc_q, use_ai=False)
                self.assertNotEqual(cc_dec.source, "prefilled")
                ok_cc, err_cc = await adapter.fill_single_field(page, cc_dec, cc_r)
                self.assertTrue(ok_cc, err_cc)
                ver_cc_ok, ver_cc_val = await adapter.verify_single_field(page, cc_dec, cc_r)
                self.assertTrue(ver_cc_ok, ver_cc_val)
                self.assertIn("India", ver_cc_val)
                self.assertIn("+91", ver_cc_val)

                ph_dec = await engine.decide(ph_q, use_ai=False)
                ok_ph, err_ph = await adapter.fill_single_field(page, ph_dec, ph_r)
                self.assertTrue(ok_ph, err_ph)
                ver_ph_ok, ver_ph_val = await adapter.verify_single_field(page, ph_dec, ph_r)
                self.assertTrue(ver_ph_ok, ver_ph_val)
                self.assertEqual(ver_ph_val, "8087577789")

                # City remains untouched by phone/country
                self.assertEqual(await page.locator("#city").input_value(), "")
                ct_dec = await engine.decide(ct_q, use_ai=False)
                await adapter.fill_single_field(page, ct_dec, ct_r)
                self.assertEqual(await page.locator("#city").input_value(), "Thane")
                # Country still India (+91) after filling phone and city
                self.assertEqual(await page.locator("#country-codes").input_value(), "IN")
                await browser.close()

        asyncio.run(_run())

    def test_02_custom_searchable_dropdown_with_many_countries_over_40(self):
        filler_opts = "".join(
            f'<div role="option" class="cc-opt" data-val="C{i}">Country{i} (+{100+i})</div>'
            for i in range(60)
        )
        html = f"""<!doctype html><html><body>
        <div class="select__control">
          <button id="country-codes" type="button" aria-haspopup="listbox" aria-label="Country code">Iceland +354</button>
          <div id="cc-menu" role="listbox" style="display:none;">
            <input type="search" id="cc-search" placeholder="Search country..." />
            <div id="cc-list">
              <div role="option" class="cc-opt" data-val="IS">Iceland +354</div>
              {filler_opts}
              <div role="option" class="cc-opt" data-val="IN">India +91</div>
            </div>
          </div>
        </div>
        <input id="phone" type="tel" autocomplete="tel-national" />
        <script>
          const btn = document.getElementById('country-codes');
          const menu = document.getElementById('cc-menu');
          const search = document.getElementById('cc-search');
          btn.addEventListener('click', () => {{ menu.style.display = 'block'; }});
          search.addEventListener('input', () => {{
            const q = search.value.toLowerCase();
            document.querySelectorAll('.cc-opt').forEach(o => {{
              o.style.display = o.innerText.toLowerCase().includes(q) ? 'block' : 'none';
            }});
          }});
          document.querySelectorAll('.cc-opt').forEach(o => {{
            o.addEventListener('click', () => {{
              btn.innerText = o.innerText;
              menu.style.display = 'none';
            }});
          }});
        </script></body></html>"""

        async def _run():
            adapter = GreenhouseAdapter()
            engine = SharedAnswerEngine(profile_path=self.prof_path)
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(headless=True)
                page = await browser.new_page()
                await page.set_content(html)

                raw = await adapter.extract_form_fields(page)
                norms = adapter.normalize_questions(raw, {"company": "Momentum", "job_title": "Cloud"})
                by_id = {n.question_id: (n, r) for n, r in zip(norms, raw)}
                cc_q, cc_r = by_id["country-codes"]
                cc_dec = await engine.decide(cc_q, use_ai=False)
                ok_cc, err_cc = await adapter.fill_single_field(page, cc_dec, cc_r)
                self.assertTrue(ok_cc, err_cc)
                ver_ok, ver_val = await adapter.verify_single_field(page, cc_dec, cc_r)
                self.assertTrue(ver_ok, ver_val)
                self.assertEqual(ver_val, "India +91")
                await browser.close()

        asyncio.run(_run())

    def test_03_verification_fails_on_wrong_country_or_empty_phone_and_unavailable_india_reviews(self):
        html = """<!doctype html><html><body>
        <select id="country-codes" autocomplete="tel-country-code">
          <option value="IS" selected>Iceland (+354)</option>
          <option value="GB">United Kingdom (+44)</option>
        </select>
        <input id="phone" type="tel" autocomplete="tel-national" value="" />
        </body></html>"""

        async def _run():
            adapter = GreenhouseAdapter()
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(headless=True)
                page = await browser.new_page()
                await page.set_content(html)

                raw = await adapter.extract_form_fields(page)
                cc_r = next(f for f in raw if f.get("question_id") == "country-codes")
                ph_r = next(f for f in raw if f.get("question_id") == "phone")

                cc_dec = AnswerDecision(question_id="country-codes", question_text="Country code", answer="+91")
                ph_dec = AnswerDecision(question_id="phone", question_text="Phone", answer="8087577789")

                # Fill phone only, leave country as Iceland (+354) -> country verification MUST fail
                await adapter.fill_single_field(page, ph_dec, ph_r)
                ver_ph_ok, _ = await adapter.verify_single_field(page, ph_dec, ph_r)
                self.assertTrue(ver_ph_ok)
                ver_cc_ok, ver_cc_msg = await adapter.verify_single_field(page, cc_dec, cc_r)
                self.assertFalse(ver_cc_ok)
                self.assertIn("Iceland", ver_cc_msg)

                # India unavailable -> REVIEW, never select UK (+44)
                ok_fill, err_fill = await adapter.fill_single_field(page, cc_dec, cc_r)
                self.assertFalse(ok_fill)
                self.assertIn("REVIEW", err_fill)
                self.assertEqual(await page.locator("#country-codes").input_value(), "IS")

                # Empty phone verification fails even if country were India
                await page.locator("#phone").fill("")
                ver_empty_ok, _ = await adapter.verify_single_field(page, ph_dec, ph_r)
                self.assertFalse(ver_empty_ok)
                await browser.close()

        asyncio.run(_run())

    def test_04_stale_dropdown_refreshes_and_retries_once(self):
        html = """<!doctype html><html><body>
        <div id="wrap">
          <button id="country-codes" type="button" aria-haspopup="listbox">Iceland +354</button>
          <div id="cc-menu" role="listbox" style="display:none;">
            <div role="option" class="cc-opt">Iceland +354</div>
            <div role="option" class="cc-opt">India +91</div>
          </div>
        </div>
        <script>
          let clicks = 0;
          function bind() {
            const btn = document.getElementById('country-codes');
            const menu = document.getElementById('cc-menu');
            btn.addEventListener('click', () => {
              clicks++;
              if (clicks === 1) {
                // Simulate React re-render replacing the trigger button on first click!
                const nb = btn.cloneNode(true);
                btn.parentNode.replaceChild(nb, btn);
                bind();
                return;
              }
              menu.style.display = 'block';
            });
            document.querySelectorAll('.cc-opt').forEach(o => {
              o.addEventListener('click', () => {
                document.getElementById('country-codes').innerText = o.innerText;
                menu.style.display = 'none';
              });
            });
          }
          bind();
        </script></body></html>"""

        async def _run():
            adapter = GreenhouseAdapter()
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(headless=True)
                page = await browser.new_page()
                await page.set_content(html)

                raw = await adapter.extract_form_fields(page)
                cc_r = next(f for f in raw if f.get("question_id") == "country-codes")
                cc_dec = AnswerDecision(question_id="country-codes", question_text="Country code", answer="+91")
                ok_cc, err_cc = await adapter.fill_single_field(page, cc_dec, cc_r)
                self.assertTrue(ok_cc, err_cc)
                ver_ok, ver_val = await adapter.verify_single_field(page, cc_dec, cc_r)
                self.assertTrue(ver_ok, ver_val)
                self.assertEqual(ver_val, "India +91")
                await browser.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
