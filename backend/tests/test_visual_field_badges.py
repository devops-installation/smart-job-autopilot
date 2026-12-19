import asyncio
import unittest
from pathlib import Path


CONTENT_JS_PATH = Path(__file__).resolve().parents[2] / "chrome-extension" / "content.js"


class TestVisualFieldBadges(unittest.TestCase):
    def test_shadow_dom_badges_controls_constraints_and_dynamic_mutations(self):
        content_js = CONTENT_JS_PATH.read_text(encoding="utf-8")
        out_png = Path(r"C:\Users\opcode\.gemini\antigravity\brain\026276b2-9b2f-421f-b82b-91593b13af1f\visual_field_badges.png")

        html = """
        <!doctype html>
        <html>
        <body style="font-family: sans-serif; padding: 36px; max-width: 640px;">
          <h2>Indeed Application (Controlled Test)</h2>
          <form id="indeed-form">
            <div style="margin-bottom: 28px;">
              <label for="aws_exp">How many years of AWS experience do you have? *</label><br/>
              <input id="aws_exp" type="text" required minlength="0" maxlength="99" style="width:100%; padding:6px;"/>
            </div>
            <div style="margin-bottom: 28px;">
              <fieldset role="radiogroup">
                <legend>Are you authorized to work in India? *</legend>
                <label><input type="radio" name="work_auth" value="Yes" /> Yes</label>
                <label><input type="radio" name="work_auth" value="No" /> No</label>
              </fieldset>
            </div>
            <div style="margin-bottom: 28px;">
              <label for="notice_sel">Notice period *</label><br/>
              <select id="notice_sel" required style="width:100%; padding:6px;">
                <option value="">Select</option>
                <option value="imm">Immediate</option>
                <option value="15d">15 days</option>
                <option value="30d">30 days</option>
              </select>
            </div>
            <div style="margin-bottom: 28px;">
              <label for="summary_txt">Describe your cloud projects</label><br/>
              <textarea id="summary_txt" maxlength="500" rows="3" style="width:100%;"></textarea>
            </div>
            <div id="dynamic-slot"></div>
          </form>
        </body>
        </html>
        """

        async def _run():
            from playwright.async_api import async_playwright

            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                page = await browser.new_page(viewport={"width": 760, "height": 760})
                await page.set_content(html)
                await page.add_script_tag(content=content_js)

                count1 = await page.evaluate("window.__AUTOPILOT_CONTENT__.renderFieldBadges()")
                self.assertEqual(count1, 4)

                badges1 = await page.evaluate("""() => {
                    const host = document.getElementById('sja-badge-overlay-host');
                    return Array.from(host.shadowRoot.querySelectorAll('.sja-badge')).map(b => b.textContent);
                }""")
                self.assertTrue(any("SA · Text · Required · min 0 · max 99 · Empty" in b for b in badges1), badges1)
                self.assertTrue(any("SA · Choose one: Yes / No · Required · Pending" in b for b in badges1), badges1)
                self.assertTrue(any("SA · Dropdown · 3 options · Required · Empty" in b for b in badges1), badges1)
                self.assertTrue(any("SA · Long text · Optional · max 500 · Empty" in b for b in badges1), badges1)

                # Simulate dynamic conditional field added via React/AJAX + status update to Verified
                await page.evaluate("""() => {
                    const slot = document.getElementById('dynamic-slot');
                    slot.innerHTML = '<div style="margin-bottom:28px;"><label for="yrs_num">Total Years *</label><br/><input id="yrs_num" type="number" required value="5.5"/></div>';
                    window.__AUTOPILOT_CONTENT__.sjaFieldStatusMap.set('yrs_num', 'VERIFIED');
                }""")
                await asyncio.sleep(0.7)

                badges2 = await page.evaluate("""() => {
                    const host = document.getElementById('sja-badge-overlay-host');
                    return Array.from(host.shadowRoot.querySelectorAll('.sja-badge')).map(b => ({text: b.textContent, cls: b.className}));
                }""")
                # No duplicate badges: 4 original + 1 dynamic = 5
                self.assertEqual(len(badges2), 5, badges2)
                self.assertTrue(any("SA · Number · Required · Verified ✓" in b["text"] and "st-verified" in b["cls"] for b in badges2), badges2)

                await page.screenshot(path=str(out_png), full_page=True)
                await browser.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
