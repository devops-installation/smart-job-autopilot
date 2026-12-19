from typing import Any, Dict, List
from adapters.generic_adapter import GenericAdapter
from engine.models import NormalizedQuestion


class GreenhouseAdapter(GenericAdapter):
    platform_name = "greenhouse"

    @classmethod
    def detect_platform(cls, url: str = "", title: str = "", dom_html: str = "") -> float:
        u = (url or "").lower()
        d = (dom_html or "").lower()
        if "greenhouse.io" in u:
            return 0.99
        if "grnhse_app" in d or "application_form" in d:
            return 0.88
        return 0.0

    async def extract_job_details(self, page: Any) -> Dict[str, str]:
        return {"company": "Greenhouse Employer", "job_title": await page.title(), "job_description": (await page.locator("body").inner_text())[:4500]}

    async def extract_form_fields(self, page: Any) -> List[Dict[str, Any]]:
        return await super().extract_form_fields(page)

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
