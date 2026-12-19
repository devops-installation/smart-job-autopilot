from typing import Any, Dict, List
from adapters.base_adapter import BasePlatformAdapter
from engine.models import NormalizedQuestion


WORKDAY_STAGES = (
    "Autofill with Resume",
    "My Information",
    "My Experience",
    "Application Questions",
    "Voluntary Disclosures",
    "Review",
)


class WorkdayAdapter(BasePlatformAdapter):
    platform_name = "workday"

    @classmethod
    def detect_stage(cls, page_text: str = "", dom_html: str = "") -> str:
        blob = f"{page_text}\n{dom_html}".lower()
        if "autofill with resume" in blob or "upload a resume" in blob:
            return "Autofill with Resume"
        if "my information" in blob or "legalnamesection" in blob:
            return "My Information"
        if "my experience" in blob or "workexperience" in blob:
            return "My Experience"
        if "application questions" in blob or "questionnaire" in blob:
            return "Application Questions"
        if "voluntary disclosures" in blob or "self-identify" in blob:
            return "Voluntary Disclosures"
        if "review" in blob and ("submit" in blob or "summary" in blob):
            return "Review"
        return "Unknown"

    @classmethod
    def verify_stage_transition(
        cls,
        previous_stage: str,
        current_stage: str,
        page_errors: List[str] | None = None,
    ) -> Dict[str, Any]:
        errors = [e for e in (page_errors or []) if str(e).strip()]
        progressed = bool(current_stage and current_stage != "Unknown" and current_stage != previous_stage and not errors)
        return {
            "previous_stage": previous_stage,
            "current_stage": current_stage,
            "progressed": progressed,
            "blocked_by_errors": bool(errors),
            "errors": errors,
        }

    @classmethod
    def reconcile_parsed_resume_fields(
        cls,
        parsed_fields: Dict[str, str],
        verified_facts: Dict[str, str],
    ) -> Dict[str, Any]:
        """Never silently overwrite verified candidate facts with resume-parsed values."""
        final_values = dict(verified_facts)
        conflicts: List[Dict[str, str]] = []
        accepted_missing: List[str] = []
        for k, parsed_val in (parsed_fields or {}).items():
            pv = str(parsed_val or "").strip()
            if not pv:
                continue
            vv = str(verified_facts.get(k) or "").strip()
            if not vv:
                final_values[k] = pv
                accepted_missing.append(k)
            elif vv.lower() != pv.lower():
                conflicts.append({"field": k, "verified_value": vv, "resume_parsed_value": pv, "kept": "verified_value"})
        return {"final_values": final_values, "conflicts": conflicts, "accepted_missing": accepted_missing}

    @classmethod
    def validate_application_review(cls, review_data: Dict[str, Any]) -> Dict[str, Any]:
        """Pre-submit Workday Review validation. Never auto-submits."""
        blocking: List[str] = []
        warnings: List[str] = []

        personal = review_data.get("personal") or {}
        for req_k in ("first_name", "last_name", "email", "phone_number"):
            if not str(personal.get(req_k) or "").strip():
                blocking.append(f"Missing required personal field: {req_k}")
        if str(personal.get("phone_number") or "").startswith("+91") and str(personal.get("phone_country_code") or "").strip():
            warnings.append("Phone number includes country code even though separate country code selector is present.")

        employments = review_data.get("employment_records") or []
        if not employments:
            blocking.append("No employment history records present.")
        for emp in employments:
            if bool(emp.get("currently_working")) and str(emp.get("end_date") or "").strip():
                blocking.append(f"Employment {emp.get('employment_id', '')} has currently_working=True with non-empty end_date.")

        educations = review_data.get("education_records") or []
        if not educations:
            warnings.append("No education records attached.")
        for edu in educations:
            course = str(edu.get("course") or "").lower()
            if "aws certified" in course or "certification" in course:
                blocking.append(f"Certification leaked into education record {edu.get('education_id', '')}.")

        return {
            "ready_for_user_submit": len(blocking) == 0,
            "blocking_errors": blocking,
            "warnings": warnings,
            "auto_submit_allowed": False,
        }

    @classmethod
    def detect_platform(cls, url: str = "", title: str = "", dom_html: str = "") -> float:
        u = (url or "").lower()
        d = (dom_html or "").lower()
        if "myworkdayjobs.com" in u or "workday" in u:
            return 0.99
        if "data-automation-id=" in d and ("legalnamesection" in d or "bottom-navigation-next-button" in d):
            return 0.90
        return 0.0

    async def extract_job_details(self, page: Any) -> Dict[str, str]:
        title = await page.title()
        body = (await page.locator("body").inner_text())[:4500]
        return {"company": "Workday Employer", "job_title": title, "job_description": body}

    async def extract_form_fields(self, page: Any) -> List[Dict[str, Any]]:
        fields: List[Dict[str, Any]] = []
        inputs = page.locator("input[type='text']:visible, input[type='email']:visible, input[type='tel']:visible, input[type='number']:visible, textarea:visible")
        for i in range(await inputs.count()):
            el = inputs.nth(i)
            auto_id = (await el.get_attribute("data-automation-id")) or ""
            aria_lbl = (await el.get_attribute("aria-label")) or (await el.get_attribute("placeholder")) or ""
            el_id = (await el.get_attribute("id")) or ""
            lbl = aria_lbl
            if not lbl and el_id:
                loc = page.locator(f"label[for='{el_id}']").first
                if await loc.count() > 0:
                    lbl = (await loc.inner_text()).strip()
            fields.append({
                "question_id": auto_id or f"workday_input_{i}",
                "question_text": lbl or auto_id,
                "field_label": lbl or auto_id,
                "field_type": (await el.get_attribute("type")) or "textarea",
                "available_options": [],
                "required": (await el.get_attribute("aria-required")) == "true",
                "current_value": (await el.input_value()).strip(),
                "locator": el,
                "selector_metadata": {"data-automation-id": auto_id},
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
