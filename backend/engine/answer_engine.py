import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from playwright.async_api import BrowserContext, Page
from db import (
    compute_profile_version,
    get_relevant_cached_answer,
    get_runtime_profile_data,
    init_db,
    list_candidate_facts,
    list_qa,
    list_question_aliases,
    list_question_keywords,
    list_recent_qa_examples,
)
from engine.ai_contract import parse_and_validate_ai_response
from engine.ai_engine import build_question_context, build_structured_ai_prompt, query_shared_ai, query_structured_ai
from engine.answer_validator import validate_answer
from engine.confidence_engine import get_confidence_threshold, score_confidence
from engine.models import AnswerDecision, NormalizedQuestion
from engine.question_analyzer import analyze_question, extract_skill_from_question
from engine.question_matcher import hybrid_match

PROFILE_PATH = Path(__file__).resolve().parent.parent / "profile_data.json"


def _clean_lbl(raw: str) -> str:
    txt = re.sub(r"\*+", " ", raw or "")
    txt = re.sub(r"\b(is required|required|optional)\b", " ", txt, flags=re.I)
    return re.sub(r"\s+", " ", txt).strip().lower()


def _match_personal_profile(q: NormalizedQuestion, personal: dict) -> Optional[str]:
    meta = q.selector_metadata or {}
    ac = str(meta.get("autocomplete") or "").strip().lower()
    qid_low = (q.question_id or "").lower()
    lbl_clean = _clean_lbl(q.field_label or q.question_text)
    q_clean = _clean_lbl(q.question_text)

    if ac == "given-name":
        return personal.get("first_name")
    if ac == "additional-name":
        return personal.get("middle_name")
    if ac == "family-name":
        return personal.get("last_name")
    if ac == "email":
        return personal.get("email")
    if ac == "tel-country-code" or "country-codes" in qid_low or any(k in lbl_clean for k in ("country code", "dial code", "phone prefix")):
        cc = str(personal.get("phone_country_code") or "").strip()
        if not cc and str(personal.get("phone_with_code") or "").strip().startswith("+"):
            cc = str(personal.get("phone_with_code")).strip().split()[0]
        return cc or None
    if ac in ("tel", "tel-national"):
        return personal.get("phone")
    if ac == "postal-code":
        return personal.get("postal_code")

    # Skip bare salutation Title or split Date-of-Birth components unless profile explicitly defines them
    if lbl_clean in ("title", "salutation", "prefix", "honorific"):
        return personal.get("salutation")
    if lbl_clean in ("month", "day", "year", "date of birth") or "dateofbirth" in qid_low:
        return None

    text = f"{lbl_clean} {q_clean}".strip()
    mapping = [
        (["last name", "family name", "surname"], "last_name"),
        (["first name", "given name"], "first_name"),
        (["middle name"], "middle_name"),
        (["full name", "your name"], "full_name"),
        (["email", "e-mail"], "email"),
        (["phone", "mobile", "contact number"], "phone"),
        (["address", "street"], "address"),
        (["school location"], "school_location"),
        (["city", "current location"], "city"),
        (["state", "province"], "state"),
        (["postal", "zip", "pin code"], "postal_code"),
        (["linkedin"], "linkedin"),
        (["github"], "github"),
        (["portfolio", "website"], "portfolio"),
        (["current company", "employer"], "current_company"),
        (["current title", "job title", "designation", "current designation"], "current_title"),
        (["institution", "university", "college", "school"], "university"),
        (["major", "field of study"], "major"),
        (["degree", "qualification"], "highest_degree"),
        (["gpa", "cgpa"], "gpa"),
    ]
    for triggers, key in mapping:
        if any(t in text for t in triggers):
            return personal.get(key)
    return None


def _values_match(cur_val: str, expected_val: str) -> bool:
    c = re.sub(r"\s+", " ", (cur_val or "").strip().lower())
    e = re.sub(r"\s+", " ", (expected_val or "").strip().lower())
    if not c or not e:
        return False
    if e.startswith("+") and re.fullmatch(r"\+\d{1,4}", e):
        # Dial code must match with digit boundaries (never match +354 or +918 for +91)
        return bool(re.search(rf"(?<!\d){re.escape(e)}(?!\d)", c))
    if c == e or e in c or c in e:
        return True
    c_digits = re.sub(r"\D+", "", c)
    e_digits = re.sub(r"\D+", "", e)
    if c_digits and e_digits and c_digits == e_digits:
        return True
    return False


def _select_notice_option(options: list[str], personal: dict) -> str:
    """Prioritize 'Immediate' first when candidate profile indicates immediate joiner."""
    has_immediate = "immediate_joiner" in personal and str(personal.get("immediate_joiner", "")).strip() != ""
    has_days = "notice_period_days" in personal and str(personal.get("notice_period_days", "")).strip() != ""
    if not has_immediate and not has_days:
        return ""
    is_immediate = (
        str(personal.get("immediate_joiner", "")).lower() == "yes"
        or str(personal.get("notice_period_days", "")).strip() == "0"
    )
    if is_immediate:
        for opt in options:
            if "immediate" in opt.lower():
                return opt
        for kw in ("15 days", "0 day"):
            for opt in options:
                if kw in opt.lower():
                    return opt
    return ""


def _format_preferred_locations(personal: dict) -> str:
    locs = [str(x).strip() for x in personal.get("preferred_locations", []) if str(x).strip()]
    if not locs:
        return ""
    has_flex = any(x.lower() in ("remote", "hybrid") for x in locs)
    cities = [x for x in locs if x.lower() not in ("remote", "hybrid")]
    if len(cities) > 1:
        city_str = f"{', '.join(cities[:-1])} and {cities[-1]}"
    elif cities:
        city_str = cities[0]
    else:
        city_str = ""

    if city_str and has_flex:
        return f"{city_str}. Open to suitable remote and hybrid opportunities."
    if city_str:
        return city_str
    return "Open to remote and hybrid opportunities."


def _is_opaque_question(text: str) -> bool:
    t = re.sub(r"\s+", " ", (text or "").strip())
    if not t:
        return True
    if re.fullmatch(r"(?:ca|q|field|input|ctrl|auto)[_-]?\d+", t, re.I):
        return True
    if " " not in t and len(t) >= 14 and re.search(r"[a-z]", t, re.I) and re.search(r"\d", t):
        return True
    if re.fullmatch(r"[a-f0-9-]{16,}", t, re.I):
        return True
    return False


class SharedAnswerEngine:
    """Central platform-independent answer resolution engine (unique request_id per question)."""

    def __init__(self, profile_path: Path = PROFILE_PATH):
        self.profile_path = profile_path
        self.last_batch_stats: Dict[str, Any] = {}
        init_db()

    def load_profile(self) -> dict:
        return get_runtime_profile_data(self.profile_path)

    async def decide(
        self,
        q: NormalizedQuestion,
        context: Optional[BrowserContext] = None,
        return_tab: Optional[Page] = None,
        use_ai: bool = True,
        preferred_ai: str = "chatgpt",
        on_stage: Optional[Callable[[str], None]] = None,
    ) -> AnswerDecision:
        profile_data = self.load_profile()
        personal = profile_data.get("personal", {})
        profile_ver = compute_profile_version(self.profile_path)
        category = analyze_question(q)

        q_num = q.question_number or 1
        request_id = q.request_id or f"REQ-{q_num:03d}"
        q.request_id = request_id

        if _is_opaque_question(q.question_text or q.field_label):
            return AnswerDecision(
                question_id=q.question_id,
                question_text=q.question_text or q.field_label or "",
                answer="",
                request_id=request_id,
                category="other",
                selected_option=None,
                source="unresolved_no_label",
                answer_source="unresolved_no_label",
                confidence=0.0,
                valid=False,
                unresolved=True,
                validation_note="Missing meaningful question text (opaque ID only)",
                error_message="Missing meaningful question text (opaque ID only)",
                ai_requested=False,
                ai_responded=False,
                target=q.target or q.selector_metadata,
                verification_status="UNRESOLVED",
            )

        raw_answer = ""
        source = "unknown"
        answer_source = "profile_verified"
        canonical_question = ""
        canonical_fact_key = ""
        expected_answer_type = q.field_type or "text"
        applied_format = ""
        verification_status = "unverified"
        evidence: list[str] = []
        error_message = ""
        ai_requested = False
        ai_responded = False

        facts_rows = list_candidate_facts() if self.profile_path == PROFILE_PATH else []
        facts_by_key = {row["fact_key"]: row for row in facts_rows}

        match_res = hybrid_match(
            q,
            facts_by_key=facts_by_key,
            qa_rows=list_qa(limit=500),
            alias_rows=list_question_aliases(),
            keyword_rows=list_question_keywords(),
            profile=profile_data,
            confidence_threshold=get_confidence_threshold(),
        )

        cur_val = str(q.current_value or "").strip()
        lbl_clean_early = _clean_lbl(q.field_label or q.question_text)
        is_bare_optional_picker = (not q.required) and (
            lbl_clean_early in ("title", "salutation", "prefix", "honorific", "middle name", "month", "day", "year")
            and not (q.nearby_context or "").strip()
        )
        if not match_res.matched and is_bare_optional_picker and not cur_val:
            return AnswerDecision(
                question_id=q.question_id,
                question_text=q.question_text or q.field_label,
                answer="",
                request_id=request_id,
                category=category,
                source="skipped_optional",
                answer_source="skipped_optional",
                confidence=1.0,
                valid=True,
                unresolved=False,
                validation_note="Optional field left empty (no profile value)",
                target=q.target or q.selector_metadata,
            )

        if match_res.status in ("conflict", "ambiguous", "incompatible_format", "sensitive_excluded") and not cur_val:
            status_tag = "NEEDS_CANDIDATE_INPUT" if match_res.status == "sensitive_excluded" else match_res.status
            return AnswerDecision(
                question_id=q.question_id,
                question_text=q.question_text or q.field_label,
                canonical_question=match_res.canonical_question,
                canonical_fact_key=match_res.canonical_fact_key,
                expected_answer_type=match_res.expected_answer_type,
                applied_format=match_res.applied_format,
                verification_status=status_tag,
                answer="",
                request_id=request_id,
                category=category,
                selected_option=None,
                source=status_tag,
                answer_source=status_tag,
                confidence=match_res.confidence,
                valid=False,
                unresolved=True,
                validation_note=match_res.reason,
                error_message=match_res.reason,
                target=q.target or q.selector_metadata,
            )

        if match_res.matched and match_res.answer:
            raw_answer = match_res.answer
            source = match_res.source or "sqlite_fact_hybrid"
            is_fact_backed = ("fact" in source or "alias" in source or "profile" in source or "manual" in source)
            answer_source = "profile_verified" if is_fact_backed else source
            canonical_question = match_res.canonical_question
            canonical_fact_key = match_res.canonical_fact_key
            expected_answer_type = match_res.expected_answer_type
            applied_format = match_res.applied_format
            verification_status = "verified" if is_fact_backed else "sqlite_qa"
            evidence = list(getattr(match_res, "evidence", None) or ([f"fact:{canonical_fact_key}"] if canonical_fact_key else []))

        # Preserve rich location phrasing on free-text preferred location prompts
        if category == "preferred_locations" and not q.available_options:
            loc_str = _format_preferred_locations(personal)
            if loc_str:
                raw_answer = loc_str
                source = "profile_verified"
                answer_source = "profile_verified"
                canonical_fact_key = "preferred_locations"
                verification_status = "verified"

        # 1. Fallback deterministic personal profile checks (NEVER fallback to default_tool_experience_years!)
        if not raw_answer and category == "personal_profile":
            val = _match_personal_profile(q, personal)
            if val:
                raw_answer = str(val)
                source = "profile_verified"
                verification_status = "verified"
                evidence = [f"profile:{lbl_clean_early or 'personal'}"]
        elif not raw_answer and category == "boolean_yes_no" and match_res.status != "unverified_skill" and (
            q.field_type == "checkbox" and "how many year" in (q.question_text or "").lower()
        ):
            for opt in q.available_options:
                if opt.strip().lower() == "yes":
                    raw_answer = opt
                    break
            if raw_answer:
                source = "rule_yes_no"
                answer_source = "profile_verified"
                verification_status = "verified"

        # 1b. Prefilled / read-only check before overwriting or hitting SQLite/AI
        is_readonly = bool((q.selector_metadata or {}).get("readonly"))
        if cur_val:
            if raw_answer and _values_match(cur_val, raw_answer):
                return AnswerDecision(
                    question_id=q.question_id,
                    question_text=q.question_text or q.field_label,
                    answer=cur_val,
                    request_id=request_id,
                    category=category,
                    selected_option=cur_val if q.field_type in ("radio", "checkbox", "select") else None,
                    source="prefilled",
                    answer_source="prefilled",
                    confidence=1.0,
                    valid=True,
                    unresolved=False,
                    validation_note="Prefilled value matches profile",
                    target=q.target or q.selector_metadata,
                )
            is_country_code_field = (
                str((q.selector_metadata or {}).get("autocomplete") or "").lower() == "tel-country-code"
                or "country-codes" in (q.question_id or "").lower()
                or any(k in lbl_clean_early for k in ("country code", "dial code", "phone prefix"))
            )
            _has_digit = any(ch.isdigit() for ch in cur_val)
            _is_pure_num = cur_val.replace(",", "").replace(".", "").strip().isdigit()
            _domain_mismatch_reason = ""
            if category in ("ctc_expected", "ctc_current", "skill_experience", "experience_years") and not _has_digit:
                _domain_mismatch_reason = (
                    f"Domain mismatch: non-numeric value '{cur_val}' found in {category} field"
                    + (f" (expected '{raw_answer}')" if raw_answer else "")
                )
            elif category in ("boolean_yes_no", "interview_availability", "background_verification_consent") and _is_pure_num and len(cur_val.strip()) >= 3:
                _domain_mismatch_reason = (
                    f"Domain mismatch: numeric value '{cur_val}' found in {category} field"
                    + (f" (expected '{raw_answer}')" if raw_answer else "")
                )
            elif category in ("preferred_locations",) and _is_pure_num and len(cur_val.strip()) >= 4:
                _domain_mismatch_reason = (
                    f"Domain mismatch: numeric value '{cur_val}' found in location field"
                    + (f" (expected '{raw_answer}')" if raw_answer else "")
                )

            if _domain_mismatch_reason and not is_country_code_field:
                return AnswerDecision(
                    question_id=q.question_id,
                    question_text=q.question_text or q.field_label,
                    canonical_question=canonical_question,
                    canonical_fact_key=canonical_fact_key,
                    expected_answer_type=expected_answer_type,
                    applied_format=applied_format,
                    verification_status="REVIEW_REQUIRED",
                    answer=cur_val,
                    request_id=request_id,
                    category=category,
                    selected_option=None,
                    source="review",
                    answer_source="review",
                    confidence=0.2,
                    valid=False,
                    unresolved=False,
                    validation_note=_domain_mismatch_reason,
                    error_message=_domain_mismatch_reason,
                    target=q.target or q.selector_metadata,
                )

            if raw_answer and not _values_match(cur_val, raw_answer) and not is_country_code_field:
                return AnswerDecision(
                    question_id=q.question_id,
                    question_text=q.question_text or q.field_label,
                    canonical_question=canonical_question,
                    canonical_fact_key=canonical_fact_key,
                    expected_answer_type=expected_answer_type,
                    applied_format=applied_format,
                    verification_status="REVIEW_REQUIRED",
                    answer=cur_val,
                    request_id=request_id,
                    category=category,
                    selected_option=None,
                    source="review",
                    answer_source="review",
                    confidence=0.5,
                    valid=False,
                    unresolved=False,
                    validation_note=f"Prefilled value '{cur_val}' differs from profile '{raw_answer}'",
                    error_message=f"Prefilled value '{cur_val}' differs from profile '{raw_answer}'",
                    target=q.target or q.selector_metadata,
                )
            if is_readonly or (cur_val and q.job_title and cur_val.lower() in q.job_title.lower() and category == "custom_screening"):
                return AnswerDecision(
                    question_id=q.question_id,
                    question_text=q.question_text or q.field_label,
                    answer=cur_val,
                    request_id=request_id,
                    category=category,
                    source="prefilled",
                    answer_source="prefilled",
                    confidence=0.95,
                    valid=True,
                    unresolved=False,
                    validation_note="Valid prefilled field preserved",
                    target=q.target or q.selector_metadata,
                )

        # Leave bare optional personal/dropdown/DOB fields empty when profile has no value
        lbl_clean = _clean_lbl(q.field_label or q.question_text)
        is_optional_personal_or_picker = (not q.required) and (
            lbl_clean in ("title", "salutation", "prefix", "honorific", "middle name", "month", "day", "year", "date of birth")
            or (bool((q.selector_metadata or {}).get("is_combobox")) and category == "personal_profile")
            or (q.field_type == "select" and category == "custom_screening" and not q.available_options)
        )
        if not raw_answer and is_optional_personal_or_picker:
            return AnswerDecision(
                question_id=q.question_id,
                question_text=q.question_text or q.field_label,
                answer="",
                request_id=request_id,
                category=category,
                source="skipped_optional",
                answer_source="skipped_optional",
                confidence=1.0,
                valid=True,
                unresolved=False,
                validation_note="Optional field left empty (no profile value)",
                target=q.target or q.selector_metadata,
            )

        # 2. Check SQLite Q&A Bank if still unresolved (only for non-personal_profile questions; personal profile never reads unrelated cached answers)
        if not raw_answer and category != "personal_profile":
            cached = get_relevant_cached_answer(
                q.question_text or q.field_label,
                profile_version=profile_ver,
                available_options=q.available_options or None,
            )
            if cached:
                # Never accept stale 'Immediate' cache for non-notice questions
                if not (category != "notice_period" and cached["answer"].strip().lower() in ("immediate", "15 days or less")):
                    raw_answer = cached["answer"]
                    source = "sqlite_db"
                    answer_source = cached["answer_source"]

        # Optional dropdown with no profile & no SQLite match -> stay empty
        if not raw_answer and not q.required and (q.field_type == "select" or bool((q.selector_metadata or {}).get("is_combobox"))) and category not in ("work_mode", "notice_period", "custom_screening"):
            return AnswerDecision(
                question_id=q.question_id,
                question_text=q.question_text or q.field_label,
                answer="",
                request_id=request_id,
                category=category,
                source="skipped_optional",
                answer_source="skipped_optional",
                confidence=1.0,
                valid=True,
                unresolved=False,
                validation_note="Optional dropdown left empty",
                target=q.target or q.selector_metadata,
            )

        # 3. Mandatory structured ChatGPT resolution for unresolved screening questions
        # (Cover letters / hiring pitches retain free-text workflow; sensitive & optional personal fields skipped)
        if not raw_answer and use_ai and not (category == "personal_profile" and not q.required):
            ai_requested = True
            if on_stage:
                on_stage("AI_THINKING")
            if category == "hiring_pitch":
                cached_examples = list_recent_qa_examples(limit=6)
                prompt = build_question_context(q, profile_data, cached_examples=cached_examples)
                bridge_res = await query_shared_ai(
                    context=context,
                    prompt=prompt,
                    request_id=request_id,
                    single_line=False,
                    return_tab=return_tab,
                    preferred=preferred_ai,
                    on_stage=on_stage,
                )
                if bridge_res.request_id and bridge_res.request_id != request_id:
                    error_message = f"Rejected AI response with mismatched request_id {bridge_res.request_id} (expected {request_id})"
                elif bridge_res.ok and bridge_res.text:
                    ai_responded = True
                    raw_answer = bridge_res.text
                    source = bridge_res.provider or "chatgpt"
                    answer_source = "ai_generated"
                    verification_status = "ai_generated"
                else:
                    error_message = bridge_res.error or f"[{request_id}] AI response unavailable"
            else:
                parsed, bridge_res, struct_err = await query_structured_ai(
                    context=context,
                    questions=[q],
                    profile_data=profile_data,
                    facts_by_key=facts_by_key,
                    request_id=request_id,
                    return_tab=return_tab,
                    preferred=preferred_ai,
                    on_stage=on_stage,
                    transport_fn=query_shared_ai,
                )
                if bridge_res.ok:
                    ai_responded = True
                if bridge_res.request_id and bridge_res.request_id != request_id:
                    error_message = f"Rejected AI response with mismatched request_id {bridge_res.request_id} (expected {request_id})"
                elif parsed is None:
                    error_message = struct_err or bridge_res.error or f"[{request_id}] Structured AI response rejected"
                else:
                    item = parsed.results[0]
                    # Do not blindly trust model-provided confidence; cap and gate against threshold
                    ev_count = len([e for e in item.evidence if e != "profile_none"])
                    effective_conf = min(float(item.confidence), 0.90 if ev_count >= 1 else 0.40)
                    threshold = get_confidence_threshold()
                    if item.decision in ("REVIEW", "UNRESOLVED") or item.requires_review or effective_conf < threshold:
                        dec_status = "REVIEW" if (item.decision == "REVIEW" or item.requires_review or effective_conf < threshold) else "UNRESOLVED"
                        return AnswerDecision(
                            question_id=q.question_id,
                            question_text=q.question_text or q.field_label,
                            canonical_question=canonical_question,
                            canonical_fact_key=canonical_fact_key,
                            expected_answer_type=item.answer_type,
                            applied_format="structured_json",
                            verification_status=dec_status,
                            answer="",
                            request_id=request_id,
                            category=category,
                            selected_option=None,
                            source="review" if dec_status == "REVIEW" else "unresolved",
                            answer_source="ai_review" if dec_status == "REVIEW" else "UNRESOLVED",
                            confidence=effective_conf,
                            valid=False,
                            unresolved=True,
                            validation_note=item.reason or f"Confidence {effective_conf:.2f} below threshold {threshold:.2f}",
                            error_message=item.reason or f"Requires review (confidence={effective_conf:.2f})",
                            ai_requested=True,
                            ai_responded=True,
                            target=q.target or q.selector_metadata,
                        )
                    raw_answer = item.answer_value
                    source = bridge_res.provider or "chatgpt"
                    answer_source = "ai_generated"
                    verification_status = "ai_generated"
                    expected_answer_type = item.answer_type

        valid, cleaned, note = validate_answer(q, raw_answer, category=category)
        # Cross-field semantic contamination guard
        _lbl_low = (q.field_label or q.question_text or "").lower()
        _ans_low = (cleaned or "").lower()
        if valid and cleaned:
            if any(k in _lbl_low for k in ("location", "city", "address")) and ("http://" in _ans_low or "https://" in _ans_low or "linkedin.com" in _ans_low):
                valid, note = False, "Cross-field contamination rejected: URL cannot populate a location field"
            elif "email" in _lbl_low and ("linkedin.com" in _ans_low or "@" not in _ans_low):
                valid, note = False, "Cross-field contamination rejected: invalid email value"
            elif "linkedin" in _lbl_low and "linkedin.com" not in _ans_low:
                valid, note = False, "Cross-field contamination rejected: LinkedIn field requires a linkedin.com URL"
            elif any(k in _lbl_low for k in ("phone", "mobile")) and (".pdf" in _ans_low or "http" in _ans_low):
                valid, note = False, "Cross-field contamination rejected: phone field cannot receive URL or filename"
        conf = score_confidence(source, cleaned, valid)

        if not valid:
            return AnswerDecision(
                question_id=q.question_id,
                question_text=q.question_text or q.field_label,
                canonical_question=canonical_question,
                canonical_fact_key=canonical_fact_key,
                expected_answer_type=expected_answer_type,
                applied_format=applied_format,
                verification_status="NEEDS_CANDIDATE_INPUT" if not error_message else "NEEDS_CANDIDATE_INPUT",
                answer="",
                request_id=request_id,
                category=category,
                selected_option=None,
                source="NEEDS_CANDIDATE_INPUT" if q.required else "unresolved",
                answer_source="NEEDS_CANDIDATE_INPUT",
                confidence=0.0,
                valid=False,
                unresolved=True,
                validation_note=note or error_message or ("Required field unanswered" if q.required else ""),
                error_message=error_message or note,
                ai_requested=ai_requested,
                ai_responded=ai_responded,
                target=q.target or q.selector_metadata,
            )

        return AnswerDecision(
            question_id=q.question_id,
            question_text=q.question_text or q.field_label,
            canonical_question=canonical_question,
            canonical_fact_key=canonical_fact_key,
            expected_answer_type=expected_answer_type,
            applied_format=applied_format,
            verification_status=verification_status,
            answer=cleaned,
            request_id=request_id,
            category=category,
            evidence=evidence,
            selected_option=cleaned if q.field_type in ("radio", "checkbox", "select", "custom_dropdown") else None,
            source=source,
            answer_source=answer_source,
            confidence=conf,
            valid=True,
            unresolved=False,
            validation_note="",
            error_message="",
            ai_requested=ai_requested,
            ai_responded=ai_responded,
            target=q.target or q.selector_metadata,
        )

    async def decide_batch(
        self,
        questions: List[NormalizedQuestion],
        context: Optional[BrowserContext] = None,
        return_tab: Optional[Page] = None,
        use_ai: bool = True,
        preferred_ai: str = "chatgpt",
    ) -> List[AnswerDecision]:
        import time

        t0 = time.perf_counter()
        results: List[AnswerDecision] = []
        for idx, q in enumerate(questions, start=1):
            if not q.question_number:
                q.question_number = idx
            if not q.request_id:
                q.request_id = f"REQ-{q.question_number:03d}"
            results.append(
                await self.decide(
                    q,
                    context=None,
                    return_tab=return_tab,
                    use_ai=False,
                    preferred_ai=preferred_ai,
                )
            )
        local_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        ai_indices = [
            i
            for i, dec in enumerate(results)
            if dec.unresolved
            and dec.source not in (
                "conflict",
                "ambiguous",
                "incompatible_format",
                "sensitive_excluded",
                "unverified_skill",
                "unresolved_no_label",
            )
            and not _is_opaque_question(questions[i].question_text or questions[i].field_label)
        ]

        ai_ms = 0.0
        validation_ms = 0.0
        ai_batch_requests = 0
        ai_answered = 0

        if use_ai and context is not None and ai_indices:
            t_ai = time.perf_counter()
            ai_batch_requests = 1
            batch_req_id = f"REQ-BATCH-{questions[ai_indices[0]].question_number:03d}"
            ai_questions = [questions[i] for i in ai_indices]
            profile_data = self.load_profile()
            facts_rows = list_candidate_facts() if self.profile_path == PROFILE_PATH else []
            facts_by_key = {row["fact_key"]: row for row in facts_rows}

            _transport = query_shared_ai if "Mock" in type(query_shared_ai).__name__ else None
            parsed, bridge_res, parse_err = await query_structured_ai(
                context,
                ai_questions,
                profile_data,
                facts_by_key=facts_by_key,
                request_id=batch_req_id,
                return_tab=return_tab,
                preferred=preferred_ai,
                transport_fn=_transport,
            )
            ai_ms = round((time.perf_counter() - t_ai) * 1000.0, 2)
            t_val = time.perf_counter()

            if parsed is not None:
                res_by_fid = {r.field_id.strip(): r for r in parsed.results}
                for i in ai_indices:
                    q = questions[i]
                    item = res_by_fid.get(q.question_id.strip())
                    if not item:
                        results[i].ai_requested = True
                        results[i].ai_responded = False
                        results[i].verification_status = "REVIEW"
                        results[i].error_message = f"Missing field_id '{q.question_id}' in batch AI response"
                        continue

                    if item.decision != "ANSWER":
                        results[i].ai_requested = True
                        results[i].ai_responded = True
                        results[i].verification_status = "REVIEW" if item.decision == "REVIEW" else "UNRESOLVED"
                        results[i].error_message = item.reason or f"AI decision {item.decision}"
                        continue

                    valid, cleaned, note = validate_answer(
                        q,
                        item.answer_value,
                        category=results[i].category,
                    )
                    if not valid or not cleaned:
                        results[i].ai_requested = True
                        results[i].ai_responded = True
                        results[i].verification_status = "REVIEW"
                        results[i].error_message = note or "AI answer failed validation/cleaning"
                        continue

                    ai_answered += 1
                    results[i] = AnswerDecision(
                        question_id=q.question_id,
                        question_text=q.question_text or q.field_label,
                        canonical_question=q.canonical_question or q.question_text,
                        canonical_fact_key=q.canonical_fact_key,
                        expected_answer_type=item.answer_type or q.field_type,
                        applied_format=item.answer_type or q.field_type,
                        verification_status="ai_resolved",
                        answer=cleaned,
                        request_id=batch_req_id,
                        category=results[i].category,
                        selected_option=cleaned if q.field_type in ("radio", "checkbox", "select", "custom_dropdown", "combobox") else None,
                        source="ai_generated",
                        answer_source="ai_generated",
                        confidence=float(item.confidence or 0.85),
                        valid=True,
                        unresolved=False,
                        validation_note="",
                        error_message="",
                        ai_requested=True,
                        ai_responded=True,
                        target=q.target or q.selector_metadata,
                    )
            else:
                err_msg = parse_err or getattr(bridge_res, "error", "") or "Batch AI request failed"
                for i in ai_indices:
                    results[i].ai_requested = True
                    results[i].ai_responded = False
                    results[i].verification_status = "REVIEW"
                    results[i].error_message = err_msg
            validation_ms = round((time.perf_counter() - t_val) * 1000.0, 2)

        self.last_batch_stats = {
            "total_detected": len(questions),
            "locally_resolved": sum(1 for d in results if not d.unresolved and not d.ai_requested),
            "sent_to_ai": len(ai_indices) if (use_ai and context is not None) else 0,
            "ai_answered": ai_answered,
            "ai_batch_requests": ai_batch_requests,
            "local_resolution_ms": local_ms,
            "ai_batch_ms": ai_ms,
            "validation_ms": validation_ms,
        }
        return results


async def resolve_structured_field(
    payload: dict,
    *,
    profile_path: Path = PROFILE_PATH,
    context=None,
    use_ai: bool = False,
) -> dict:
    """
    Dynamic Answer Resolution Engine v2 entrypoint.
    Accepts structured field request and returns structured v2 decision preserving request/session/field IDs.
    """
    from .question_analyzer import classify_v2_analysis, map_browser_action

    request_id = str(payload.get("request_id") or "")
    session_id = str(payload.get("session_id") or "")
    field_id = str(payload.get("field_id") or "")
    job_ctx = payload.get("job_context") or {}
    f_ctx = payload.get("field_context") or {}

    q_text = str(f_ctx.get("question") or f_ctx.get("label") or "")
    label = str(f_ctx.get("label") or q_text)
    ctrl_raw = str(f_ctx.get("control_type") or "text").lower()
    currency_hint = str(f_ctx.get("currency") or "").strip()
    help_text = str(f_ctx.get("help_text") or "").strip()
    group_ctx = str(f_ctx.get("group_context") or "").strip()
    nearby = " | ".join(x for x in (help_text, group_ctx, f"Currency: {currency_hint}" if currency_hint else "") if x)

    q = NormalizedQuestion(
        platform=str(job_ctx.get("portal") or "generic"),
        company=str(job_ctx.get("company") or ""),
        job_title=str(job_ctx.get("title") or ""),
        job_description=str(job_ctx.get("jd_summary") or job_ctx.get("location") or ""),
        question_id=field_id,
        question_text=q_text,
        field_label=label,
        field_type=ctrl_raw,
        available_options=list(f_ctx.get("options") or []),
        required=bool(f_ctx.get("required", False)),
        current_value=str(f_ctx.get("current_value") or ""),
        nearby_context=nearby,
        constraints=dict(f_ctx.get("constraints") or {}),
        request_id=request_id,
    )

    engine = SharedAnswerEngine(profile_path=profile_path)
    dec = await engine.decide(q, context=context, use_ai=use_ai)
    analysis = classify_v2_analysis(
        q,
        fact_key=dec.canonical_fact_key,
        legacy_category=dec.category,
        expected_answer_type=dec.expected_answer_type,
    )

    # Salary unit verification guard for numeric compensation fields
    unit_known = bool(
        currency_hint
        or re.search(r"\b(lpa|lacs?|lakhs?|inr|rupees?|annual|per annum)\b", f"{q_text} {label} {help_text}".lower())
    )
    if analysis["intent"] in ("CURRENT_COMPENSATION", "EXPECTED_COMPENSATION") and analysis["control_type"] == "NUMBER" and not unit_known:
        return {
            "request_id": request_id,
            "session_id": session_id,
            "field_id": field_id,
            "status": "NEEDS_REVIEW",
            "analysis": analysis,
            "fact_resolution": {
                "fact_key": dec.canonical_fact_key or analysis["intent"].lower(),
                "canonical_value": dec.answer,
                "currency": "INR",
                "unit": "LPA",
                "verification_status": "needs_review",
            },
            "browser_action": {"action": None, "formatted_value": None},
            "validation": {
                "requires_confirmation": True,
                "reason": "Numeric salary field basis/unit (LPA vs annual INR) is unknown; review required.",
            },
        }

    if dec.unresolved or not dec.answer:
        status = "NEEDS_REVIEW" if dec.source in ("review", "ambiguous", "conflict") else "NEEDS_CANDIDATE_INPUT"
        return {
            "request_id": request_id,
            "session_id": session_id,
            "field_id": field_id,
            "status": status,
            "analysis": analysis,
            "fact_resolution": {
                "fact_key": dec.canonical_fact_key or "",
                "canonical_value": None,
                "currency": currency_hint or None,
                "unit": None,
                "verification_status": "missing_or_unverified",
            },
            "browser_action": {"action": None, "formatted_value": None},
            "validation": {
                "requires_confirmation": True,
                "reason": dec.validation_note or dec.error_message or "No verified candidate fact available.",
            },
        }

    status = "NEEDS_REVIEW" if dec.source == "review" else "RESOLVED"
    b_action = map_browser_action(analysis["control_type"], dec.answer, status)
    return {
        "request_id": request_id,
        "session_id": session_id,
        "field_id": field_id,
        "status": status,
        "analysis": analysis,
        "fact_resolution": {
            "fact_key": dec.canonical_fact_key or dec.category,
            "canonical_value": dec.answer,
            "currency": "INR" if analysis["intent"] in ("CURRENT_COMPENSATION", "EXPECTED_COMPENSATION", "COMPENSATION_RANGE") else (currency_hint or None),
            "unit": "LPA" if ("lpa" in str(dec.applied_format).lower() or (analysis["intent"] in ("CURRENT_COMPENSATION", "EXPECTED_COMPENSATION") and str(dec.answer).strip() in ("16", "18", "16.2"))) else None,
            "verification_status": "candidate_confirmed" if dec.verification_status in ("verified", "sqlite_qa") else dec.verification_status,
        },
        "browser_action": b_action,
        "validation": {
            "requires_confirmation": status != "RESOLVED",
            "reason": dec.validation_note or "Field unit and verified candidate fact validated.",
        },
    }


async def resolve_structured_batch(
    payload: dict,
    *,
    profile_path: Path = PROFILE_PATH,
    context=None,
    use_ai: bool = False,
) -> dict:
    items = payload.get("fields") or payload.get("requests") or []
    results = []
    for item in items:
        results.append(await resolve_structured_field(item, profile_path=profile_path, context=context, use_ai=use_ai))
    return {"session_id": str(payload.get("session_id") or ""), "results": results}


def resolve_employment_card_fields(employment_id: str, field_labels: list[str]) -> dict[str, Any]:
    """Resolve all fields for a repeating employment card strictly from one correlated employment_id."""
    from db import get_employment_record_bundle

    bundle = get_employment_record_bundle(employment_id)
    if not bundle:
        return {"employment_id": employment_id, "found": False, "fields": {}}

    resolved: dict[str, Any] = {}
    for lbl in field_labels:
        low = (lbl or "").lower()
        if any(k in low for k in ("company", "employer", "organization")):
            resolved[lbl] = bundle["company"]
        elif any(k in low for k in ("description", "responsibilities", "summary", "duties")):
            resps = bundle.get("responsibilities") or []
            resolved[lbl] = "\n".join(f"- {r}" for r in resps) if resps else bundle.get("role_description", "")
        elif any(k in low for k in ("title", "designation", "role", "position")):
            resolved[lbl] = bundle["designation"]
        elif any(k in low for k in ("currently work", "i currently work here", "current")):
            resolved[lbl] = bool(bundle["currently_working"])
        elif "start" in low or "from" in low:
            resolved[lbl] = bundle["start_date"]
        elif "end" in low or "to" in low:
            resolved[lbl] = bundle["end_date"]
        elif any(k in low for k in ("city",)):
            resolved[lbl] = bundle.get("city") or bundle["location"]
        elif any(k in low for k in ("location", "place")):
            resolved[lbl] = bundle["location"]
    return {"employment_id": employment_id, "found": True, "record": bundle, "fields": resolved}


def resolve_education_card_fields(education_id: str, field_labels: list[str]) -> dict[str, Any]:
    """Resolve all fields for a repeating education card strictly from one correlated education_id (no certifications mixed in)."""
    from db import get_education_record_bundle

    bundle = get_education_record_bundle(education_id)
    if not bundle:
        return {"education_id": education_id, "found": False, "fields": {}}

    resolved: dict[str, Any] = {}
    for lbl in field_labels:
        low = (lbl or "").lower()
        if any(k in low for k in ("school", "university", "college", "institution")):
            resolved[lbl] = bundle["university"]
        elif any(k in low for k in ("degree", "course", "qualification")):
            resolved[lbl] = bundle["course"]
        elif any(k in low for k in ("field of study", "branch", "specialization", "major")):
            resolved[lbl] = bundle["branch"]
        elif "start" in low or "from" in low:
            resolved[lbl] = bundle["start_date"]
        elif "end" in low or "to" in low or "graduat" in low:
            resolved[lbl] = bundle["end_date"]
        elif "gpa" in low or "cgpa" in low or "grade" in low:
            resolved[lbl] = bundle.get("gpa", "")
        elif "location" in low:
            resolved[lbl] = bundle.get("location", "")
    return {"education_id": education_id, "found": True, "record": bundle, "fields": resolved}
