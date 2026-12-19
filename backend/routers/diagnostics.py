from typing import Any, Optional
import uuid

from fastapi import APIRouter
from pydantic import BaseModel, Field

import ai_chat_bridge
from db import (
    DB_PATH,
    clear_diagnostic_events,
    get_diagnostic_overview,
    get_diagnostic_run_timeline,
    list_diagnostic_events,
    list_diagnostic_runs,
    list_qa,
    list_snapshot_diagnostics,
    record_diagnostic_event,
    record_snapshot_diagnostic,
)
from event_bus import ws_hub
from routers.dashboard import _probe_cdp_tabs
from workday_portal import PORTAL_STATE

router = APIRouter(prefix="/diagnostics", tags=["diagnostics"])


class DiagnosticEventCreate(BaseModel):
    event_id: str = ""
    correlation_id: str = ""
    application_run_id: str = ""
    request_id: str = ""
    snapshot_id: str = ""
    level: str = "INFO"
    component: str = "extension"
    feature: str = "snapshot"
    event_name: str
    portal: str = ""
    company: str = ""
    job_title: str = ""
    tab_id: str = ""
    tab_url: str = ""
    question_id: str = ""
    field_id: str = ""
    step: str = ""
    status: str = ""
    error_code: str = ""
    message: str = ""
    technical_details: str = ""
    expected_value_safe: str = ""
    actual_value_safe: str = ""
    recovery_action: str = ""
    recovery_result: str = ""
    user_action_required: str = ""
    snapshot_metrics: Optional[dict[str, Any]] = Field(default=None)


def _compute_component_health() -> list[dict[str, Any]]:
    cdp = _probe_cdp_tabs()
    bridge = dict(ai_chat_bridge.BRIDGE_STATE)
    recent_ext = list_diagnostic_events(component="extension", limit=10)
    recent_cs = [e for e in recent_ext if "snapshot" in (e.get("feature") or "").lower() or "content" in (e.get("event_name") or "").lower()]
    ext_connected = len(recent_ext) > 0
    cs_ok = any((e.get("status") or "").upper() in ("OK", "PASSED", "CAPTURED", "SAVED") for e in recent_cs[:3])
    cs_err = any((e.get("level") or "").upper() in ("ERROR", "CRITICAL") for e in recent_cs[:2])

    try:
        qa_count = len(list_qa(limit=5))
        kb_status = "Connected" if qa_count >= 0 else "Disconnected"
    except Exception:
        qa_count = 0
        kb_status = "Disconnected"

    bridge_st = str(bridge.get("status") or "Unknown")
    if bridge_st == "Connected":
        bridge_health = "Connected"
    elif bridge_st in ("Error", "Degraded"):
        bridge_health = "Degraded"
    elif cdp.get("ai_tab_ready"):
        bridge_health = "Connected"
    elif cdp.get("connected"):
        bridge_health = "Disconnected"
    else:
        bridge_health = "Unknown"

    return [
        {"name": "Frontend", "status": "Connected" if ws_hub.client_count >= 0 else "Unknown", "detail": f"WebSocket clients: {ws_hub.client_count}"},
        {"name": "FastAPI Backend", "status": "Connected", "detail": "Listening on 127.0.0.1:8765"},
        {"name": "SQLite", "status": "Connected" if DB_PATH.exists() else "Disconnected", "detail": str(DB_PATH.name)},
        {"name": "Chrome Extension", "status": "Connected" if ext_connected else "Not tested", "detail": f"{len(recent_ext)} recent telemetry event(s)"},
        {
            "name": "Content Script",
            "status": "Degraded" if cs_err else ("Connected" if cs_ok else "Not tested"),
            "detail": recent_cs[0].get("message", "")[:80] if recent_cs else "No recent handshake recorded",
        },
        {
            "name": "Playwright CDP",
            "status": "Connected" if cdp.get("connected") else "Disconnected",
            "detail": f"{cdp.get('tab_count', 0)} HTTP tab(s) on :9222" if cdp.get("connected") else (cdp.get("error") or "Port 9222 unreachable"),
        },
        {"name": "ChatGPT Bridge", "status": bridge_health, "detail": bridge.get("last_error") or bridge.get("active_url") or bridge_st},
        {"name": "Shared Answer Engine", "status": "Connected", "detail": f"Active step: {PORTAL_STATE.get('step', 'IDLE')}"},
        {"name": "Knowledge Bank", "status": kb_status, "detail": "SQLite qa_bank & candidate_facts ready"},
    ]


@router.get("/overview")
def diagnostics_overview():
    summary = get_diagnostic_overview()
    portal_ver = int(PORTAL_STATE.get("fields_verified") or 0)
    portal_rev = int(PORTAL_STATE.get("fields_requiring_review") or 0)
    summary["fields_verified"] = portal_ver if portal_ver > 0 else int(summary.get("success_count") or 0)
    summary["fields_requiring_review"] = portal_rev if portal_rev > 0 else int(summary.get("warning_count") or 0)
    summary["fields_detected"] = int(PORTAL_STATE.get("questions_detected") or 0)
    summary["fields_filled"] = int(PORTAL_STATE.get("fields_filled") or 0)
    summary["application_submitted"] = bool(PORTAL_STATE.get("step") == "APPLIED")
    return {
        "summary": summary,
        "component_health": _compute_component_health(),
        "portal_state": dict(PORTAL_STATE),
    }


@router.get("/runs")
def diagnostics_runs(limit: int = 30):
    return {"items": list_diagnostic_runs(limit=limit)}


@router.get("/runs/{run_id}")
def diagnostics_run_detail(run_id: str):
    return {
        "application_run_id": run_id,
        "timeline": get_diagnostic_run_timeline(run_id),
    }


@router.get("/events")
def diagnostics_events(
    level: str = "",
    component: str = "",
    portal: str = "",
    application_run_id: str = "",
    error_code: str = "",
    search: str = "",
    date_from: str = "",
    date_to: str = "",
    limit: int = 120,
    offset: int = 0,
):
    items = list_diagnostic_events(
        level=level,
        component=component,
        portal=portal,
        application_run_id=application_run_id,
        error_code=error_code,
        search=search,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
    )
    return {"items": items, "count": len(items)}


@router.post("/events")
async def diagnostics_ingest_event(req: DiagnosticEventCreate):
    run_id = req.application_run_id or str(PORTAL_STATE.get("application_run_id") or "")
    corr_id = req.correlation_id or f"corr_{uuid.uuid4().hex[:10]}"
    evt = record_diagnostic_event(
        req.event_name,
        req.message,
        event_id=req.event_id,
        correlation_id=corr_id,
        application_run_id=run_id,
        request_id=req.request_id,
        snapshot_id=req.snapshot_id,
        level=req.level,
        component=req.component,
        feature=req.feature,
        portal=req.portal,
        company=req.company,
        job_title=req.job_title,
        tab_id=req.tab_id,
        tab_url=req.tab_url,
        question_id=req.question_id,
        field_id=req.field_id,
        step=req.step,
        status=req.status,
        error_code=req.error_code,
        technical_details=req.technical_details,
        expected_value_safe=req.expected_value_safe,
        actual_value_safe=req.actual_value_safe,
        recovery_action=req.recovery_action,
        recovery_result=req.recovery_result,
        user_action_required=req.user_action_required,
    )
    if req.snapshot_id and req.snapshot_metrics is not None:
        record_snapshot_diagnostic(
            {
                "snapshot_id": req.snapshot_id,
                "application_run_id": run_id,
                "correlation_id": corr_id,
                "target_tab_id": req.tab_id,
                "target_tab_url": req.tab_url,
                "portal": req.portal,
                "content_script_status": req.snapshot_metrics.get("content_script_status", req.status),
                "capture_duration_ms": req.snapshot_metrics.get("capture_duration_ms", 0.0),
                "questions_detected": req.snapshot_metrics.get("questions_detected", 0),
                "answered_questions": req.snapshot_metrics.get("answered_questions", 0),
                "unanswered_questions": req.snapshot_metrics.get("unanswered_questions", 0),
                "records_saved": req.snapshot_metrics.get("records_saved", 0),
                "duplicates_skipped": req.snapshot_metrics.get("duplicates_skipped", 0),
                "protected_records": req.snapshot_metrics.get("protected_records", 0),
                "failed_records": req.snapshot_metrics.get("failed_records", 0),
                "status": req.status,
                "error_code": req.error_code,
                "summary": req.snapshot_metrics,
            }
        )
    await ws_hub.broadcast("diagnostic_event", {"event_item": evt, "message": evt.get("message", "")})
    return {"status": "ok", "event": evt}


@router.get("/snapshots")
def diagnostics_snapshots(limit: int = 30):
    return {"items": list_snapshot_diagnostics(limit=limit)}


@router.get("/export")
def diagnostics_export(limit: int = 200):
    return {
        "overview": diagnostics_overview(),
        "runs": list_diagnostic_runs(limit=30),
        "snapshots": list_snapshot_diagnostics(limit=30),
        "events": list_diagnostic_events(limit=limit),
    }


@router.delete("/events")
async def diagnostics_clear():
    res = clear_diagnostic_events()
    await ws_hub.broadcast("diagnostics_cleared", res)
    return {"status": "cleared", **res}
