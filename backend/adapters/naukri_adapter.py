from typing import Any, Dict, List
from adapters.base_adapter import BasePlatformAdapter
from engine.models import NormalizedQuestion


class NaukriAdapter(BasePlatformAdapter):
    platform_name = "naukri"

    @classmethod
    def detect_platform(cls, url: str = "", title: str = "", dom_html: str = "") -> float:
        u = (url or "").lower()
        d = (dom_html or "").lower()
        if "naukri.com" in u:
            return 0.99
        if "chatbot_drawer" in d or "srp-jobtuple-wrapper" in d:
            return 0.90
        return 0.0

    async def extract_job_details(self, page: Any) -> Dict[str, str]:
        return {"company": "Naukri Employer", "job_title": await page.title(), "job_description": (await page.locator("body").inner_text())[:4500]}

    async def extract_form_fields(self, page: Any) -> List[Dict[str, Any]]:
        fields: List[Dict[str, Any]] = []
        drawer = page.locator("div.chatbot_Drawer, div[class*='chatbot']").first
        if await drawer.count() == 0:
            return fields
        inputs = drawer.locator("input[type='text'], input[type='number'], textarea")
        for i in range(await inputs.count()):
            el = inputs.nth(i)
            lbl = (await el.get_attribute("placeholder")) or f"Question {i+1}"
            fields.append({
                "question_id": f"naukri_q_{i}",
                "question_text": lbl,
                "field_label": lbl,
                "field_type": (await el.get_attribute("type")) or "text",
                "available_options": [],
                "required": True,
                "current_value": (await el.input_value()).strip(),
                "locator": el,
                "selector_metadata": {"index": i},
            })
        return fields

    def normalize_questions(self, raw_fields: List[Dict[str, Any]], job_details: Dict[str, str]) -> List[NormalizedQuestion]:
        return [
            NormalizedQuestion(
                platform=self.platform_name,
                company=job_details.get("company", ""),
                job_title=job_details.get("job_title", ""),
                job_description=job_details.get("job_description", ""),
                question_id=f["question_id"],
                question_text=f["question_text"],
                field_label=f["field_label"],
                field_type=f["field_type"],
                available_options=f.get("available_options", []),
                required=f.get("required", False),
                current_value=f.get("current_value", ""),
                selector_metadata=f.get("selector_metadata", {}),
            )
            for f in raw_fields
        ]

    async def apply_and_run_chat_turns(
        self,
        context: Any,
        job_page: Any,
        before_pages: list,
        apply_locator: Any = None,
        *,
        job_title: str = "",
        company: str = "",
        location: str = "",
        preferred_ai: str = "chatgpt",
        on_state: Any = None,
        stop_check: Any = None,
        cfg_overrides: dict | None = None,
    ) -> dict:
        """Click-outcome watcher + shared Chat Turn Engine runner for Naukri drawers."""
        from chat_turn_engine import run_chat_turn_loop, watch_apply_outcome

        outcome = await watch_apply_outcome(
            context=context,
            job_page=job_page,
            before_pages=before_pages,
            apply_locator=apply_locator,
            portal_name=self.platform_name,
            cfg_overrides=cfg_overrides,
        )
        kind = outcome.get("outcome")
        if kind != "overlay":
            return {
                "status": kind.upper() if kind else "FAILED",
                "qa_pairs": [],
                "reason": outcome.get("reason", ""),
                "debug": outcome.get("debug"),
            }
        return await run_chat_turn_loop(
            context=context,
            job_page=job_page,
            initial_target=outcome.get("target"),
            initial_turn=outcome.get("turn"),
            portal_name=self.platform_name,
            job_title=job_title,
            company=company,
            location=location,
            preferred_ai=preferred_ai,
            on_state=on_state,
            stop_check=stop_check,
            cfg_overrides=cfg_overrides,
        )
