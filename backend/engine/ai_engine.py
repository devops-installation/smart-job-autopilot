import json
from typing import Callable, Optional
from playwright.async_api import BrowserContext, Page
from ai_chat_bridge import BridgeResult, chatgpt_bridge
import db
from engine.ai_contract import StructuredAIResponse, parse_and_validate_ai_response
from engine.models import NormalizedQuestion


def _build_verified_profile_lines(profile_data: dict) -> list[str]:
    p = profile_data.get("personal", {}) or {}
    history = profile_data.get("work_history", []) or []
    history_str = "; ".join(
        f"{h.get('role', '')} at {h.get('company', '')} ({h.get('period', '')})".strip()
        for h in history
        if h.get("role") or h.get("company")
    )
    lines: list[str] = []
    if p.get("full_name"):
        lines.append(f"- Name: {p['full_name']}")
    if p.get("total_experience_years"):
        lines.append(f"- Total Professional Experience: {p['total_experience_years']} years")
    if p.get("current_title") or p.get("current_company"):
        lines.append(f"- Current Title & Company: {p.get('current_title', '')} at {p.get('current_company', '')}".strip())
    if history_str:
        lines.append(f"- Employment History: {history_str}")
    elif p.get("current_company"):
        lines.append(f"- Employment History: {p['current_company']}")
    if p.get("highest_degree") or p.get("university"):
        lines.append(f"- Education: {p.get('highest_degree', '')}, {p.get('university', '')} ({p.get('graduation_year', '')})".strip())
    if p.get("certifications"):
        lines.append(f"- Certifications: {p['certifications']}")
    if p.get("skills_summary"):
        lines.append(f"- Technical Skills: {p['skills_summary']}")
    notice_parts = []
    if str(p.get("immediate_joiner", "")).strip().lower() == "yes":
        notice_parts.append("Notice Period: Immediate joiner")
    elif p.get("notice_period_days") is not None and str(p.get("notice_period_days", "")).strip() != "":
        notice_parts.append(f"Notice Period: {p['notice_period_days']} days")
    if p.get("last_working_day"):
        notice_parts.append(f"Last Working Day: {p['last_working_day']}")
    if notice_parts:
        lines.append("- " + " | ".join(notice_parts))
    ctc_parts = []
    if p.get("current_ctc"):
        ctc_parts.append(f"Current CTC: {p['current_ctc']}")
    if p.get("expected_ctc"):
        ctc_parts.append(f"Expected CTC: {p['expected_ctc']}")
    if ctc_parts:
        lines.append("- " + " | ".join(ctc_parts))
    loc_parts = []
    if p.get("preferred_locations"):
        loc_parts.append(f"Preferred Locations: {', '.join(p['preferred_locations'])}")
    if p.get("current_location"):
        loc_parts.append(f"Current Location: {p['current_location']}")
    if loc_parts:
        lines.append("- " + " | ".join(loc_parts))
    if not lines:
        lines.append("- (No verified profile fields provided; return UNRESOLVED if fact is missing)")
    return lines


def build_question_context(
    q: NormalizedQuestion,
    profile_data: dict,
    cached_examples: list[dict] | None = None,
) -> str:
    """
    Build complete, verified prompt context with unique Request ID for ChatGPT/Gemini.
    Never invents fallback profile facts when profile keys are missing.
    """
    profile_block = "\n".join(_build_verified_profile_lines(profile_data))

    prev_qa_str = ""
    if cached_examples:
        prev_qa_str = "\nPreviously stored verified answers:\n" + "\n".join(
            f"- Q: {ex['original_question']} -> A: {ex['answer']}"
            for ex in cached_examples[:5]
        )

    options_str = ", ".join(q.available_options) if q.available_options else "None (free-form input)"

    if q.field_type == "number":
        format_rule = "Return ONLY a valid number (digits only)."
    elif q.field_type in ("select", "radio", "checkbox") and q.available_options:
        format_rule = f"Return ONLY ONE exact matching option from: [{options_str}]."
    elif q.field_type == "textarea":
        format_rule = "Return clean, concise plain text directly usable in the form textarea (1-3 sentences max, no intro/outro)."
    else:
        format_rule = "Return ONLY the concise value/short text directly usable in the form input."

    req_tag = q.request_id or f"REQ-{q.question_number or 1:03d}"

    return (
        f"[Request ID: {req_tag}] You are filling a live job application field for a candidate. Use ONLY verified profile facts below; NEVER fabricate experience.\n"
        f"Question #{q.question_number or 1}: {q.question_text}\n"
        f"Field Label: {q.field_label}\n"
        f"Field Type: {q.field_type}\n"
        f"Available Options: {options_str}\n"
        f"Target Job Title: {q.job_title}\n"
        f"Company: {q.company}\n"
        f"Job Description Excerpt: {(q.job_description or '')[:1000]}\n\n"
        f"Verified Candidate Profile:\n"
        f"{profile_block}\n"
        f"{prev_qa_str}\n\n"
        f"Strict Instructions:\n"
        f"1. Answer ONLY Question #{q.question_number or 1} above ({q.question_text}). Do NOT repeat answers to previous questions.\n"
        f"2. Do NOT include conversational introductions like 'Sure, here is your answer' or quotes.\n"
        f"3. {format_rule}\n"
        f"4. If verified evidence is genuinely unavailable to answer truthfully, reply with exactly: UNRESOLVED"
    )


def build_chat_turn_prompt(
    turn_field: dict,
    profile_data: dict,
    job_summary: dict,
    request_id: str,
    error_feedback: str = "",
) -> str:
    """
    Build a strictly isolated single-turn prompt containing ONLY:
    - Short job summary
    - Essential verified profile facts actually present in profile_data (zero invented defaults)
    - THIS turn's question, type, constraints, and option IDs (NEVER prior turns!)
    - Request ID markers <<<R_id ... R_id>>>
    """
    p = profile_data.get("personal", {}) or {}
    ftype = turn_field.get("type") or turn_field.get("field_type") or "short_text"
    q_text = (turn_field.get("question") or turn_field.get("question_text") or "").strip()
    options = turn_field.get("options") or []
    constraints = turn_field.get("constraints") or {}

    if options:
        opts_lines = "\n".join(f"- {o.get('id') or o.get('option_id')}: {o.get('text')}" for o in options)
        pick_rule = (
            "Return ONLY comma-separated option IDs (example: o1, o3)"
            if constraints.get("pick") == "multiple"
            else "Return ONLY ONE exact option ID (example: o1)"
        )
    elif ftype == "number":
        opts_lines = "None (numeric field)"
        pick_rule = "Return ONLY digits (example: 5). No units, no words."
    else:
        opts_lines = "None (written response)"
        max_c = constraints.get("max_chars")
        cap = f" Max {max_c} chars." if max_c else ""
        pick_rule = f"Return ONLY the exact concise text to paste into the form field (no greeting, no quotes, no markdown).{cap}"

    err_line = f"\nPrevious attempt failed validation/save error: {error_feedback}\n" if error_feedback else ""

    fact_bits: list[str] = []
    if p.get("full_name"):
        fact_bits.append(p["full_name"])
    if p.get("total_experience_years"):
        fact_bits.append(f"{p['total_experience_years']} yrs experience")
    if p.get("skills_summary"):
        fact_bits.append(f"Skills: {p['skills_summary']}")
    if str(p.get("immediate_joiner", "")).strip().lower() == "yes":
        fact_bits.append("Notice Period Immediate")
    elif p.get("notice_period_days") is not None and str(p.get("notice_period_days", "")).strip() != "":
        fact_bits.append(f"Notice Period {p['notice_period_days']} days")
    if p.get("last_working_day"):
        fact_bits.append(f"LWD {p['last_working_day']}")
    if p.get("current_ctc"):
        fact_bits.append(f"Current CTC {p['current_ctc']}")
    if p.get("expected_ctc"):
        fact_bits.append(f"Expected CTC {p['expected_ctc']}")
    if p.get("preferred_locations"):
        fact_bits.append(f"Locations {', '.join(p['preferred_locations'])}")
    facts_line = ", ".join(fact_bits) if fact_bits else "No verified profile facts provided."

    return (
        f"[Request ID: {request_id}]\n"
        f"TASK: Answer ONE job application form question using ONLY the verified candidate facts below.\n"
        f"ROLE: {job_summary.get('job_title', '')} @ {job_summary.get('company', '')} ({job_summary.get('location', '')})\n"
        f"CANDIDATE FACTS: {facts_line}\n\n"
        f"QUESTION: {q_text}\n"
        f"FIELD TYPE: {ftype}\n"
        f"OPTIONS:\n{opts_lines}\n"
        f"{err_line}\n"
        f"STRICT OUTPUT RULES:\n"
        f"1. {pick_rule}\n"
        f"2. If your verified profile facts do NOT support an honest answer, output `skip` inside the markers.\n"
        f"3. Wrap your final answer inside these exact markers with NO extra prose outside or inside:\n"
        f"<<<{request_id}\n<ANSWER>\n{request_id}>>>\n"
        f"Example:\n<<<{request_id}\n5\n{request_id}>>>"
    )


async def query_shared_ai(
    context: BrowserContext | None,
    prompt: str,
    request_id: str = "",
    single_line: bool = True,
    preserve_raw: bool = False,
    return_tab: Page | None = None,
    preferred: str = "chatgpt",
    timeout_sec: int = 45,
    retries: int = 1,
    focus_ai_tab: bool = False,
    on_stage: Optional[Callable[[str], None]] = None,
) -> BridgeResult:
    if context is None:
        return BridgeResult(ok=False, text="", request_id=request_id, error="Browser CDP context is not available.", state="Disconnected")
    return await chatgpt_bridge.generate(
        context=context,
        prompt=prompt,
        request_id=request_id,
        preferred=preferred,
        single_line=single_line,
        preserve_raw=preserve_raw,
        return_tab=return_tab,
        timeout_sec=timeout_sec,
        retries=retries,
        focus_ai_tab=focus_ai_tab,
        on_stage=on_stage,
    )


def build_structured_ai_prompt(
    questions: list[NormalizedQuestion],
    profile_data: dict,
    facts_by_key: dict[str, dict] | None = None,
    request_id: str = "REQ-001",
) -> tuple[str, set[str]]:
    """Build strict JSON-contract prompt with verified evidence IDs."""
    facts_by_key = facts_by_key or {}
    allowed_evidence_ids: set[str] = set()
    fact_lines: list[str] = []

    for fk, row in sorted(facts_by_key.items()):
        if fk == "default_tool_experience_years":
            continue
        if row.get("verified") and str(row.get("fact_value") or "").strip():
            ev_id = str(row.get("fact_id") or f"fact_{fk}")
            allowed_evidence_ids.add(ev_id)
            fact_lines.append(f"- [{ev_id}] {fk}: {row['fact_value']}")

    for sev in db.list_skill_evidence():
        if sev.get("evidence_status") == "verified":
            ev_id = str(sev["evidence_id"])
            allowed_evidence_ids.add(ev_id)
            yrs_info = sev["experience_years"] if sev.get("experience_years") is not None else "duration_unverified"
            fact_lines.append(f"- [{ev_id}] skill={sev['skill']} (level={sev['experience_level']}, years={yrs_info})")

    p = (profile_data or {}).get("personal", {}) or {}
    for k, v in p.items():
        if k == "default_tool_experience_years":
            continue
        if v not in (None, "", []):
            ev_id = f"profile_{k}"
            if f"fact_{k}" not in allowed_evidence_ids:
                allowed_evidence_ids.add(ev_id)
                fact_lines.append(f"- [{ev_id}] {k}: {v}")

    if not allowed_evidence_ids:
        allowed_evidence_ids.add("profile_none")
        fact_lines.append("- [profile_none] No verified facts available; use decision UNRESOLVED.")
    allowed_evidence_ids.add("technical_knowledge")
    fact_lines.append("- [technical_knowledge] General technical/conceptual knowledge (do NOT invent candidate work experience)")

    fields_spec = [
        {
            "field_id": q.question_id,
            "question": q.question_text or q.field_label,
            "semantic_context": q.nearby_context or "",
            "answer_type": q.field_type,
            "available_options": q.available_options,
            "required": q.required,
            "max_length": (q.constraints or {}).get("max_chars"),
        }
        for q in questions
    ]

    first = questions[0] if questions else None
    request_payload = {
        "request_id": request_id,
        "company": first.company if first else "",
        "role": f"{first.job_title} at {first.company}".strip(" at") if first else "",
        "job": {
            "title": first.job_title if first else "",
            "jd_summary": (first.job_description or "")[:600] if first else "",
        },
        "questions": fields_spec,
        "candidate_context": {
            "verified_facts": [l for l in fact_lines if l.startswith("- [fact_")][:20],
            "relevant_experience": [l for l in fact_lines if "skill=" in l][:15],
            "skills_and_knowledge": [l for l in fact_lines if l.startswith("- [profile_") or "technical_knowledge" in l][:15],
        },
        "instructions": [
            "Answer the actual question, not its field_id.",
            "Understand the meaning of each question before generating an answer.",
            "Use technically accurate and concise professional language.",
            "Use verified candidate information when a question asks about the candidate.",
            "Do not invent employers, certifications, dates, production experience, or personal facts.",
            "Distinguish conceptual technical explanations from claims about personal production experience.",
            "Cite ['technical_knowledge'] for conceptual technical explanations or verified fact IDs for candidate facts.",
            "For dropdowns, choose only an available compatible option.",
            "Return exactly one result for every input field_id, preserving original field_id values.",
            "Return valid JSON without Markdown fences.",
        ],
    }
    prompt = (
        f"[Request ID: {request_id}]\n"
        f"Verified Candidate Evidence IDs (use ONLY these IDs):\n"
        + "\n".join(fact_lines[:40])
        + "\n\nDynamic Request JSON:\n"
        + json.dumps(request_payload, ensure_ascii=False)
        + "\n\nTarget Fields JSON:\n"
        + json.dumps(fields_spec, ensure_ascii=False)
        + "\n\nReturn ONLY a single valid JSON object matching this exact schema (no prose outside JSON):\n"
        + json.dumps(
            {
                "schema_version": "1.0",
                "request_id": request_id,
                "status": "completed",
                "results": [
                    {
                        "field_id": fields_spec[0]["field_id"] if fields_spec else "field_1",
                        "decision": "ANSWER | REVIEW | UNRESOLVED",
                        "answer_type": fields_spec[0]["answer_type"] if fields_spec else "text",
                        "answer_value": "exact value or empty if UNRESOLVED",
                        "confidence": 0.95,
                        "evidence": [sorted(allowed_evidence_ids)[0]],
                        "requires_review": False,
                        "reason": "Short explanation citing verified evidence",
                    }
                ],
            },
            indent=2,
        )
    )
    return prompt, allowed_evidence_ids


async def query_structured_ai(
    context: BrowserContext | None,
    questions: list[NormalizedQuestion],
    profile_data: dict,
    *,
    facts_by_key: dict[str, dict] | None = None,
    request_id: str = "REQ-001",
    return_tab: Page | None = None,
    preferred: str = "chatgpt",
    timeout_sec: int = 45,
    on_stage: Optional[Callable[[str], None]] = None,
    transport_fn: Optional[Callable[..., object]] = None,
) -> tuple[StructuredAIResponse | None, BridgeResult, str]:
    prompt, allowed_ev = build_structured_ai_prompt(questions, profile_data, facts_by_key=facts_by_key, request_id=request_id)
    sender = transport_fn or query_shared_ai
    bridge_res = await sender(
        context=context,
        prompt=prompt,
        request_id=request_id,
        single_line=False,
        preserve_raw=True,
        return_tab=return_tab,
        preferred=preferred,
        timeout_sec=timeout_sec,
        retries=0,
        on_stage=on_stage,
    )
    if not bridge_res.ok or not (bridge_res.raw_text or bridge_res.text):
        return None, bridge_res, bridge_res.error or "Structured AI response unavailable"

    raw_payload = bridge_res.raw_text or bridge_res.text
    parsed, parse_err = parse_and_validate_ai_response(
        raw_payload,
        expected_request_id=request_id,
        expected_field_ids=[q.question_id for q in questions],
        allowed_evidence_ids=allowed_ev,
        field_options_by_id={q.question_id: q.available_options for q in questions},
        field_types_by_id={q.question_id: q.field_type for q in questions},
    )
    if parsed is None:
        return None, bridge_res, parse_err
    return parsed, bridge_res, ""


ALLOWED_INTERPRETATION_CATEGORIES = {
    "total_professional_experience",
    "technology_specific_experience",
    "production_experience",
    "lab_experience",
    "personal_information",
    "contact_information",
    "salary",
    "current_salary",
    "expected_salary",
    "notice_period",
    "employment_status",
    "interview_availability",
    "consent",
    "background_verification_consent",
    "data_processing_consent",
    "work_authorization",
    "relocation",
    "technical_screening",
    "custom_question",
}


def build_interpretation_prompt(
    question: NormalizedQuestion,
    profile_data: dict,
    facts_by_key: dict[str, dict] | None = None,
    request_id: str = "REQ-INTERP-001",
) -> tuple[str, set[str]]:
    """Phase 4 ChatGPT Optional Interpretation Protocol prompt (never fabricates facts)."""
    facts_by_key = facts_by_key or {}
    allowed_evidence_ids: set[str] = set()
    ev_lines: list[str] = []

    for fk, row in sorted(facts_by_key.items()):
        if fk == "default_tool_experience_years":
            continue
        if row.get("verified") and str(row.get("fact_value") or "").strip():
            ev_id = str(row.get("fact_id") or f"fact_{fk}")
            allowed_evidence_ids.add(ev_id)
            ev_lines.append(f"- [{ev_id}] {fk}: {row['fact_value']}")

    for sev in db.list_skill_evidence():
        if sev.get("evidence_status") == "verified" or sev.get("candidate_approved"):
            ev_id = str(sev["evidence_id"])
            allowed_evidence_ids.add(ev_id)
            yrs_info = sev["experience_years"] if sev.get("experience_years") is not None else "duration_unverified"
            ev_lines.append(f"- [{ev_id}] technology={sev['skill']} (type={sev['experience_level']}, years={yrs_info})")

    if not allowed_evidence_ids:
        allowed_evidence_ids.add("none")
        ev_lines.append("- [none] No verified candidate evidence supplied.")

    prompt = (
        f"[Request ID: {request_id}]\n"
        "You are an application-question interpretation assistant.\n\n"
        "You must not invent candidate experience, employers, skills, dates or certifications.\n\n"
        "Your task is to classify the employer's question, identify the likely technology or subject, "
        "identify the requested answer format, and map the question to existing candidate evidence.\n\n"
        "Do not calculate experience duration unless the supplied evidence explicitly supports it.\n\n"
        "If the question requests technology-specific experience and no technology-specific duration is provided, return UNRESOLVED.\n\n"
        "Supplied Candidate Evidence:\n"
        + "\n".join(ev_lines[:40])
        + "\n\nQuestion Metadata:\n"
        + json.dumps(
            {
                "question_text": question.question_text,
                "field_label": question.field_label,
                "control_type": question.field_type,
                "available_options": question.available_options,
                "nearby_context": question.nearby_context,
            },
            ensure_ascii=False,
        )
        + "\n\nReturn strict JSON with:\n"
        "- semantic_category\n"
        "- technology_detected\n"
        "- requested_information\n"
        "- answer_type\n"
        "- proposed_default_value\n"
        "- available_options\n"
        "- interpretation_confidence\n"
        "- candidate_evidence_ids\n"
        "- requires_manual_review\n"
        "- reason\n\n"
        "You are not authorized to fabricate candidate facts or directly control the browser."
    )
    return prompt, allowed_evidence_ids


def validate_interpretation_response(
    raw_payload: str,
    allowed_evidence_ids: set[str],
) -> tuple[dict | None, str]:
    """Validate ChatGPT's interpretation JSON and reject fabricated evidence IDs."""
    text = (raw_payload or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I | re.S).strip()
    try:
        data = json.loads(text)
    except Exception as exc:
        return None, f"Invalid interpretation JSON: {exc}"
    if not isinstance(data, dict):
        return None, "Interpretation response must be a JSON object"

    # Support both Phase 4 and Global-Experience-Default schema keys seamlessly
    if "technology_detected" in data and "technology" not in data:
        data["technology"] = data["technology_detected"]
    if "technology" in data and "technology_detected" not in data:
        data["technology_detected"] = data["technology"]
    if "answer_type" in data and "expected_answer_type" not in data:
        data["expected_answer_type"] = data["answer_type"]
    if "control_type" not in data and "answer_type" in data:
        data["control_type"] = data["answer_type"]

    required_keys = {
        "semantic_category",
        "requested_information",
        "interpretation_confidence",
    }
    missing = sorted(required_keys - set(data.keys()))
    if missing:
        return None, f"Missing interpretation keys: {missing}"

    cat = str(data.get("semantic_category") or "").strip()
    if cat not in ALLOWED_INTERPRETATION_CATEGORIES:
        return None, f"Unsupported semantic_category '{cat}'"

    ev_ids = data.get("candidate_evidence_ids") or []
    if not isinstance(ev_ids, list):
        return None, "candidate_evidence_ids must be a list"
    unknown_ev = [str(eid) for eid in ev_ids if str(eid) not in allowed_evidence_ids and str(eid) != "UNRESOLVED"]
    if unknown_ev:
        return None, f"Rejected fabricated/unknown candidate_evidence_ids: {unknown_ev}"

    # Backend enforces DEFAULT_EXPERIENCE_YEARS for duration questions and blocks non-duration blind defaults
    req_info = str(data.get("requested_information") or "").strip().lower()
    if cat in ("technology_specific_experience", "total_professional_experience") and "duration" in req_info:
        data.setdefault("proposed_default_value", "5")
    elif cat in ("production_experience", "lab_experience", "consent"):
        data["requires_manual_review"] = bool(data.get("requires_manual_review", False))

    return data, ""


async def interpret_question_with_chatgpt(
    context: BrowserContext | None,
    question: NormalizedQuestion,
    profile_data: dict,
    *,
    facts_by_key: dict[str, dict] | None = None,
    request_id: str = "REQ-INTERP-001",
    return_tab: Page | None = None,
    preferred: str = "chatgpt",
    timeout_sec: int = 35,
    transport_fn: Optional[Callable[..., object]] = None,
) -> tuple[dict | None, str]:
    prompt, allowed_ev = build_interpretation_prompt(
        question,
        profile_data,
        facts_by_key=facts_by_key,
        request_id=request_id,
    )
    sender = transport_fn or query_shared_ai
    bridge_res = await sender(
        context=context,
        prompt=prompt,
        request_id=request_id,
        single_line=False,
        preserve_raw=True,
        return_tab=return_tab,
        preferred=preferred,
        timeout_sec=timeout_sec,
        retries=0,
    )
    if not bridge_res.ok or not (bridge_res.raw_text or bridge_res.text):
        return None, bridge_res.error or "ChatGPT interpretation unavailable"
    return validate_interpretation_response(bridge_res.raw_text or bridge_res.text, allowed_ev)
