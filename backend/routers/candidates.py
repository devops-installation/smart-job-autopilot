"""Authenticated Candidate Data Foundation API routes (SJA-002).

Strictly uses ``Depends(get_current_user)`` from ``backend/auth.py``.
Never trusts client-supplied ``candidate_id`` or ``user_id`` as proof of ownership.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from auth import get_current_user
from candidate.repository import CandidateRepository, now_iso
from candidate.services import (
    CandidateDocumentService,
    CandidateEducationService,
    CandidateEmploymentService,
    CandidateError,
    CandidateFactService,
    CandidateIdentityService,
    CandidatePreferencesService,
    CandidateProfileService,
    CandidateSkillsService,
    CandidateVerificationService,
)

router = APIRouter(prefix="/api/candidates/me", tags=["candidates"])

_repo = CandidateRepository()
_identity_svc = CandidateIdentityService(_repo)
_profile_svc = CandidateProfileService(_repo, _identity_svc)
_edu_svc = CandidateEducationService(_repo, _identity_svc)
_emp_svc = CandidateEmploymentService(_repo, _identity_svc)
_skills_svc = CandidateSkillsService(_repo, _identity_svc)
_pref_svc = CandidatePreferencesService(_repo, _identity_svc)
_doc_svc = CandidateDocumentService(_repo, _identity_svc)
_fact_svc = CandidateFactService(_repo, _identity_svc)
_verif_svc = CandidateVerificationService(_repo, _identity_svc)

PRIVATE_UPLOADS_DIR = Path(__file__).resolve().parent.parent / "private_uploads"
_ALLOWED_UPLOAD_EXTS = {".pdf", ".doc", ".docx", ".png", ".jpg", ".jpeg"}
_ALLOWED_UPLOAD_MIMES = {
    "application/pdf",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "image/png",
    "image/jpeg",
}
_MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB


def _handle(fn):
    try:
        return fn()
    except CandidateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


class ProfileUpdateRequest(BaseModel):
    first_name: str | None = None
    middle_name: str | None = None
    last_name: str | None = None
    full_name: str | None = None
    display_name: str | None = None
    preferred_name: str | None = None
    father_name: str | None = None
    date_of_birth: str | None = None
    primary_nationality: str | None = None
    email: str | None = None
    phone_country_code: str | None = None
    phone_number: str | None = None
    profile_status: str | None = None


class ContactRequest(BaseModel):
    contact_type: str
    contact_value: str
    is_primary: bool = False
    country_code: str = ""


class AddressRequest(BaseModel):
    address_type: str = "current"
    address_line_1: str = ""
    address_line_2: str = ""
    city: str = ""
    state: str = ""
    postal_code: str = ""
    country: str = ""
    is_current: bool = True
    is_primary: bool = False


class EducationRequest(BaseModel):
    qualification: str = ""
    degree: str = ""
    specialization: str = ""
    institution: str
    country: str = ""
    start_date: str = ""
    end_date: str = ""
    completion_status: str = ""
    grade_type: str = ""
    grade_value: str = ""


class EmploymentRequest(BaseModel):
    employer_name: str
    job_title: str
    employment_type: str = ""
    start_date: str = ""
    end_date: str = ""
    is_current: bool = False
    location: str = ""
    description: str = ""


class ProjectRequest(BaseModel):
    project_name: str
    client_name: str = ""
    project_role: str = ""
    project_description: str = ""
    technologies: list[str] = Field(default_factory=list)
    start_date: str = ""
    end_date: str = ""


class SkillRequest(BaseModel):
    skill_name: str
    experience_years: float | None = None
    experience_months: int | None = None
    proficiency_level: str = ""
    experience_level: str = "production"


class CertificationRequest(BaseModel):
    certification_name: str
    issuing_organization: str = ""
    credential_id: str = ""
    issue_date: str = ""
    expiry_date: str = ""


class PreferenceDomainRequest(BaseModel):
    pref_domain: str
    values: list[str] = Field(default_factory=list)


class AvailabilityRequest(BaseModel):
    notice_period_value: int | None = None
    notice_period_unit: str = ""
    available_from: str = ""
    employment_status: str = ""


class CompensationRequest(BaseModel):
    current_amount: float | None = None
    expected_amount: float | None = None
    currency: str
    period: str
    is_negotiable: bool | None = None


class DocumentRequest(BaseModel):
    document_type: str
    original_filename: str
    secure_storage_ref: str
    content_type: str = "application/pdf"
    storage_backend: str = "private_object_store"
    role_track: str = ""
    sha256_hash: str = ""
    is_primary: bool = False


class FactUpsertRequest(BaseModel):
    canonical_key: str
    value: str | None = None
    value_type: str = "text"
    unit: str = ""
    category: str = "general"
    source_entity_type: str = ""
    source_entity_id: str = ""
    source_type: str = "candidate_input"
    source_reference: str = ""
    verification_status: str = "UNVERIFIED"
    flag_conflict: bool = True


class FactAliasRequest(BaseModel):
    alias: str


class FactRepresentationRequest(BaseModel):
    representation_type: str
    representation_value: str
    formatting_context: str = ""
    control_type: str = "TEXT_INPUT"


class FactVerifyRequest(BaseModel):
    new_status: str
    verification_method: str = "candidate_confirmation"
    reason: str = ""


class WorkAuthRequest(BaseModel):
    country: str
    authorization_status: str
    requires_sponsorship: bool | None = None
    valid_from: str = ""
    valid_until: str = ""
    evidence_note: str = ""


class OnboardingStateRequest(BaseModel):
    current_step: int = 1
    completed_steps: list[int] = Field(default_factory=list)
    optional_steps: list[int] = Field(default_factory=list)
    onboarding_status: str = "IN_PROGRESS"
    eeo_declarations: dict[str, Any] = Field(default_factory=dict)


class LanguageRequest(BaseModel):
    language_name: str
    proficiency: str = "Intermediate"
    is_native: bool = False
    is_primary: bool = False


class PassportRequest(BaseModel):
    has_passport: bool
    holder_name: str = ""
    passport_number: str = ""
    issuing_country: str = ""
    issue_date: str = ""
    expiry_date: str = ""


class VisaRequest(BaseModel):
    has_visa: bool
    visa_country: str = ""
    visa_type: str = ""
    visa_status: str = ""
    issue_date: str = ""
    expiry_date: str = ""


@router.get("")
def get_me(user=Depends(get_current_user)):
    return _handle(lambda: _profile_svc.get_unified_profile(user["user_id"]))


@router.put("")
def update_me(req: ProfileUpdateRequest, user=Depends(get_current_user)):
    return _handle(lambda: _profile_svc.update_profile(user["user_id"], req.model_dump(exclude_unset=True)))


@router.get("/contacts")
def list_contacts(user=Depends(get_current_user)):
    return _handle(lambda: {"items": _profile_svc.list_contacts(user["user_id"])})


@router.post("/contacts")
def add_contact(req: ContactRequest, user=Depends(get_current_user)):
    return _handle(lambda: _profile_svc.add_contact(user["user_id"], **req.model_dump()))


@router.get("/addresses")
def list_addresses(user=Depends(get_current_user)):
    return _handle(lambda: {"items": _profile_svc.list_addresses(user["user_id"])})


@router.post("/addresses")
def add_address(req: AddressRequest, user=Depends(get_current_user)):
    return _handle(lambda: _profile_svc.add_address(user["user_id"], **req.model_dump()))


@router.put("/addresses/primary")
def upsert_primary_address(req: AddressRequest, user=Depends(get_current_user)):
    data = req.model_dump()
    data.pop("is_primary", None)
    return _handle(lambda: _profile_svc.upsert_primary_address(user["user_id"], **data))


@router.put("/work-authorization")
def upsert_work_auth(req: WorkAuthRequest, user=Depends(get_current_user)):
    return _handle(lambda: _profile_svc.upsert_work_authorization(user["user_id"], **req.model_dump()))


@router.get("/work-authorization/{country}")
def get_work_auth(country: str, user=Depends(get_current_user)):
    return _handle(lambda: _profile_svc.get_work_authorization_for_country(user["user_id"], country))


@router.get("/passports")
def list_passports(user=Depends(get_current_user)):
    return _handle(lambda: {"items": _profile_svc.list_passports(user["user_id"])})


@router.post("/passports")
def add_passport(req: PassportRequest, user=Depends(get_current_user)):
    return _handle(lambda: _profile_svc.upsert_passport(user["user_id"], **req.model_dump()))


@router.get("/passports/{passport_id}")
def get_passport(passport_id: str, user=Depends(get_current_user)):
    return _handle(lambda: _profile_svc.get_passport(user["user_id"], passport_id))


@router.delete("/passports/{passport_id}")
def delete_passport(passport_id: str, user=Depends(get_current_user)):
    return _handle(lambda: {"deleted": _profile_svc.delete_passport(user["user_id"], passport_id)})


@router.get("/visas")
def list_visas(user=Depends(get_current_user)):
    return _handle(lambda: {"items": _profile_svc.list_visas(user["user_id"])})


@router.post("/visas")
def add_visa(req: VisaRequest, user=Depends(get_current_user)):
    return _handle(lambda: _profile_svc.add_visa(user["user_id"], **req.model_dump()))


@router.get("/visas/{visa_id}")
def get_visa(visa_id: str, user=Depends(get_current_user)):
    return _handle(lambda: _profile_svc.get_visa(user["user_id"], visa_id))


@router.delete("/visas/{visa_id}")
def delete_visa(visa_id: str, user=Depends(get_current_user)):
    return _handle(lambda: {"deleted": _profile_svc.delete_visa(user["user_id"], visa_id)})


@router.get("/education")
def list_education(user=Depends(get_current_user)):
    return _handle(lambda: {"items": _edu_svc.list_education(user["user_id"])})


@router.post("/education")
def add_education(req: EducationRequest, user=Depends(get_current_user)):
    return _handle(lambda: _edu_svc.add_education(user["user_id"], **req.model_dump()))


@router.get("/education/{record_id}")
def get_education(record_id: str, user=Depends(get_current_user)):
    return _handle(lambda: _edu_svc.get_education(user["user_id"], record_id))


@router.put("/education/{record_id}")
def update_education(record_id: str, req: EducationRequest, user=Depends(get_current_user)):
    return _handle(lambda: _edu_svc.update_education(user["user_id"], record_id, req.model_dump(exclude_unset=True)))


@router.delete("/education/{record_id}")
def delete_education(record_id: str, user=Depends(get_current_user)):
    return _handle(lambda: {"deleted": _edu_svc.delete_education(user["user_id"], record_id)})


@router.post("/education/{record_id}/sync-facts")
def sync_education_facts(record_id: str, user=Depends(get_current_user)):
    return _handle(lambda: {"items": _fact_svc.sync_education_facts(user["user_id"], record_id)})


@router.get("/employment")
def list_employment(user=Depends(get_current_user)):
    return _handle(lambda: {"items": _emp_svc.list_employment(user["user_id"])})


@router.post("/employment")
def add_employment(req: EmploymentRequest, user=Depends(get_current_user)):
    return _handle(lambda: _emp_svc.add_employment(user["user_id"], **req.model_dump()))


@router.put("/employment/{record_id}")
def update_employment(record_id: str, req: EmploymentRequest, user=Depends(get_current_user)):
    return _handle(lambda: _emp_svc.update_employment(user["user_id"], record_id, req.model_dump(exclude_unset=True)))


@router.delete("/employment/{record_id}")
def delete_employment(record_id: str, user=Depends(get_current_user)):
    return _handle(lambda: {"deleted": _emp_svc.delete_employment(user["user_id"], record_id)})


@router.post("/employment/{record_id}/sync-facts")
def sync_employment_facts(record_id: str, user=Depends(get_current_user)):
    return _handle(lambda: {"items": _fact_svc.sync_employment_facts(user["user_id"], record_id)})


@router.get("/employment/{record_id}/projects")
def list_employment_projects(record_id: str, user=Depends(get_current_user)):
    return _handle(lambda: {"items": _emp_svc.list_projects(user["user_id"], employment_id=record_id)})


@router.post("/employment/{record_id}/projects")
def add_employment_project(record_id: str, req: ProjectRequest, user=Depends(get_current_user)):
    return _handle(lambda: _emp_svc.add_project(user["user_id"], employment_id=record_id, **req.model_dump()))


@router.get("/experience-summary")
def get_experience_summary(user=Depends(get_current_user)):
    return _handle(lambda: _emp_svc.get_experience_summary(user["user_id"]))


@router.get("/skills")
def list_skills(user=Depends(get_current_user)):
    return _handle(lambda: {"items": _skills_svc.list_skills(user["user_id"])})


@router.post("/skills")
def add_skill(req: SkillRequest, user=Depends(get_current_user)):
    return _handle(lambda: _skills_svc.add_skill(user["user_id"], **req.model_dump()))


@router.delete("/skills/{evidence_id}")
def delete_skill(evidence_id: str, user=Depends(get_current_user)):
    return _handle(lambda: {"deleted": _skills_svc.delete_skill(user["user_id"], evidence_id)})


@router.get("/certifications")
def list_certifications(user=Depends(get_current_user)):
    return _handle(lambda: {"items": _skills_svc.list_certifications(user["user_id"])})


@router.post("/certifications")
def add_certification(req: CertificationRequest, user=Depends(get_current_user)):
    return _handle(lambda: _skills_svc.add_certification(user["user_id"], **req.model_dump()))


@router.delete("/certifications/{certification_id}")
def delete_certification(certification_id: str, user=Depends(get_current_user)):
    return _handle(lambda: {"deleted": _skills_svc.delete_certification(user["user_id"], certification_id)})


@router.get("/preferences")
def get_preferences(user=Depends(get_current_user)):
    return _handle(lambda: _pref_svc.get_preferences(user["user_id"]))


@router.put("/preferences")
def set_preferences(req: PreferenceDomainRequest, user=Depends(get_current_user)):
    return _handle(lambda: {"items": _pref_svc.set_preference_items(user["user_id"], pref_domain=req.pref_domain, values=req.values)})


@router.put("/availability")
def set_availability(req: AvailabilityRequest, user=Depends(get_current_user)):
    return _handle(lambda: _pref_svc.upsert_availability(user["user_id"], **req.model_dump()))


@router.put("/compensation")
def set_compensation(req: CompensationRequest, user=Depends(get_current_user)):
    return _handle(lambda: _pref_svc.upsert_compensation(user["user_id"], **req.model_dump()))


@router.get("/documents")
def list_documents(document_type: str = "", user=Depends(get_current_user)):
    return _handle(lambda: {"items": _doc_svc.list_documents(user["user_id"], document_type=document_type)})


@router.post("/documents")
def register_document(req: DocumentRequest, user=Depends(get_current_user)):
    return _handle(lambda: _doc_svc.register_document(user["user_id"], **req.model_dump()))


@router.delete("/documents/{doc_id}")
def delete_document(doc_id: str, user=Depends(get_current_user)):
    return _handle(lambda: {"deleted": _doc_svc.delete_document(user["user_id"], doc_id)})


@router.get("/facts")
def list_facts(category: str = "", verification_status: str = "", user=Depends(get_current_user)):
    return _handle(lambda: {"items": _fact_svc.list_facts(user["user_id"], category=category, verification_status=verification_status)})


@router.post("/facts")
def upsert_fact(req: FactUpsertRequest, user=Depends(get_current_user)):
    return _handle(lambda: _fact_svc.upsert_fact(user["user_id"], **req.model_dump()))


@router.post("/facts/{fact_id}/aliases")
def add_fact_alias(fact_id: str, req: FactAliasRequest, user=Depends(get_current_user)):
    return _handle(lambda: _fact_svc.add_alias(user["user_id"], fact_id=fact_id, alias=req.alias))


@router.get("/facts/{fact_id}/representations")
def list_fact_representations(fact_id: str, user=Depends(get_current_user)):
    return _handle(lambda: {"items": _fact_svc.list_representations(user["user_id"], fact_id)})


@router.post("/facts/{fact_id}/representations")
def add_fact_representation(fact_id: str, req: FactRepresentationRequest, user=Depends(get_current_user)):
    return _handle(lambda: _fact_svc.upsert_representation(user["user_id"], fact_id=fact_id, **req.model_dump()))


@router.post("/facts/{fact_id}/verify")
def verify_fact(fact_id: str, req: FactVerifyRequest, user=Depends(get_current_user)):
    return _handle(lambda: _verif_svc.transition_fact_status(user["user_id"], fact_id=fact_id, **req.model_dump()))


@router.get("/data-quality")
def get_data_quality(user=Depends(get_current_user)):
    return _handle(lambda: _fact_svc.get_data_quality_report(user["user_id"]))


@router.get("/onboarding")
def get_onboarding_state(user=Depends(get_current_user)):
    def _run():
        profile = _identity_svc.get_or_create_profile(user["user_id"])
        cid = profile["candidate_id"]
        row = _repo.fetch_one("SELECT * FROM candidate_onboarding_state WHERE candidate_id = ?", (cid,))
        if not row:
            return {
                "candidate_id": cid,
                "current_step": 1,
                "completed_steps": [],
                "optional_steps": [6, 8],
                "onboarding_status": "IN_PROGRESS",
                "confirmed_at": "",
                "eeo_declarations": {},
                "profile_status": profile.get("profile_status", "INCOMPLETE"),
            }
        return {
            "candidate_id": cid,
            "current_step": int(row["current_step"]),
            "completed_steps": json.loads(row["completed_steps_json"] or "[]"),
            "optional_steps": json.loads(row["optional_steps_json"] or "[]"),
            "onboarding_status": row["onboarding_status"],
            "confirmed_at": row["confirmed_at"],
            "eeo_declarations": json.loads(row["eeo_declarations_json"] or "{}"),
            "profile_status": profile.get("profile_status", "INCOMPLETE"),
            "updated_at": row["updated_at"],
        }

    return _handle(_run)


@router.put("/onboarding")
def save_onboarding_state(req: OnboardingStateRequest, user=Depends(get_current_user)):
    def _run():
        profile = _identity_svc.get_or_create_profile(user["user_id"])
        cid = profile["candidate_id"]
        step = max(1, min(9, int(req.current_step)))
        completed = sorted({int(s) for s in req.completed_steps if 1 <= int(s) <= 9})
        optional = sorted({int(s) for s in req.optional_steps if 1 <= int(s) <= 9})
        status = req.onboarding_status if req.onboarding_status in ("IN_PROGRESS", "READY_FOR_REVIEW", "COMPLETED") else "IN_PROGRESS"
        now = now_iso()
        with _repo.transaction() as conn:
            existing = conn.execute("SELECT confirmed_at FROM candidate_onboarding_state WHERE candidate_id = ?", (cid,)).fetchone()
            confirmed_at = existing["confirmed_at"] if existing else ""
            conn.execute(
                """
                INSERT INTO candidate_onboarding_state (
                    candidate_id, current_step, completed_steps_json, optional_steps_json,
                    onboarding_status, confirmed_at, eeo_declarations_json, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(candidate_id) DO UPDATE SET
                    current_step = excluded.current_step,
                    completed_steps_json = excluded.completed_steps_json,
                    optional_steps_json = excluded.optional_steps_json,
                    onboarding_status = excluded.onboarding_status,
                    eeo_declarations_json = excluded.eeo_declarations_json,
                    updated_at = excluded.updated_at
                """,
                (cid, step, json.dumps(completed), json.dumps(optional), status, confirmed_at, json.dumps(req.eeo_declarations or {}), now),
            )
        return {
            "candidate_id": cid,
            "current_step": step,
            "completed_steps": completed,
            "optional_steps": optional,
            "onboarding_status": status,
            "confirmed_at": confirmed_at,
            "eeo_declarations": req.eeo_declarations or {},
            "updated_at": now,
        }

    return _handle(_run)


@router.post("/onboarding/confirm")
def confirm_onboarding(user=Depends(get_current_user)):
    def _run():
        profile = _identity_svc.get_or_create_profile(user["user_id"])
        cid = profile["candidate_id"]
        now = now_iso()
        with _repo.transaction() as conn:
            existing = conn.execute("SELECT * FROM candidate_onboarding_state WHERE candidate_id = ?", (cid,)).fetchone()
            completed = json.loads(existing["completed_steps_json"]) if existing else []
            optional = json.loads(existing["optional_steps_json"]) if existing else [6, 8]
            eeo = existing["eeo_declarations_json"] if existing else "{}"
            conn.execute(
                """
                INSERT INTO candidate_onboarding_state (
                    candidate_id, current_step, completed_steps_json, optional_steps_json,
                    onboarding_status, confirmed_at, eeo_declarations_json, updated_at
                )
                VALUES (?, 9, ?, ?, 'COMPLETED', ?, ?, ?)
                ON CONFLICT(candidate_id) DO UPDATE SET
                    current_step = 9,
                    onboarding_status = 'COMPLETED',
                    confirmed_at = excluded.confirmed_at,
                    updated_at = excluded.updated_at
                """,
                (cid, json.dumps(completed), json.dumps(optional), now, eeo, now),
            )
            conn.execute(
                "UPDATE candidate_profile SET profile_status = 'COMPLETE', updated_at = ? WHERE candidate_id = ?",
                (now, cid),
            )
        return {"candidate_id": cid, "onboarding_status": "COMPLETED", "confirmed_at": now, "profile_status": "COMPLETE"}

    return _handle(_run)


@router.get("/languages")
def list_languages(user=Depends(get_current_user)):
    def _run():
        cid = _identity_svc.get_or_create_profile(user["user_id"])["candidate_id"]
        return {"items": _repo.fetch_all("SELECT * FROM languages WHERE candidate_id = ? ORDER BY is_primary DESC, language_name", (cid,))}

    return _handle(_run)


@router.post("/languages")
def add_language(req: LanguageRequest, user=Depends(get_current_user)):
    def _run():
        cid = _identity_svc.get_or_create_profile(user["user_id"])["candidate_id"]
        name = (req.language_name or "").strip()
        if not name:
            raise HTTPException(status_code=400, detail="language_name is required")
        lid = f"lang_{uuid.uuid4().hex[:12]}"
        now = now_iso()
        with _repo.transaction() as conn:
            conn.execute(
                """
                INSERT INTO languages (language_id, user_id, candidate_id, language_name, proficiency, is_native, is_primary, verification_status, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'UNVERIFIED', ?)
                """,
                (lid, user["user_id"], cid, name, req.proficiency.strip() or "Intermediate", 1 if req.is_native else 0, 1 if req.is_primary else 0, now),
            )
            return dict(conn.execute("SELECT * FROM languages WHERE language_id = ?", (lid,)).fetchone())

    return _handle(_run)


@router.delete("/languages/{language_id}")
def delete_language(language_id: str, user=Depends(get_current_user)):
    def _run():
        cid = _identity_svc.require_candidate_id(user["user_id"])
        with _repo.transaction() as conn:
            _identity_svc.assert_record_ownership(conn, "languages", "language_id", language_id, cid)
            conn.execute("DELETE FROM languages WHERE language_id = ? AND candidate_id = ?", (language_id, cid))
            return {"deleted": True}

    return _handle(_run)


@router.post("/documents/upload")
async def upload_document(
    file: UploadFile = File(...),
    document_type: str = Form("resume"),
    role_track: str = Form(""),
    replace_primary: bool = Form(False),
    user=Depends(get_current_user),
):
    profile = _identity_svc.get_or_create_profile(user["user_id"])
    cid = profile["candidate_id"]
    orig_name = Path(file.filename or "upload.pdf").name
    ext = Path(orig_name).suffix.lower()
    if ext not in _ALLOWED_UPLOAD_EXTS:
        raise HTTPException(status_code=400, detail=f"Unsupported file extension '{ext}'. Allowed: {sorted(_ALLOWED_UPLOAD_EXTS)}")
    ctype = (file.content_type or "application/octet-stream").lower()
    if ctype not in _ALLOWED_UPLOAD_MIMES and ctype != "application/octet-stream":
        raise HTTPException(status_code=400, detail=f"Unsupported content type '{ctype}'.")
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(content) > _MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="File exceeds 10 MB limit.")
    # Basic magic-byte check for PDF / PNG / JPEG
    if ext == ".pdf" and not content.startswith(b"%PDF"):
        raise HTTPException(status_code=400, detail="Invalid PDF file header.")
    if ext == ".png" and not content.startswith(b"\x89PNG"):
        raise HTTPException(status_code=400, detail="Invalid PNG file header.")
    if ext in (".jpg", ".jpeg") and not content.startswith(b"\xff\xd8"):
        raise HTTPException(status_code=400, detail="Invalid JPEG file header.")

    safe_name = f"{uuid.uuid4().hex}{ext}"
    user_dir = (PRIVATE_UPLOADS_DIR / cid).resolve()
    base_dir = PRIVATE_UPLOADS_DIR.resolve()
    if base_dir not in user_dir.parents:
        raise HTTPException(status_code=400, detail="Invalid storage path.")
    user_dir.mkdir(parents=True, exist_ok=True)
    target = (user_dir / safe_name).resolve()
    if user_dir not in target.parents:
        raise HTTPException(status_code=400, detail="Path traversal blocked.")
    target.write_bytes(content)

    digest = hashlib.sha256(content).hexdigest()
    existing_primary = any(
        d.get("is_primary") == 1 for d in _doc_svc.list_documents(user["user_id"], document_type=document_type)
    )
    make_primary = bool(replace_primary) or not existing_primary
    return _handle(
        lambda: _doc_svc.register_document(
            user["user_id"],
            document_type=document_type,
            original_filename=orig_name,
            secure_storage_ref=f"local_private://{cid}/{safe_name}",
            content_type=ctype,
            storage_backend="local_private",
            role_track=role_track,
            sha256_hash=digest,
            is_primary=make_primary,
        )
    )
