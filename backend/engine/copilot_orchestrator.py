"""Authoritative Copilot workflow orchestrator & standardized Extension <-> Backend contract."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal
import uuid

from pydantic import BaseModel, Field

from db import (
    get_copilot_session,
    list_user_candidate_facts,
    record_application_field_result,
    upsert_copilot_session,
)
from engine.ai_contract import extract_json_payload
from engine.ai_provider import get_ai_provider
from engine.answer_engine import PROFILE_PATH, SharedAnswerEngine
from engine.answer_validator import validate_answer
from engine.models import NormalizedQuestion
from engine.question_analyzer import classify_v2_analysis
from event_bus import ws_hub

WORKFLOW_STATES = (
    "IDLE",
    "PAGE_DETECTED",
    "EXTRACTING",
    "EXTRACTION_COMPLETED",
    "ANALYZING",
    "FACT_LOOKUP",
    "AI_PROCESSING",
    "ANSWER_VALIDATION",
    "ANSWER_READY",
    "INJECTING",
    "VERIFYING",
    "FIELD_COMPLETED",
    "NEEDS_REVIEW",
    "FAILED",
    "PAUSED",
    "APPLICATION_READY_FOR_REVIEW",
)


class ExtractedFieldSpec(BaseModel):
    field_id: str = Field(min_length=1)
    question: str = ""
    label: str = ""
    help_text: str = ""
    control_type: str = "TEXT_INPUT"
    input_type: str = "text"
    answer_type: str = "SHORT_TEXT"
    required: bool = False
    options: list[str] = Field(default_factory=list)
    constraints: dict[str, Any] = Field(default_factory=dict)
    current_value: str = ""


class PageAnalysisRequest(BaseModel):
    event_type: Literal["PAGE_ANALYSIS"] = "PAGE_ANALYSIS"
    request_id: str = Field(default_factory=lambda: f"req_{uuid.uuid4().hex[:10]}")
    session_id: str = Field(default_factory=lambda: f"sess_{uuid.uuid4().hex[:10]}")
    application_id: str = Field(default_factory=lambda: f"app_{uuid.uuid4().hex[:10]}")
    portal: str = "GENERIC"
    page_url: str = ""
    page_type: str = "APPLICATION_FORM"
    job_title: str = ""
    company: str = ""
    job_description: str = ""
    location: str = ""
    fields: list[ExtractedFieldSpec] = Field(default_factory=list)


class FieldExecutionResultEvent(BaseModel):
    event_type: Literal["FIELD_EXECUTION_RESULT"] = "FIELD_EXECUTION_RESULT"
    request_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    application_id: str = Field(min_length=1)
    field_id: str = Field(min_length=1)
    injection_status: Literal["SUCCESS", "FAILED", "SKIPPED"] = "SUCCESS"
    verification_status: Literal["VERIFIED", "FAILED", "NEEDS_REVIEW"] = "VERIFIED"
    actual_value: str = ""
    validation_errors: list[str] = Field(default_factory=list)


def _map_control_to_field_type(control_type: str, input_type: str) -> str:
    ct = (control_type or "").upper()
    it = (input_type or "").lower()
    if ct == "TEXTAREA" or it == "textarea":
        return "textarea"
    if ct == "RADIO_GROUP" or it == "radio":
        return "radio"
    if ct in ("CHECKBOX", "CHECKBOX_GROUP") or it == "checkbox":
        return "checkbox"
    if ct == "SELECT" or it == "select":
        return "select"
    if ct in ("CUSTOM_DROPDOWN", "AUTOCOMPLETE", "MULTI_SELECT"):
        return "combobox"
    if ct == "NUMBER_INPUT" or it == "number":
        return "number"
    if ct == "DATE_INPUT" or it == "date":
        return "date"
    if ct == "EMAIL_INPUT" or it == "email":
        return "email"
    if ct == "TEL_INPUT" or it == "tel":
        return "tel"
    return "text"


class CopilotOrchestrator:
    """Single authoritative backend workflow for Extension + Copilot + Dashboard."""

    @classmethod
    async def analyze_page(
        cls,
        req: PageAnalysisRequest,
        *,
        user_id: str,
        ai_provider=None,
    ) -> dict[str, Any]:
        # 1. Record EXTRACTION_COMPLETED -> ANALYZING
        upsert_copilot_session(
            session_id=req.session_id,
            user_id=user_id,
            application_id=req.application_id,
            portal=req.portal,
            page_url=req.page_url,
            job_title=req.job_title,
            company=req.company,
            workflow_state="ANALYZING",
            fields_json=json.dumps([f.model_dump() for f in req.fields]),
        )
        await ws_hub.broadcast("copilot_event", {
            "event_type": "PAGE_ANALYSIS_STARTED",
            "user_id": user_id,
            "session_id": req.session_id,
            "application_id": req.application_id,
            "request_id": req.request_id,
            "workflow_state": "ANALYZING",
            "field_count": len(req.fields),
        })

        # 2. Scope candidate facts to authenticated user_id
        user_facts = list_user_candidate_facts(user_id)
        facts_by_key = {f["fact_key"].split(":", 1)[-1]: f for f in user_facts}
        profile_override = {"personal": {k: v["fact_value"] for k, v in facts_by_key.items()}} if user_id != "user_owner" else None
        engine = SharedAnswerEngine(PROFILE_PATH if user_id == "user_owner" else Path("__nonexistent__"))

        decisions_out: list[dict[str, Any]] = []
        unresolved_specs: list[tuple[ExtractedFieldSpec, NormalizedQuestion, dict[str, Any]]] = []

        for f in req.fields:
            ftype = _map_control_to_field_type(f.control_type, f.input_type)
            norm_q = NormalizedQuestion(
                platform=req.portal.lower(),
                company=req.company,
                job_title=req.job_title,
                job_description=req.job_description,
                question_id=f.field_id,
                question_text=f.question or f.label,
                field_label=f.label or f.question,
                field_type=ftype,
                available_options=f.options,
                required=f.required,
                current_value=f.current_value,
                selector_metadata={
                    "max_length": f.constraints.get("max_length") or f.constraints.get("max"),
                    "numeric_only": bool(f.constraints.get("numeric_only")),
                    "job_location": req.location,
                },
                request_id=req.request_id,
            )
            analysis = classify_v2_analysis(norm_q)
            if user_id == "user_owner":
                dec = await engine.decide(norm_q, context=None, use_ai=False)
            else:
                # Non-owner tenant: strictly resolve ONLY against that user's own scoped facts (never owner's profile_data.json!)
                from engine.question_matcher import hybrid_match
                m = hybrid_match(norm_q, facts_by_key=facts_by_key, qa_rows=[], profile=profile_override or {})
                from engine.models import AnswerDecision
                dec = AnswerDecision(
                    question_id=f.field_id,
                    question_text=norm_q.question_text,
                    answer=m.answer if m.matched else "",
                    category=analysis["intent"],
                    source="user_scoped_facts" if m.matched else "review",
                    confidence=m.confidence,
                    unresolved=not m.matched,
                    canonical_fact_key=m.canonical_fact_key,
                    validation_note="" if m.matched else m.reason,
                )

            if not dec.unresolved and dec.answer:
                ok_v, clean_v, note_v = validate_answer(norm_q, dec.answer)
                decisions_out.append({
                    "request_id": req.request_id,
                    "session_id": req.session_id,
                    "application_id": req.application_id,
                    "field_id": f.field_id,
                    "status": "ANSWER_READY" if ok_v else "NEEDS_REVIEW",
                    "intent": analysis["intent"],
                    "candidate_fact_key": getattr(dec, "canonical_fact_key", ""),
                    "answer_type": f.answer_type,
                    "answer_value": clean_v if ok_v else dec.answer,
                    "formatted_answer": clean_v if ok_v else dec.answer,
                    "confidence": dec.confidence,
                    "source": dec.source,
                    "validation": {"valid": ok_v, "errors": [] if ok_v else [note_v]},
                    "browser_action": {"action": "FILL" if ok_v else "REVIEW", "requires_review": not ok_v},
                })
            else:
                unresolved_specs.append((f, norm_q, analysis))

        # 3. Call server-side AIProvider ONLY for unresolved fields (if configured)
        if unresolved_specs:
            provider = ai_provider or get_ai_provider(preferred="auto")
            ai_prompt = (
                f"Request ID: {req.request_id}\n"
                f"Portal: {req.portal} | Role: {req.job_title} @ {req.company}\n"
                f"Fields to answer (return JSON object with 'results': [{{field_id, answer_value, confidence, requires_review, reason}}]):\n"
                + json.dumps(
                    [
                        {
                            "field_id": f.field_id,
                            "question": f.question or f.label,
                            "control_type": f.control_type,
                            "options": f.options,
                            "constraints": f.constraints,
                        }
                        for f, _, _ in unresolved_specs
                    ],
                    ensure_ascii=False,
                )
            )
            ai_res = await provider.generate_structured(prompt=ai_prompt, request_id=req.request_id)
            by_fid: dict[str, dict[str, Any]] = {}
            if ai_res.ok and isinstance(ai_res.parsed_json, dict):
                for item in ai_res.parsed_json.get("results") or []:
                    if isinstance(item, dict) and item.get("field_id"):
                        by_fid[str(item["field_id"])] = item

            for f, norm_q, analysis in unresolved_specs:
                ai_item = by_fid.get(f.field_id)
                if ai_item and str(ai_item.get("answer_value") or "").strip() and not ai_item.get("requires_review"):
                    raw_val = str(ai_item["answer_value"]).strip()
                    ok_v, clean_v, note_v = validate_answer(norm_q, raw_val)
                    decisions_out.append({
                        "request_id": req.request_id,
                        "session_id": req.session_id,
                        "application_id": req.application_id,
                        "field_id": f.field_id,
                        "status": "ANSWER_READY" if ok_v else "NEEDS_REVIEW",
                        "intent": analysis["intent"],
                        "candidate_fact_key": "",
                        "answer_type": f.answer_type,
                        "answer_value": clean_v if ok_v else raw_val,
                        "formatted_answer": clean_v if ok_v else raw_val,
                        "confidence": float(ai_item.get("confidence", 0.85)),
                        "source": f"ai:{ai_res.provider}",
                        "validation": {"valid": ok_v, "errors": [] if ok_v else [note_v]},
                        "browser_action": {"action": "FILL" if ok_v else "REVIEW", "requires_review": not ok_v},
                    })
                else:
                    decisions_out.append({
                        "request_id": req.request_id,
                        "session_id": req.session_id,
                        "application_id": req.application_id,
                        "field_id": f.field_id,
                        "status": "NEEDS_REVIEW",
                        "intent": analysis["intent"],
                        "candidate_fact_key": "",
                        "answer_type": f.answer_type,
                        "answer_value": "",
                        "formatted_answer": "",
                        "confidence": 0.0,
                        "source": "unresolved",
                        "validation": {"valid": False, "errors": [ai_res.error or "Needs candidate review"]},
                        "browser_action": {"action": "REVIEW", "requires_review": True},
                    })

        ready_count = sum(1 for d in decisions_out if d["status"] == "ANSWER_READY")
        next_state = "ANSWER_READY" if ready_count > 0 else "NEEDS_REVIEW"
        upsert_copilot_session(
            session_id=req.session_id,
            user_id=user_id,
            application_id=req.application_id,
            portal=req.portal,
            page_url=req.page_url,
            job_title=req.job_title,
            company=req.company,
            workflow_state=next_state,
            fields_json=json.dumps([f.model_dump() for f in req.fields]),
            decisions_json=json.dumps(decisions_out),
        )
        await ws_hub.broadcast("copilot_event", {
            "event_type": "ANSWERS_RESOLVED",
            "user_id": user_id,
            "session_id": req.session_id,
            "application_id": req.application_id,
            "request_id": req.request_id,
            "workflow_state": next_state,
            "ready_count": ready_count,
            "total_fields": len(decisions_out),
        })
        return {
            "request_id": req.request_id,
            "session_id": req.session_id,
            "application_id": req.application_id,
            "workflow_state": next_state,
            "decisions": decisions_out,
        }

    @classmethod
    async def record_execution_result(
        cls,
        ev: FieldExecutionResultEvent,
        *,
        user_id: str,
    ) -> dict[str, Any]:
        sess = get_copilot_session(ev.session_id, user_id=user_id)
        if not sess:
            return {"accepted": False, "error": "Copilot session not found or unauthorized"}

        existing_results = json.loads(sess.get("execution_results_json") or "{}")
        dedup_key = f"{ev.request_id}:{ev.field_id}"
        if dedup_key in existing_results:
            return {"accepted": True, "duplicate": True, "workflow_state": sess["workflow_state"]}

        existing_results[dedup_key] = ev.model_dump()
        decisions = json.loads(sess.get("decisions_json") or "[]")
        total_expected = len(decisions)
        verified_count = sum(1 for r in existing_results.values() if r.get("verification_status") == "VERIFIED")
        failed_count = sum(1 for r in existing_results.values() if r.get("verification_status") == "FAILED")

        if failed_count > 0:
            new_state = "NEEDS_REVIEW"
        elif total_expected > 0 and verified_count >= total_expected:
            new_state = "APPLICATION_READY_FOR_REVIEW"
        else:
            new_state = "FIELD_COMPLETED" if ev.verification_status == "VERIFIED" else "NEEDS_REVIEW"

        upsert_copilot_session(
            session_id=ev.session_id,
            user_id=user_id,
            application_id=ev.application_id,
            portal=sess.get("portal", "generic"),
            page_url=sess.get("page_url", ""),
            job_title=sess.get("job_title", ""),
            company=sess.get("company", ""),
            workflow_state=new_state,
            fields_json=sess.get("fields_json", "[]"),
            decisions_json=sess.get("decisions_json", "[]"),
            execution_results_json=json.dumps(existing_results),
        )
        record_application_field_result(
            original_question=ev.field_id,
            answer_value=ev.actual_value,
            dom_readback_value=ev.actual_value,
            verification_status=ev.verification_status.lower(),
            portal=sess.get("portal", ""),
            company=sess.get("company", ""),
            job_title=sess.get("job_title", ""),
            job_url=sess.get("page_url", ""),
            question_id=ev.field_id,
            request_id=ev.request_id,
        )
        await ws_hub.broadcast("copilot_event", {
            "event_type": "FIELD_EXECUTION_RESULT",
            "user_id": user_id,
            "session_id": ev.session_id,
            "application_id": ev.application_id,
            "request_id": ev.request_id,
            "field_id": ev.field_id,
            "verification_status": ev.verification_status,
            "actual_value": ev.actual_value,
            "workflow_state": new_state,
        })
        return {
            "accepted": True,
            "duplicate": False,
            "workflow_state": new_state,
            "verified_count": verified_count,
            "failed_count": failed_count,
        }
