import json
from pathlib import Path
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from db import (
    approve_skill_evidence,
    delete_candidate_fact,
    dismiss_pending_question,
    export_profile_json_from_facts,
    import_personal_profile_from_skill,
    list_answer_formats,
    list_application_field_results,
    list_candidate_facts,
    list_experience_approval_log,
    list_field_format_rules,
    list_pending_questions,
    list_skill_evidence,
    record_diagnostic_event,
    record_pending_question,
    record_snapshot_diagnostic,
    resolve_pending_question,
    save_snapshot_batch,
    sync_candidate_facts_from_profile,
    update_qa_item,
    upsert_candidate_fact,
    upsert_skill_evidence,
)
from event_bus import ws_hub
from resume_selector import RESUME_FILES, RESUMES_DIR, select_resume_for_jd

router = APIRouter(tags=["knowledge"])
BACKEND_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = BACKEND_DIR / "config.json"
PORTALS_PATH = BACKEND_DIR / "portals.json"


class QAPatchRequest(BaseModel):
    original_question: str | None = None
    canonical_question: str | None = None
    canonical_fact_key: str | None = None
    keywords: list[str] | None = None
    alternative_phrasings: list[str] | None = None
    expected_answer_type: str | None = None
    confidence: float | None = None
    answer: str | None = None
    category: str | None = None
    verification_status: str | None = None
    answer_source: str | None = None


class CandidateFactUpsertRequest(BaseModel):
    fact_key: str
    fact_value: str
    data_type: str = "text"
    unit: str = ""
    category: str = "personal"
    verified: bool = True
    source: str = "manual"
    resolve_conflict: bool = True


class PendingQuestionCreateRequest(BaseModel):
    question_text: str
    field_type: str = "text"
    available_options: list[str] = []
    portal: str = ""
    company: str = ""
    job_title: str = ""
    job_url: str = ""
    suggested_answer: str = ""
    reason: str = ""


class PendingResolveRequest(BaseModel):
    answer: str
    category: str = "custom_screening"


@router.patch("/qa/{qa_id}")
async def patch_qa_entry(qa_id: int, req: QAPatchRequest):
    updated = update_qa_item(
        qa_id,
        original_question=req.original_question,
        canonical_question=req.canonical_question,
        canonical_fact_key=req.canonical_fact_key,
        keywords=req.keywords,
        alternative_phrasings=req.alternative_phrasings,
        expected_answer_type=req.expected_answer_type,
        confidence=req.confidence,
        answer=req.answer,
        category=req.category,
        verification_status=req.verification_status,
        answer_source=req.answer_source,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Q&A entry not found")
    await ws_hub.broadcast("qa_updated", {"qa_id": qa_id, "question": updated.get("original_question", "")})
    return updated


@router.get("/knowledge/facts")
def get_candidate_facts(category: str = "", search: str = ""):
    return {"items": list_candidate_facts(category=category, search=search)}


@router.post("/knowledge/facts")
async def save_candidate_fact(req: CandidateFactUpsertRequest):
    if not req.fact_key.strip():
        raise HTTPException(status_code=400, detail="fact_key cannot be empty")
    fact = upsert_candidate_fact(
        req.fact_key,
        req.fact_value,
        data_type=req.data_type,
        unit=req.unit,
        category=req.category,
        verified=req.verified,
        source=req.source,
        resolve_conflict=req.resolve_conflict,
    )
    export_profile_json_from_facts()
    await ws_hub.broadcast("fact_updated", {"fact_key": req.fact_key})
    return fact


@router.delete("/knowledge/facts/{fact_key}")
async def remove_candidate_fact(fact_key: str):
    deleted = delete_candidate_fact(fact_key)
    if deleted:
        export_profile_json_from_facts()
    return {"status": "deleted" if deleted else "not_found"}


@router.post("/knowledge/facts/sync")
async def sync_facts_from_profile():
    res = sync_candidate_facts_from_profile(resolve_conflicts=True)
    await ws_hub.broadcast("facts_synced", res)
    return res


@router.post("/knowledge/facts/import-skill")
async def import_skill_personal_facts():
    try:
        res = import_personal_profile_from_skill()
        export_profile_json_from_facts()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    await ws_hub.broadcast("facts_synced", {"imported": len(res.get("imported", [])), "conflicts": res.get("conflicts", [])})
    return res


@router.get("/knowledge/formats")
def get_knowledge_formats():
    return {
        "answer_formats": list_answer_formats(),
        "field_format_rules": list_field_format_rules(),
    }


@router.get("/knowledge/field-results")
def get_field_results(limit: int = 100):
    return {"items": list_application_field_results(limit=limit)}


@router.get("/questions/pending")
def get_pending_questions(status: str = "pending", limit: int = 50):
    return {"items": list_pending_questions(status=status, limit=limit)}


@router.post("/questions/pending")
async def add_pending_question(req: PendingQuestionCreateRequest):
    pq_id = record_pending_question(
        req.question_text,
        field_type=req.field_type,
        available_options=req.available_options,
        portal=req.portal,
        company=req.company,
        job_title=req.job_title,
        job_url=req.job_url,
        suggested_answer=req.suggested_answer,
        reason=req.reason,
    )
    await ws_hub.broadcast("pending_question_added", {"id": pq_id, "question": req.question_text})
    return {"id": pq_id, "status": "pending"}


@router.post("/questions/pending/{pq_id}/resolve")
async def resolve_pending(pq_id: int, req: PendingResolveRequest):
    if not req.answer.strip():
        raise HTTPException(status_code=400, detail="Answer cannot be empty")
    res = resolve_pending_question(pq_id, req.answer, category=req.category)
    if not res:
        raise HTTPException(status_code=404, detail="Pending question not found")
    await ws_hub.broadcast("pending_question_resolved", res)
    return res


@router.delete("/questions/pending/{pq_id}")
def delete_pending(pq_id: int):
    deleted = dismiss_pending_question(pq_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Pending question not found")
    return {"status": "deleted"}


@router.get("/resumes")
def list_resumes(job_title: str = "", jd_text: str = ""):
    RESUMES_DIR.mkdir(parents=True, exist_ok=True)
    pdfs = sorted(RESUMES_DIR.glob("*.pdf"), key=lambda p: p.name.lower())
    mapped_names = set(RESUME_FILES.values())
    items = []
    for p in pdfs:
        track = next((k for k, v in RESUME_FILES.items() if v == p.name), "Custom")
        items.append({
            "filename": p.name,
            "track": track,
            "primary": p.name == RESUME_FILES["DevOps"],
            "role_mapped": p.name in mapped_names,
            "size_kb": round(p.stat().st_size / 1024.0, 1),
            "path": str(p),
        })
    recommendation = select_resume_for_jd(job_title or "Cloud DevOps Engineer", jd_text or "") if (job_title or jd_text) else select_resume_for_jd("DevOps", "")
    return {"items": items, "recommendation": recommendation}


class SkillExperienceConfigRequest(BaseModel):
    technology: str
    experience_years: float | None = None
    experience_months: int | None = None
    experience_type: str = "production"
    verification_status: str = "pending"
    candidate_approved: bool = False
    evidence_ids: list[str] = []
    aliases: list[str] = []
    reason: str = "manual_config"


@router.get("/knowledge/experiences")
def get_skill_experiences():
    return {
        "items": list_skill_evidence(),
        "approval_log": list_experience_approval_log(limit=50),
    }


@router.post("/knowledge/experiences")
async def save_skill_experience(req: SkillExperienceConfigRequest):
    if not req.technology.strip():
        raise HTTPException(status_code=400, detail="technology cannot be empty")
    if req.candidate_approved:
        row = approve_skill_evidence(
            req.technology,
            experience_years=req.experience_years,
            experience_months=req.experience_months,
            experience_level=req.experience_type,
            aliases=req.aliases,
            evidence_ids=req.evidence_ids,
            reason=req.reason,
        )
    else:
        row = upsert_skill_evidence(
            req.technology,
            experience_level=req.experience_type,
            experience_years=req.experience_years,
            experience_months=req.experience_months,
            evidence_status=req.verification_status,
            candidate_approved=False,
            aliases=req.aliases,
            evidence_ids=req.evidence_ids,
            changed_by="candidate",
            reason=req.reason,
        )
    await ws_hub.broadcast("experience_updated", {"technology": req.technology, "candidate_approved": row.get("candidate_approved")})
    return row


class SnapshotBatchRequest(BaseModel):
    snapshot_id: str
    portal: str = ""
    company: str = ""
    job_title: str = ""
    job_url: str = ""
    items: list[dict] = []


@router.post("/knowledge/snapshot/preview")
async def preview_knowledge_snapshot_batch(req: SnapshotBatchRequest):
    res = save_snapshot_batch(
        snapshot_id=req.snapshot_id or "preview",
        portal=req.portal,
        company=req.company,
        job_title=req.job_title,
        job_url=req.job_url,
        items=req.items,
        dry_run=True,
    )
    t = res.get("totals", {})
    record_snapshot_diagnostic(
        {
            "snapshot_id": req.snapshot_id or "preview",
            "target_tab_url": req.job_url,
            "portal": req.portal,
            "content_script_status": "CONNECTED",
            "questions_detected": t.get("detected", 0),
            "answered_questions": t.get("answered", 0),
            "unanswered_questions": t.get("unanswered_skipped", 0),
            "duplicates_skipped": t.get("duplicate_skipped", 0),
            "protected_records": t.get("protected_skipped", 0),
            "status": "PREVIEWED",
            "summary": t,
        }
    )
    return res


@router.post("/knowledge/snapshot/batch")
async def save_knowledge_snapshot_batch(req: SnapshotBatchRequest):
    if not req.snapshot_id.strip():
        raise HTTPException(status_code=400, detail="snapshot_id is required")
    res = save_snapshot_batch(
        snapshot_id=req.snapshot_id,
        portal=req.portal,
        company=req.company,
        job_title=req.job_title,
        job_url=req.job_url,
        items=req.items,
    )
    t = res.get("totals", {})
    record_snapshot_diagnostic(
        {
            "snapshot_id": req.snapshot_id,
            "target_tab_url": req.job_url,
            "portal": req.portal,
            "content_script_status": "CONNECTED",
            "questions_detected": t.get("detected", 0),
            "answered_questions": t.get("answered", 0),
            "unanswered_questions": t.get("unanswered_skipped", 0),
            "records_saved": t.get("saved", 0) + t.get("alias_updated", 0),
            "duplicates_skipped": t.get("duplicate_skipped", 0),
            "protected_records": t.get("protected_skipped", 0),
            "failed_records": t.get("failed", 0),
            "status": "SAVED",
            "summary": t,
        }
    )
    evt = record_diagnostic_event(
        "SNAPSHOT_SAVE_VERIFIED",
        f"Snapshot saved: {t.get('saved', 0)} new, {t.get('duplicate_skipped', 0)} duplicates skipped, {t.get('protected_skipped', 0)} protected.",
        snapshot_id=req.snapshot_id,
        level="SUCCESS",
        component="knowledge_bank",
        feature="snapshot",
        portal=req.portal,
        company=req.company,
        job_title=req.job_title,
        tab_url=req.job_url,
        step="SNAPSHOT_PERSISTENCE",
        status="SAVED",
    )
    await ws_hub.broadcast("diagnostic_event", {"event_item": evt})
    await ws_hub.broadcast("snapshot_saved", {"snapshot_id": req.snapshot_id, "portal": req.portal, "totals": t})
    return res


@router.get("/portals/config")
def get_portals_and_engine_config():
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8")) if CONFIG_PATH.exists() else {}
    portals = json.loads(PORTALS_PATH.read_text(encoding="utf-8")) if PORTALS_PATH.exists() else {}
    return {"engine_config": cfg, "portals": portals}


@router.post("/portals/config")
def update_portals_and_engine_config(payload: dict):
    if "engine_config" in payload and isinstance(payload["engine_config"], dict):
        CONFIG_PATH.write_text(json.dumps(payload["engine_config"], indent=2), encoding="utf-8")
    if "portals" in payload and isinstance(payload["portals"], dict):
        PORTALS_PATH.write_text(json.dumps(payload["portals"], indent=2), encoding="utf-8")
    return {"status": "saved"}
