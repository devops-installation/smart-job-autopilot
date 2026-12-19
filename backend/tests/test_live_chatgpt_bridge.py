import asyncio
import os
import sys
import unittest
from pathlib import Path

from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ai_chat_bridge import chatgpt_bridge


@unittest.skipUnless(
    os.environ.get("RUN_LIVE_CHATGPT_TEST") == "1",
    "Set RUN_LIVE_CHATGPT_TEST=1 with Chrome --remote-debugging-port=9222 and chatgpt.com open to run live bridge test.",
)
class TestLiveChatGPTBridge(unittest.TestCase):
    def test_live_chatgpt_sequential_requests_do_not_repeat(self):
        async def _run():
            async with async_playwright() as p:
                browser = await p.chromium.connect_over_cdp("http://localhost:9222")
                context = browser.contexts[0]
                r1 = await chatgpt_bridge.generate(
                    context,
                    "[Request ID: REQ-007] Reply with ONLY: Mumbai, Navi Mumbai, Thane and Pune",
                    request_id="REQ-007",
                    single_line=True,
                )
                self.assertTrue(r1.ok, r1.error)
                self.assertIn("Mumbai", r1.text)

                r2 = await chatgpt_bridge.generate(
                    context,
                    "[Request ID: REQ-010] Reply with ONLY: I have 5 years of Cloud & DevOps experience.",
                    request_id="REQ-010",
                    single_line=True,
                )
                self.assertTrue(r2.ok, r2.error)
                self.assertIn("5 years", r2.text)
                self.assertNotEqual(r1.text, r2.text)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
