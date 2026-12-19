"""Unified Copilot & Tenant-Isolated User API routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth import get_current_user, get_optional_user
from db import (
    get_copilot_session,
    list_user_applied_jobs,
    list_user_candidate_facts,
    list_user_copilot_sessions,
    upsert_copilot_session,
    upsert_user_candidate_fact,
)
from engine.copilot_orchestrator import (
    CopilotOrchestrator,
    FieldExecutionResultEvent,
    PageAnalysisRequest,
)

router = APIRouter(tags=["copilot"])


class UserFactRequest(BaseModel):
    fact_key: str
    fact_value: str
    category: str = "personal"


@router.post("/api/v1/copilot/analyze")
async def api_copilot_analyze(req: PageAnalysisRequest, user=Depends(get_optional_user)):
    return await CopilotOrchestrator.analyze_page(req, user_id=user["user_id"])


@router.post("/api/v1/copilot/execution-result")
async def api_copilot_execution_result(ev: FieldExecutionResultEvent, user=Depends(get_optional_user)):
    res = await CopilotOrchestrator.record_execution_result(ev, user_id=user["user_id"])
    if not res.get("accepted"):
        raise HTTPException(status_code=404, detail=res.get("error", "Session not found"))
    return res


@router.get("/api/v1/copilot/sessions")
def api_list_copilot_sessions(user=Depends(get_optional_user)):
    return {"sessions": list_user_copilot_sessions(user["user_id"])}


@router.get("/api/v1/copilot/sessions/{session_id}")
def api_get_copilot_session(session_id: str, user=Depends(get_optional_user)):
    sess = get_copilot_session(session_id, user_id=user["user_id"])
    if not sess:
        raise HTTPException(status_code=404, detail="Copilot session not found")
    return sess


@router.post("/api/v1/copilot/sessions/{session_id}/pause")
def api_pause_copilot_session(session_id: str, user=Depends(get_optional_user)):
    sess = get_copilot_session(session_id, user_id=user["user_id"])
    if not sess:
        raise HTTPException(status_code=404, detail="Copilot session not found")
    return upsert_copilot_session(
        session_id=session_id,
        user_id=user["user_id"],
        application_id=sess["application_id"],
        portal=sess["portal"],
        page_url=sess["page_url"],
        job_title=sess["job_title"],
        company=sess["company"],
        workflow_state="PAUSED",
        fields_json=sess.get("fields_json", "[]"),
        decisions_json=sess.get("decisions_json", "[]"),
        execution_results_json=sess.get("execution_results_json", "{}"),
    )


@router.post("/api/v1/copilot/sessions/{session_id}/resume")
def api_resume_copilot_session(session_id: str, user=Depends(get_optional_user)):
    sess = get_copilot_session(session_id, user_id=user["user_id"])
    if not sess:
        raise HTTPException(status_code=404, detail="Copilot session not found")
    return upsert_copilot_session(
        session_id=session_id,
        user_id=user["user_id"],
        application_id=sess["application_id"],
        portal=sess["portal"],
        page_url=sess["page_url"],
        job_title=sess["job_title"],
        company=sess["company"],
        workflow_state="ANSWER_READY",
        fields_json=sess.get("fields_json", "[]"),
        decisions_json=sess.get("decisions_json", "[]"),
        execution_results_json=sess.get("execution_results_json", "{}"),
    )


@router.get("/api/v1/user/facts")
def api_get_user_facts(user=Depends(get_current_user)):
    return {"user_id": user["user_id"], "facts": list_user_candidate_facts(user["user_id"])}


@router.post("/api/v1/user/facts")
def api_upsert_user_fact(req: UserFactRequest, user=Depends(get_current_user)):
    return upsert_user_candidate_fact(
        user["user_id"],
        fact_key=req.fact_key,
        fact_value=req.fact_value,
        category=req.category,
    )


@router.get("/api/v1/user/applications")
def api_get_user_applications(user=Depends(get_current_user)):
    return {"user_id": user["user_id"], "items": list_user_applied_jobs(user["user_id"])}
