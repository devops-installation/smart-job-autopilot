import re
from engine.models import NormalizedQuestion


def extract_skill_from_question(question_text: str) -> str:
    m = re.search(
        r"(?:experience|exp)\s+(?:do you (?:currently )?have\s+)?(?:in|with|using)\s+([a-z0-9\+\#\.\-\/\s]{2,40}?)(?:\s*\(|\?|$)",
        (question_text or "").lower(),
    )
    if m:
        return m.group(1).strip()
    m2 = re.search(
        r"years of\s+([a-z0-9\+\#\.\-\/\s]{2,40}?)\s+experience",
        (question_text or "").lower(),
    )
    if m2:
        return m2.group(1).strip()
    m3 = re.search(
        r"\bhave\s+you\s+(?:used|worked\s+with|managed|deployed)\s+([a-z0-9\+\#\.\-\/\s]{2,35}?)(?:\s+in\s+(?:a\s+)?(?:production|lab|dev|staging|test)|\s*\(|\?|$)",
        (question_text or "").lower(),
    )
    if m3:
        return m3.group(1).strip()
    m4 = re.search(
        r"\b(?:do you know|familiar with|proficient in|worked on)\s+([a-z0-9\+\#\.\-\/\s]{2,35}?)(?:\s*\(|\?|$)",
        (question_text or "").lower(),
    )
    if m4:
        return m4.group(1).strip()
    m5 = re.search(
        r"\b(?:describe|explain|elaborate on|tell us about)\s+(?:your\s+)?([a-z0-9\+\#\.\-\/\s]{2,35}?)\s+experience\b",
        (question_text or "").lower(),
    )
    if m5:
        return m5.group(1).strip()
    return ""


def is_location_choice_question(question_text: str) -> bool:
    txt = (question_text or "").lower()
    return any(
        k in txt
        for k in [
            "city",
            "location",
            "relocat",
            "residing",
            "reside",
            "based in",
            "currently in",
            "willing to work in",
        ]
    )


def match_preferred_location_option(
    options: list[dict | str],
    preferred_locations: list[str],
) -> dict | None:
    """
    Loose boundary match of choice options against preferred_locations in strict preference order.
    Example: 'Pune, Maharashtra' matches preferred 'Pune'.
    """
    if not options or not preferred_locations:
        return None
    normalized_opts = []
    for idx, opt in enumerate(options):
        if isinstance(opt, dict):
            txt = (opt.get("text") or opt.get("label") or "").strip()
            oid = opt.get("id") or opt.get("option_id") or f"o{idx + 1}"
        else:
            txt = str(opt).strip()
            oid = f"o{idx + 1}"
        if txt:
            normalized_opts.append({"id": oid, "text": txt, "low": txt.lower()})

    for pref in preferred_locations:
        p_low = str(pref or "").strip().lower()
        if not p_low:
            continue
        pat = re.compile(rf"(?<![a-z0-9]){re.escape(p_low)}(?![a-z0-9])", re.I)
        for o in normalized_opts:
            if o["low"] == p_low or pat.search(o["low"]):
                return {"id": o["id"], "text": o["text"], "matched_preference": pref}
    return None


def _clean_label_for_intent(raw: str) -> str:
    txt = re.sub(r"\*+", " ", raw or "")
    txt = re.sub(r"\b(is required|required|optional)\b", " ", txt, flags=re.I)
    return re.sub(r"\s+", " ", txt).strip().lower()


def analyze_question(q: NormalizedQuestion) -> str:
    """
    Platform-independent question intent classifier.
    Contains zero DOM selectors. Matches strictly by cleaned label + autocomplete before loose context.
    """
    meta = q.selector_metadata or {}
    ac = str(meta.get("autocomplete") or "").strip().lower()
    if ac in ("given-name", "additional-name", "family-name", "email", "tel-country-code", "tel", "tel-national", "postal-code"):
        return "personal_profile"

    label_clean = _clean_label_for_intent(q.field_label or q.question_text)
    if re.search(r"\b(last name|family name|surname|first name|given name|middle name|full name)\b", label_clean):
        return "personal_profile"
    if re.search(r"\b(country code|phone prefix|dial code)\b", label_clean):
        return "personal_profile"
    if label_clean in ("title", "salutation", "prefix", "honorific"):
        return "personal_profile"

    text = f"{_clean_label_for_intent(q.question_text)} {label_clean} {q.nearby_context}".lower().strip()
    opts_lower = [o.strip().lower() for o in q.available_options]

    if "date of birth" in text or re.search(r"\b(?:dob|birth\s*date|when\s+were\s+you\s+born|how\s+old\s+are\s+you|your\s+age)\b", text) or label_clean in ("month", "day", "year"):
        if any(k in text for k in ("last working day", "lwd", "relieving")):
            return "last_working_day"
        if "graduation" in text or "passing" in text:
            return "personal_profile"
        return "date_of_birth"

    # Check LWD before notice_period because LWD prompts often mention 'if serving notice period'
    if "last working day" in text or "last working date" in text or "relieving date" in text or re.search(r"\blwd\b", text) or re.search(r"\bwhen\s+did\s+you\s+leave\b", text):
        return "last_working_day"
    if "employment status" in text or re.search(r"\b(?:are\s+you\s+(?:currently|presently)\s*(?:employed|working)|current\s+work\s+status)\b", text):
        return "employment_status"
    if any(k in text for k in ("current ctc", "last drawn ctc", "last ctc", "previous ctc", "present ctc", "current salary", "last drawn salary", "current compensation")) or (
        any(w in text for w in ("current", "last drawn", "present")) and any(w in text for w in ("salary", "ctc", "compensation"))
    ):
        return "ctc_current"
    if any(k in text for k in ("expected ctc", "desired ctc", "target ctc", "expected salary", "desired salary", "expected compensation", "salary expectations", "expected annual compensation")) or (
        any(w in text for w in ("expected", "desired", "expectations", "expecting")) and any(w in text for w in ("salary", "ctc", "compensation"))
    ):
        return "ctc_expected"
    if any(k in text for k in ("virtual interview", "interview availability", "available for an interview", "available for a virtual interview", "evening hours")):
        return "interview_availability"
    if any(k in text for k in ("background verification", "background check", "bgv")):
        return "background_verification_consent"
    if any(k in text for k in ("data processing", "privacy policy", "consent to process", "terms and conditions", "gdpr")):
        return "data_processing_consent"
    if "preferred location" in text or "location preference" in text or "preferred work location" in text:
        return "preferred_locations"
    if "notice period" in text or "notice availability" in text or ("notice" in text and ("availab" in text or "joining" in text)) or "joining availability" in text or "earliest joining" in text or "how soon" in text:
        return "notice_period"

    if "overall experience" in text or "summary of experience" in text:
        if q.field_type == "number":
            return "experience_years"
        return "overall_experience"

    if "how many year" in text or "years of" in text or "total experience" in text or "total work experience" in text or "total professional experience" in text or "it experience" in text or "years experience" in text:
        if q.field_type in ("checkbox", "radio") and "yes" in opts_lower and "no" in opts_lower:
            return "boolean_yes_no"
        if any(k in text for k in ("total experience", "years of total", "overall experience", "total work experience", "total professional experience", "it experience", "professional experience", "work experience")):
            return "experience_years"
        sk = extract_skill_from_question(text)
        if sk and sk.lower() not in {"total", "overall", "work", "relevant", "professional", "industry", "it"}:
            return "skill_experience"
        return "experience_years"

    if any(k in text for k in ["message to the hiring", "cover letter", "why do you want", "interest working", "summary", "pitch"]):
        return "hiring_pitch"
    if "yes" in opts_lower and "no" in opts_lower:
        return "boolean_yes_no"
    if any(k in text for k in ["first name", "last name", "full name", "email", "phone", "mobile", "contact number", "city", "address", "postal", "zip", "linkedin", "github", "portfolio", "university", "institution", "degree", "major", "gpa"]):
        return "personal_profile"
    return "custom_screening"


SEMANTIC_CATEGORY_MAP: dict[str, str] = {
    "personal_profile": "personal_information",
    "ctc_current": "current_salary",
    "ctc_expected": "expected_salary",
    "notice_period": "notice_period",
    "employment_status": "employment_status",
    "experience_years": "total_professional_experience",
    "overall_experience": "total_professional_experience",
    "skill_experience": "technology_specific_experience",
    "preferred_locations": "relocation",
    "interview_availability": "interview_availability",
    "background_verification_consent": "background_verification_consent",
    "data_processing_consent": "data_processing_consent",
    "hiring_pitch": "hiring_pitch",
    "custom_screening": "custom_screening",
}


def classify_semantic_intent(q: NormalizedQuestion) -> str:
    """Stage A: Platform-independent semantic intent classification."""
    text = f"{_clean_label_for_intent(q.question_text)} {_clean_label_for_intent(q.field_label)} {q.nearby_context}".lower()
    if any(k in text for k in ("phone", "mobile", "contact number", "email", "e-mail", "linkedin", "github", "portfolio")):
        return "contact_information"
    if any(k in text for k in ("address", "street", "city", "state", "country", "postal", "zip", "pin code")):
        return "address"
    if any(k in text for k in ("authorized to work", "work authorization", "visa", "sponsorship", "legally permitted")):
        return "work_authorization"
    if any(k in text for k in ("relocate", "relocation")):
        return "relocation"
    cat = analyze_question(q)
    if cat == "experience_years" or cat == "overall_experience":
        return "total_professional_experience"
    sk = extract_skill_from_question(text)
    if sk and sk.lower() not in {"total", "overall", "work", "relevant", "professional", "industry", "it", "production", "lab", "theoretical"}:
        if "production" in text:
            return "production_experience"
        if "lab" in text or "home lab" in text or "homelab" in text:
            return "lab_experience"
        return "technology_specific_experience"
    return SEMANTIC_CATEGORY_MAP.get(cat, "custom_question")


def classify_question_structured(q: NormalizedQuestion) -> dict:
    """Deterministic Stage A classification returning category, technology, and certainty."""
    text = f"{_clean_label_for_intent(q.question_text)} {_clean_label_for_intent(q.field_label)} {q.nearby_context}".lower()
    cat = classify_semantic_intent(q)
    sk = extract_skill_from_question(text)
    if sk.lower() in {"total", "overall", "work", "relevant", "professional", "industry", "it", "production", "lab", "theoretical"}:
        sk = ""
    is_uncertain = cat in ("custom_question", "custom_screening")
    return {
        "semantic_category": cat,
        "technology": sk,
        "confidence": 0.4 if is_uncertain else 0.92,
        "is_uncertain": is_uncertain,
    }


def classify_v2_analysis(
    q: NormalizedQuestion,
    *,
    fact_key: str = "",
    legacy_category: str = "",
    expected_answer_type: str = "",
) -> dict:
    """Separate semantic intent, subject, answer_type, and browser control_type (v2)."""
    text = f"{_clean_label_for_intent(q.question_text)} {_clean_label_for_intent(q.field_label)} {q.nearby_context}".lower()
    fk = (fact_key or "").lower()
    ft = (q.field_type or "text").lower()
    opts = q.available_options or []

    # Control type
    ctrl_map = {
        "text": "TEXT", "short_text": "TEXT", "url": "TEXT",
        "number": "NUMBER", "email": "EMAIL", "tel": "TEXT",
        "date": "DATE", "textarea": "TEXTAREA", "long_text": "TEXTAREA", "contenteditable": "TEXTAREA",
        "radio": "RADIO", "radio_group": "RADIO",
        "checkbox": "CHECKBOX", "checkbox_group": "CHECKBOX", "consent": "CHECKBOX",
        "select": "SELECT", "custom_dropdown": "CUSTOM_DROPDOWN",
        "combobox": "AUTOCOMPLETE", "multi_choice": "MULTI_SELECT",
        "file": "FILE_UPLOAD",
    }
    control_type = ctrl_map.get(ft, "UNKNOWN")

    # Intent + Subject
    intent = "OTHER"
    subject = "general"
    sk = extract_skill_from_question(text)
    if sk.lower() in {"total", "overall", "work", "relevant", "professional", "industry", "it", "production", "lab", "theoretical"}:
        sk = ""

    if fk == "gender" or "gender" in text:
        intent, subject = "GENDER", "identity"
    elif fk == "date_of_birth" or any(k in text for k in ("date of birth", "dob", "birth date")):
        intent, subject = "DATE_OF_BIRTH", "identity"
    elif fk == "age" or re.search(r"\b(how old|your age|age in years)\b", text):
        intent, subject = "AGE", "identity"
    elif fk in ("first_name", "middle_name", "last_name", "full_name") or any(k in text for k in ("first name", "middle name", "last name", "full name", "given name", "family name")):
        intent, subject = "PERSONAL_IDENTITY", "identity"
    elif fk in ("email", "alt_email", "phone", "phone_country_code", "linkedin", "github", "portfolio") or any(k in text for k in ("email", "phone", "mobile", "linkedin", "github", "portfolio")):
        intent, subject = "CONTACT_INFORMATION", "contact"
    elif fk in ("expected_ctc",) or (legacy_category == "ctc_expected") or any(k in text for k in ("expected ctc", "expected salary", "salary expectation", "desired salary", "expected annual")):
        intent = "COMPENSATION_RANGE" if opts and ft in ("select", "radio", "custom_dropdown") else "EXPECTED_COMPENSATION"
        subject = "compensation"
    elif fk in ("current_ctc", "last_drawn_ctc") or (legacy_category == "ctc_current") or any(k in text for k in ("current ctc", "current salary", "last drawn", "current annual")):
        intent = "COMPENSATION_RANGE" if opts and ft in ("select", "radio", "custom_dropdown") else "CURRENT_COMPENSATION"
        subject = "compensation"
    elif fk in ("notice_period_days",) and not re.search(r"\b(immediate|join immediately|available to join)\b", text):
        intent, subject = "NOTICE_PERIOD", "availability"
    elif fk in ("immediate_joiner",) or any(k in text for k in ("available to join", "joining availability", "immediate joiner", "how soon can you join")):
        intent, subject = "JOINING_AVAILABILITY", "availability"
    elif fk == "preferred_locations" or "preferred location" in text or "preferred work location" in text:
        intent, subject = "PREFERRED_LOCATION", "location"
    elif fk in ("current_location", "city", "country", "postal_code") or "current location" in text or "residing" in text:
        intent, subject = "CURRENT_LOCATION", "location"
    elif fk == "require_sponsorship" or "sponsorship" in text or "visa" in text:
        intent, subject = "SPONSORSHIP", "work_authorization"
    elif fk == "work_authorization" or "authorized to work" in text or "work authorization" in text:
        intent, subject = "WORK_AUTHORIZATION", "work_authorization"
    elif any(k in text for k in ("consent", "privacy", "handling of your data", "agree with handling")):
        intent, subject = "CONSENT", "consent"
    elif any(k in text for k in ("certification", "certified", "certificate")):
        intent, subject = "CERTIFICATION", "certification"
    elif any(k in text for k in ("education", "degree", "university", "college", "graduation")):
        intent, subject = "EDUCATION", "education"
    elif any(k in text for k in ("relative", "family member", "friend working")):
        intent, subject = "RELATIVE_AT_COMPANY", "employment"
    elif any(k in text for k in ("previously worked", "formerly employed", "previously employed")):
        intent, subject = "PREVIOUS_EMPLOYMENT", "employment"
    elif fk == "total_experience_years" or any(k in text for k in ("total experience", "overall experience", "worked professionally", "overall work experience")):
        intent, subject = "OVERALL_EXPERIENCE", "experience"
    elif sk:
        subject = sk
        if control_type == "TEXTAREA" or any(k in text for k in ("describe", "explain", "elaborate", "tell us about")):
            intent = "SKILL_EXPERIENCE_DESCRIPTION"
        elif any(k in text for k in ("how many years", "years of", "duration", "months of")):
            intent = "SKILL_EXPERIENCE_DURATION"
        else:
            intent = "SKILL_EXPERIENCE_BOOLEAN"
    elif legacy_category == "custom_screening":
        intent = "UNKNOWN"

    # Answer type (independent of control_type)
    eat = (expected_answer_type or "").lower()
    if intent in ("CURRENT_COMPENSATION", "EXPECTED_COMPENSATION", "COMPENSATION_RANGE"):
        answer_type = "CURRENCY"
    elif intent in ("DATE_OF_BIRTH",):
        answer_type = "DATE"
    elif intent in ("SKILL_EXPERIENCE_BOOLEAN", "WORK_AUTHORIZATION", "SPONSORSHIP", "CONSENT", "RELATIVE_AT_COMPANY", "PREVIOUS_EMPLOYMENT") or eat == "boolean":
        answer_type = "BOOLEAN"
    elif intent in ("OVERALL_EXPERIENCE", "SKILL_EXPERIENCE_DURATION", "NOTICE_PERIOD", "AGE") or eat in ("integer", "number", "decimal"):
        answer_type = "DECIMAL" if eat == "decimal" else ("DURATION" if intent in ("OVERALL_EXPERIENCE", "SKILL_EXPERIENCE_DURATION") else "INTEGER")
    elif intent == "SKILL_EXPERIENCE_DESCRIPTION" or control_type == "TEXTAREA":
        answer_type = "LONG_TEXT"
    elif opts and control_type in ("RADIO", "SELECT", "CUSTOM_DROPDOWN"):
        answer_type = "SINGLE_CHOICE"
    elif opts and control_type == "MULTI_SELECT":
        answer_type = "MULTIPLE_CHOICE"
    elif control_type == "UNKNOWN":
        answer_type = "UNKNOWN"
    else:
        answer_type = "TEXT"

    return {
        "subject": subject,
        "intent": intent,
        "answer_type": answer_type,
        "control_type": control_type,
    }


def map_browser_action(control_type: str, formatted_value: object, status: str) -> dict:
    if status != "RESOLVED":
        return {"action": None, "formatted_value": None}
    act_map = {
        "TEXT": "FILL_TEXT",
        "EMAIL": "FILL_TEXT",
        "NUMBER": "FILL_NUMBER",
        "DATE": "FILL_DATE",
        "TEXTAREA": "FILL_TEXTAREA",
        "RADIO": "SELECT_RADIO",
        "CHECKBOX": "CHECK_CHECKBOX",
        "SELECT": "SELECT_DROPDOWN",
        "CUSTOM_DROPDOWN": "SELECT_DROPDOWN",
        "AUTOCOMPLETE": "SELECT_AUTOCOMPLETE",
        "MULTI_SELECT": "SELECT_MULTIPLE",
        "FILE_UPLOAD": "UPLOAD_FILE",
    }
    act = act_map.get(control_type, "FILL_TEXT")
    val_out = formatted_value
    if act == "FILL_NUMBER" and isinstance(formatted_value, str):
        try:
            val_out = int(formatted_value) if formatted_value.isdigit() else float(formatted_value)
        except Exception:
            val_out = formatted_value
    return {"action": act, "formatted_value": val_out}
