import json
from pathlib import Path
from workday_portal import run_portal_autofill

PROFILE_PATH = Path(__file__).parent / "profile_data.json"


def load_profile() -> dict:
    return json.loads(PROFILE_PATH.read_text(encoding="utf-8"))


def match_profile_field(label: str, p: dict) -> str | None:
    """Backward-compatible helper for naukri_worker and direct profile lookups."""
    lbl = (label or "").lower().strip()
    if not lbl:
        return None
    if "last working day" in lbl or "lwd" in lbl or "relieving date" in lbl:
        return p.get("last_working_day")
    if "preferred location" in lbl or "location preference" in lbl:
        locs = [str(x).strip() for x in p.get("preferred_locations", []) if str(x).strip()]
        return ", ".join(locs) if locs else None
    if "notice period" in lbl or "joining availability" in lbl or "earliest joining" in lbl:
        return "Immediate"
    if "current ctc" in lbl or "last drawn ctc" in lbl:
        return p.get("last_drawn_ctc") or p.get("current_ctc")
    if "expected ctc" in lbl:
        return p.get("expected_ctc")
    if "how many year" in lbl or "years of" in lbl:
        return p.get("total_experience_years")

    mapping = [
        (["first name", "given name"], p.get("first_name")),
        (["middle name"], p.get("middle_name")),
        (["last name", "family name", "surname"], p.get("last_name")),
        (["full name", "your name", "candidate name"], p.get("full_name")),
        (["email", "e-mail"], p.get("email")),
        (["phone", "mobile", "contact number", "whatsapp"], p.get("phone")),
        (["linkedin"], p.get("linkedin")),
        (["github"], p.get("github")),
        (["portfolio", "website", "personal site"], p.get("portfolio")),
        (["address", "street"], p.get("address")),
        (["city", "current location"], p.get("city")),
        (["state", "province"], p.get("state")),
        (["country"], p.get("country")),
        (["postal", "zip", "pin code", "pincode"], p.get("postal_code")),
        (["current company", "recent employer", "organization"], p.get("current_company")),
        (["current title", "current role", "designation"], p.get("current_title")),
        (["total experience", "years of experience", "overall experience"], p.get("total_experience_years")),
        (["degree", "qualification", "education"], p.get("highest_degree")),
        (["university", "college", "institute"], p.get("university")),
        (["graduation", "passing year"], p.get("graduation_year")),
        (["gpa", "cgpa", "percentage"], p.get("gpa")),
        (["sponsorship", "visa"], p.get("require_sponsorship")),
        (["relocate", "relocation"], p.get("willing_to_relocate")),
        (["authorized", "legally"], p.get("work_authorization")),
    ]
    for keywords, value in mapping:
        if any(k in lbl for k in keywords):
            return value
    return None


async def process_portal_form(payload: dict) -> dict:
    """
    Routes /fill-portal through the unified, verified Playwright CDP pipeline
    so Portal Co-Pilot and Workday/Portal share exact DOM ordering, unique request IDs,
    real field verification, and accurate completion counters.
    """
    result = await run_portal_autofill(
        target_url=payload.get("url", ""),
        auto_click_next=False,
        use_chatgpt_fallback=True,
        preferred_ai=payload.get("ai_provider", "chatgpt"),
        extension_fields=payload.get("fields", []),
    )
    return {
        **result,
        "resume": {"filename": result.get("resume_selected", "Shubham_Phanse_DevOps_Resume.pdf")},
        "upload": {"uploaded": result.get("resume_uploaded", False)},
        "uploaded_resume": result.get("resume_uploaded", False),
        "resolved_fields": [],
    }
