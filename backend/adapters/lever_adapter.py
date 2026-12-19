from typing import Any, Dict, List
from adapters.base_adapter import BasePlatformAdapter
from engine.models import NormalizedQuestion


class LeverAdapter(BasePlatformAdapter):
    platform_name = "lever"

    @classmethod
    def detect_platform(cls, url: str = "", title: str = "", dom_html: str = "") -> float:
        u = (url or "").lower()
        d = (dom_html or "").lower()
        if "jobs.lever.co" in u or "lever.co" in u:
            return 0.99
        if "lever-application" in d or "application-question" in d:
            return 0.86
        return 0.0

    async def extract_job_details(self, page: Any) -> Dict[str, str]:
        return {"company": "Lever Employer", "job_title": await page.title(), "job_description": (await page.locator("body").inner_text())[:4500]}

    async def extract_form_fields(self, page: Any) -> List[Dict[str, Any]]:
        fields: List[Dict[str, Any]] = []
        inputs = page.locator("input[type='text']:visible, input[type='email']:visible, textarea:visible")
        for i in range(await inputs.count()):
            el = inputs.nth(i)
            lbl = (await el.get_attribute("aria-label")) or (await el.get_attribute("placeholder")) or (await el.get_attribute("name")) or f"lever_q_{i}"
            fields.append({
                "question_id": f"lever_q_{i}",
                "question_text": lbl,
                "field_label": lbl,
                "field_type": (await el.get_attribute("type")) or "text",
                "available_options": [],
                "required": False,
                "current_value": "",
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
