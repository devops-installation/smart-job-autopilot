import asyncio
import csv
import io
import json
import sqlite3
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from pathlib import Path
from fastapi import FastAPI, BackgroundTasks, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from playwright.async_api import async_playwright
from pydantic import BaseModel
import naukri_worker
from ai_chat_bridge import BRIDGE_STATE, get_chatgpt_bridge_status
from chat_turn_engine import save_debug_capture
from db import (
    DB_PATH,
    delete_qa,
    get_portal_recipe,
    get_runtime_profile_data,
    init_db,
    list_portal_recipes,
    list_qa,
    log_job,
    save_portal_recipe,
    save_qa,
    seed_relational_career_records,
    sync_candidate_facts_from_profile,
)
from event_bus import ws_hub
from portal_adapters import run_portal_filters_over_cdp
from routers import applications, dashboard, diagnostics, knowledge
from engine.answer_engine import resolve_structured_batch, resolve_structured_field
from workday_handler import PROFILE_PATH, process_portal_form
from workday_portal import (
    PORTAL_STATE,
    fill_workday_or_portal_page,
    log_workday_submission,
    run_portal_autofill,
)

app = FastAPI(title="Smart Job Autopilot Engine")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
from routers import auth as auth_router
from routers import candidates as candidates_router
from routers import candidates_ext as candidates_ext_router
from routers import copilot as copilot_router
from routers import extension as extension_router
from routers import trial as trial_router

app.include_router(dashboard.router)
app.include_router(applications.router)
app.include_router(knowledge.router)
app.include_router(diagnostics.router)
app.include_router(auth_router.router)
app.include_router(candidates_ext_router.router)
app.include_router(candidates_router.router)
app.include_router(copilot_router.router)
app.include_router(extension_router.router)
app.include_router(trial_router.router)


@app.websocket("/ws/dashboard")
async def dashboard_websocket(ws: WebSocket):
    await ws_hub.connect(ws)
    try:
        await ws.send_json({
            "event": "connected",
            "portal_state": PORTAL_STATE,
            "naukri_state": naukri_worker.WORKER_STATE,
        })
        while True:
            msg = await ws.receive_text()
            if msg == "ping":
                await ws.send_json({"event": "pong"})
    except WebSocketDisconnect:
        ws_hub.disconnect(ws)
    except Exception:
        ws_hub.disconnect(ws)


@app.on_event("startup")
def startup():
    init_db()
    seed_relational_career_records()


class BatchRequest(BaseModel):
    keywords: str = "Cloud Engineer, DevOps Engineer, AWS, Azure, GCP, Kubernetes, SRE"
    experience: str = "6"
    locations: str = "Mumbai, Navi Mumbai, Thane, Pune, Remote"
    freshness: str = "1"
    work_mode: str = "Hybrid"
    max_jobs: int = 2
    semi_auto: bool = True
    target_keywords: str = ""
    excluded_keywords: str = ""


class PortalFillRequest(BaseModel):
    url: str = ""
    job_title: str = ""
    company: str = ""
    jd_text: str = ""
    ai_provider: str = "chatgpt"
    fields: list[dict] = []


class MarkAppliedRequest(BaseModel):
    company: str
    job_title: str
    location: str = "Remote / Hybrid"
    job_url: str
    platform: str = "Company Portal"
    notes: str = "Filled via Smart Job Autopilot Extension."


class WorkdayStepRequest(BaseModel):
    url: str = ""
    portal_hint: str = ""
    auto_click_next: bool = False
    semi_auto: bool = True
    use_chatgpt_fallback: bool = True
    preferred_ai: str = "chatgpt"


class PortalFilterRequest(BaseModel):
    url: str = ""
    portal: str = ""
    keywords: str = "Cloud Engineer, DevOps Engineer, AWS, Azure, GCP, Kubernetes, SRE"
    locations: str = "Mumbai, Navi Mumbai, Thane, Pune, Remote"
    experience: str = "6"
    freshness: str = "1"
    work_mode: str = "Hybrid"
    target_keywords: str = ""
    excluded_keywords: str = ""


class DebugCaptureRequest(BaseModel):
    url: str = ""
    extension_capture: dict | None = None


class TrustedFillItem(BaseModel):
    uid: str
    value: str = ""
    is_combobox: bool = False


class TrustedFillRequest(BaseModel):
    url: str = ""
    fills: list[TrustedFillItem] = []


class PortalRecipeRequest(BaseModel):
    portal: str
    field_type: str = "text"
    winning_step: int


class WorkdayLogRequest(BaseModel):
    company: str
    job_title: str
    location: str = "Remote / Hybrid"
    job_url: str
    resume_used: str = "Shubham_Phanse_DevOps_Resume.pdf"


class QACreateRequest(BaseModel):
    question: str
    answer: str
    category: str = "custom_screening"
    canonical_question: str = ""
    canonical_fact_key: str = ""
    keywords: list[str] = []
    alternative_phrasings: list[str] = []
    expected_answer_type: str = "text"
    verification_status: str = "verified"
    confidence: float = 1.0


@app.get("/ai/chatgpt/status")
async def chatgpt_bridge_status():
    try:
        async with async_playwright() as pw:
            from routers.dashboard import get_cdp_endpoint
            cdp_info = get_cdp_endpoint()
            if not cdp_info.get("connected") or not cdp_info.get("ws_url"):
                raise RuntimeError(cdp_info.get("error", "CDP unavailable"))
            browser = await pw.chromium.connect_over_cdp(cdp_info["ws_url"], timeout=3000)
            ctx = browser.contexts[0] if browser.contexts else None
            return await get_chatgpt_bridge_status(ctx)
    except Exception as exc:
        return {**BRIDGE_STATE, "status": "Disconnected", "last_error": f"CDP unavailable: {exc}"}


@app.get("/status")
def get_status():
    nk = naukri_worker.WORKER_STATE
    if nk["running"]:
        return {
            **PORTAL_STATE,
            **nk,
            "ai_bridge": dict(BRIDGE_STATE),
            "company": nk.get("current_company", ""),
            "location": nk.get("current_location", ""),
            "current_question": nk.get("last_question", ""),
            "generated_answer": nk.get("last_ai_answer", ""),
            "execution_status": nk.get("step", "IDLE"),
        }
    if PORTAL_STATE.get("active"):
        return {
            **nk,
            **PORTAL_STATE,
            "ai_bridge": dict(BRIDGE_STATE),
            "current_company": PORTAL_STATE.get("company", ""),
            "current_location": PORTAL_STATE.get("location", ""),
            "last_question": PORTAL_STATE.get("current_question", ""),
            "last_ai_answer": PORTAL_STATE.get("generated_answer", ""),
        }
    return {**PORTAL_STATE, **nk, "ai_bridge": dict(BRIDGE_STATE)}


@app.get("/profile")
def get_profile():
    return get_runtime_profile_data(PROFILE_PATH)


@app.post("/profile")
def update_profile(updated: dict):
    PROFILE_PATH.write_text(json.dumps(updated, indent=2), encoding="utf-8")
    sync_res = sync_candidate_facts_from_profile(
        updated,
        profile_path=PROFILE_PATH,
        source="profile_editor",
        resolve_conflicts=True,
    )
    return {"status": "saved", **sync_res}


@app.get("/qa")
def get_qa_bank(limit: int = 100, search: str = "", category: str = "", answer_source: str = ""):
    return {"items": list_qa(limit=limit, search=search, category=category, answer_source=answer_source)}


@app.post("/qa")
async def upsert_qa_item(req: QACreateRequest):
    save_qa(
        req.question,
        req.answer,
        source="user_approved",
        category=req.category,
        answer_source="user_approved",
        verification_status=req.verification_status or "verified",
        canonical_question=req.canonical_question,
        canonical_fact_key=req.canonical_fact_key,
        keywords=req.keywords,
        alternative_phrasings=req.alternative_phrasings,
        expected_answer_type=req.expected_answer_type,
        confidence=req.confidence,
    )
    await ws_hub.broadcast("qa_created", {"question": req.question, "category": req.category})
    return {"status": "saved"}


@app.delete("/qa/{qa_id}")
def remove_qa_item(qa_id: int):
    deleted = delete_qa(qa_id)
    return {"status": "deleted" if deleted else "not_found"}


@app.post("/start-naukri")
async def start_naukri(req: BatchRequest, bg: BackgroundTasks):
    if naukri_worker.WORKER_STATE["running"]:
        return {"status": "already_running"}
    PORTAL_STATE["active"] = False
    bg.add_task(naukri_worker.run_batch, req.model_dump())
    return {"status": "started", "batch": req.model_dump()}


@app.post("/stop-naukri")
async def stop_naukri():
    naukri_worker.STOP_FLAG = True
    naukri_worker.SKIP_NEXT_FLAG = True
    return {"status": "stopping"}


@app.post("/naukri/skip-next")
async def skip_next_naukri():
    naukri_worker.SKIP_NEXT_FLAG = True
    return {"status": "skipping_to_next"}


@app.post("/fill-portal")
async def fill_portal(req: PortalFillRequest):
    return await process_portal_form(req.model_dump())


@app.post("/mark-applied")
def mark_applied(req: MarkAppliedRequest):
    log_job(
        title=req.job_title,
        company=req.company,
        location=req.location,
        url=req.job_url,
        status="APPLIED",
        qa_pairs=[{"q": "Portal", "a": req.notes}],
        sync_sheet=True,
    )
    return {"status": "logged"}


@app.post("/portal/apply-filters")
async def portal_apply_filters(req: PortalFilterRequest):
    return await run_portal_filters_over_cdp(
        url=req.url,
        portal=req.portal,
        prefs=req.model_dump(),
    )


def find_page_by_url(context, url: str = ""):
    pages = [pg for pg in context.pages if not pg.is_closed() and (pg.url or "").startswith("http")]
    clean_target = (url or "").split("#")[0].strip()
    if clean_target:
        for pg in pages:
            if (pg.url or "").split("#")[0] == clean_target:
                return pg
        for pg in pages:
            if clean_target in (pg.url or ""):
                return pg
        base_path = clean_target.split("?")[0]
        if base_path:
            for pg in pages:
                if base_path in (pg.url or ""):
                    return pg
    for pg in pages:
        u = pg.url or ""
        if "chatgpt.com" not in u and "gemini.google.com" not in u:
            return pg
    return pages[0] if pages else None


async def _find_uid_locator(page, uid: str):
    sel = f"[data-sja-uid='{uid}']"
    loc = page.locator(sel).first
    try:
        if await loc.count() > 0:
            return loc
    except Exception:
        pass
    for fr in page.frames:
        if fr == page.main_frame or fr.is_detached():
            continue
        try:
            floc = fr.locator(sel).first
            if await floc.count() > 0:
                return floc
        except Exception:
            continue
    return None


@app.post("/fill-trusted")
async def fill_trusted(req: TrustedFillRequest):
    results = []
    try:
        async with async_playwright() as pw:
            from routers.dashboard import get_cdp_endpoint
            cdp_info = get_cdp_endpoint()
            if not cdp_info.get("connected") or not cdp_info.get("ws_url"):
                raise RuntimeError(cdp_info.get("error", "CDP unavailable"))
            browser = await pw.chromium.connect_over_cdp(cdp_info["ws_url"], timeout=10000)
            context = browser.contexts[0]
            page = find_page_by_url(context, req.url)
            if page is None:
                return {"status": "error", "message": "Target tab not found", "results": []}
            for item in req.fills:
                loc = await _find_uid_locator(page, item.uid)
                if loc is None:
                    results.append({"uid": item.uid, "ok": False, "value": "", "error": "Element not found"})
                    continue
                try:
                    await loc.scroll_into_view_if_needed(timeout=3000)
                    await loc.click(timeout=3000)
                    await loc.press("Control+A")
                    await loc.press("Backspace")
                    val_str = str(item.value or "")
                    if val_str:
                        await loc.press_sequentially(val_str, delay=25)
                    if item.is_combobox and val_str:
                        await asyncio.sleep(0.25)
                        clicked_opt = False
                        opts = page.locator("[role='option']")
                        cnt = await opts.count()
                        val_low = val_str.strip().lower()
                        for i in range(min(cnt, 20)):
                            opt_txt = ((await opts.nth(i).inner_text()) or "").strip().lower()
                            if opt_txt == val_low or val_low in opt_txt:
                                await opts.nth(i).click(timeout=2000)
                                clicked_opt = True
                                break
                        if not clicked_opt:
                            await loc.press("Tab")
                    else:
                        await loc.press("Tab")
                    await asyncio.sleep(0.15)
                    readback = ""
                    try:
                        readback = (await loc.input_value()).strip()
                    except Exception:
                        readback = ((await loc.inner_text()) or "").strip()
                    results.append({"uid": item.uid, "ok": True, "value": readback})
                except Exception as exc:
                    results.append({"uid": item.uid, "ok": False, "value": "", "error": str(exc)})
        return {"status": "ok", "results": results}
    except Exception as exc:
        return {"status": "error", "message": str(exc), "results": results}


@app.get("/portal-recipes")
def api_get_portal_recipes(portal: str = "", field_type: str = ""):
    if portal and field_type:
        step = get_portal_recipe(portal, field_type)
        return {"portal": portal, "field_type": field_type, "winning_step": step}
    return {"items": list_portal_recipes(portal)}


@app.post("/portal-recipes")
def api_save_portal_recipe(req: PortalRecipeRequest):
    save_portal_recipe(req.portal, req.field_type, req.winning_step)
    return {"status": "saved", "portal": req.portal, "field_type": req.field_type, "winning_step": req.winning_step}


@app.post("/debug/capture-popup")
async def debug_capture_popup(req: DebugCaptureRequest):
    try:
        async with async_playwright() as pw:
            from routers.dashboard import get_cdp_endpoint
            cdp_info = get_cdp_endpoint()
            if not cdp_info.get("connected") or not cdp_info.get("ws_url"):
                raise RuntimeError(cdp_info.get("error", "CDP unavailable"))
            browser = await pw.chromium.connect_over_cdp(cdp_info["ws_url"], timeout=10000)
            context = browser.contexts[0]
            target_pg = find_page_by_url(context, req.url)
            if target_pg is None:
                return {"status": "error", "message": "No active HTTP portal tab found to capture."}
            return await save_debug_capture(
                target_pg,
                reason="manual_popup",
                extension_capture=req.extension_capture,
            )
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


@app.post("/portal/auto-fill")
async def portal_auto_fill(req: WorkdayStepRequest):
    return await run_portal_autofill(
        target_url=req.url,
        auto_click_next=req.auto_click_next,
        use_chatgpt_fallback=req.use_chatgpt_fallback,
        preferred_ai=req.preferred_ai,
        semi_auto=req.semi_auto,
        portal_hint=req.portal_hint,
    )


@app.post("/engine/resolve-field")
async def engine_resolve_field(payload: dict):
    return await resolve_structured_field(payload, profile_path=PROFILE_PATH)


@app.post("/engine/resolve-batch")
async def engine_resolve_batch(payload: dict):
    return await resolve_structured_batch(payload, profile_path=PROFILE_PATH)


@app.post("/workday/fill-step")
async def workday_fill_step(req: WorkdayStepRequest):
    return await fill_workday_or_portal_page(
        target_url=req.url,
        auto_click_next=req.auto_click_next,
        use_chatgpt_fallback=req.use_chatgpt_fallback,
        semi_auto=req.semi_auto,
    )


@app.post("/workday/log-applied")
def workday_log_applied(req: WorkdayLogRequest):
    log_workday_submission(
        company=req.company,
        job_title=req.job_title,
        location=req.location,
        job_url=req.job_url,
        resume_used=req.resume_used,
    )
    return {"status": "logged_to_sqlite_and_sheet"}


@app.get("/export-csv")
def export_csv():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT job_title, company, location, job_url, status, questions_asked, applied_at FROM applied_jobs")
    rows = cur.fetchall()
    conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Job Title", "Company", "Location", "Job URL", "Status", "Questions & Answers", "Applied At"])
    writer.writerows(rows)
    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=applied_jobs.csv"},
    )


class LinkedInJobEvalRequest(BaseModel):
    title: str
    description: str = ""
    skills: list[str] = []
    location: str = ""
    work_mode: str = ""


@app.post("/linkedin/evaluate-job")
def evaluate_linkedin_job(req: LinkedInJobEvalRequest):
    from engine.job_relevance import evaluate_job_relevance, load_relevance_config
    cfg = load_relevance_config(Path(__file__).resolve().parent / "config.json")
    return evaluate_job_relevance(
        title=req.title,
        description=req.description,
        skills=req.skills,
        location=req.location,
        work_mode=req.work_mode,
        config=cfg,
    )


FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if (FRONTEND_DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="frontend-assets")


@app.get("/favicon.png")
@app.get("/favicon.ico")
def serve_favicon():
    fav = FRONTEND_DIST / "favicon.png"
    if fav.exists():
        return FileResponse(str(fav), media_type="image/png")
    ext_fav = Path(__file__).resolve().parent.parent / "chrome-extension" / "icons" / "icon32.png"
    if ext_fav.exists():
        return FileResponse(str(ext_fav), media_type="image/png")
    return {"status": "not_found"}


@app.get("/")
def serve_dashboard_index():
    index_file = FRONTEND_DIST / "index.html"
    if index_file.exists():
        return FileResponse(str(index_file))
    return {"status": "Smart Job Autopilot Backend Running", "docs": "/docs"}
