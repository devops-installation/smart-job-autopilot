from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from db import get_application_detail, list_applications, log_job, update_application
from event_bus import ws_hub

router = APIRouter(tags=["applications"])


class ApplicationPatchRequest(BaseModel):
    pipeline_stage: str | None = None
    notes: str | None = None
    resume_used: str | None = None


class ApplicationCreateRequest(BaseModel):
    company: str
    job_title: str
    location: str = ""
    job_url: str = ""
    portal: str = "portal"
    pipeline_stage: str = "APPLIED"
    resume_used: str = ""
    notes: str = ""


@router.get("/applications")
def get_applications(
    search: str = "",
    stage: str = "",
    portal: str = "",
    limit: int = 100,
    offset: int = 0,
):
    return list_applications(search=search, stage=stage, portal=portal, limit=limit, offset=offset)


@router.get("/applications/{app_id}")
def get_single_application(app_id: int):
    item = get_application_detail(app_id)
    if not item:
        raise HTTPException(status_code=404, detail="Application not found")
    return item


@router.patch("/applications/{app_id}")
async def patch_application(app_id: int, req: ApplicationPatchRequest):
    updated = update_application(
        app_id,
        pipeline_stage=req.pipeline_stage,
        notes=req.notes,
        resume_used=req.resume_used,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Application not found")
    await ws_hub.broadcast(
        "application_updated",
        {
            "application_id": app_id,
            "company": updated.get("company", ""),
            "pipeline_stage": updated.get("pipeline_stage", ""),
        },
    )
    return updated


@router.post("/applications")
async def create_application(req: ApplicationCreateRequest):
    row_id = log_job(
        title=req.job_title,
        company=req.company,
        location=req.location,
        url=req.job_url,
        status=req.pipeline_stage,
        qa_pairs=[],
        sync_sheet=False,
        portal=req.portal,
        pipeline_stage=req.pipeline_stage,
        resume_used=req.resume_used,
        notes=req.notes,
    )
    await ws_hub.broadcast(
        "application_created",
        {"application_id": row_id, "company": req.company, "job_title": req.job_title},
    )
    return get_application_detail(row_id)
