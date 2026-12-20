"""SJA-004C2 Extended Unified Candidate Profile APIs.

Reuses SJA-002/SJA-003 tables & auth (``Depends(get_current_user)``).
All routes mounted under ``/api/candidates/me`` alongside ``candidates.router``.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from auth import get_current_user
from candidate.repository import CandidateRepository, now_iso
from candidate.services import (
    CandidateDocumentService,
    CandidateError,
    CandidateIdentityService,
)

router = APIRouter(prefix="/api/candidates/me", tags=["candidates-extended"])

_repo = CandidateRepository()
_identity = CandidateIdentityService(_repo)
_doc_svc = CandidateDocumentService(_repo, _identity)

PRIVATE_UPLOADS_DIR = Path(__file__).resolve().parent.parent / "private_uploads"
_VIDEO_EXTS = {".mp4", ".mov", ".webm"}
_VIDEO_CHUNK_BYTES = 1024 * 1024  # 1 MB bounded-memory chunk
_VIDEO_MAX_BYTES = 500 * 1024 * 1024  # 500 MB max


class ExtendedProfileUpdate(BaseModel):
    timezone: str | None = None
    profile_photo_ref: str | None = None
    include_photo_in_applications: bool | None = None
    headline: str | None = None
    about_you: str | None = None
    send_cover_letter: bool | None = None
    cover_letter_template: str | None = None


class ContactUpdateRequest(BaseModel):
    contact_value: str | None = None
    link_label: str | None = None
    is_primary: bool | None = None


class ReferenceRequest(BaseModel):
    reference_type: str = "professional"
    name: str
    designation: str = ""
    company: str = ""
    relationship: str = ""
    email: str = ""
    phone_country_code: str = ""
    phone_number: str = ""
    notes: str = ""


class ReorderRequest(BaseModel):
    ordered_ids: list[str] = Field(default_factory=list)


class WorkPrefsExtRequest(BaseModel):
    security_clearance: str | None = None
    willing_to_relocate: str | None = None
    willing_to_travel: str | None = None
    drivers_license: str | None = None
    background_check_consent: str | None = None
    drug_test_consent: str | None = None
    no_work_authorization: bool | None = None


def _cid(user: dict[str, Any]) -> str:
    return _identity.get_or_create_profile(user["user_id"])["candidate_id"]


@router.put("/extended")
def update_extended_profile(req: ExtendedProfileUpdate, user=Depends(get_current_user)):
    if req.about_you is not None and len(req.about_you) > 3000:
        raise HTTPException(status_code=400, detail="about_you cannot exceed 3000 characters")
    if req.cover_letter_template is not None and len(req.cover_letter_template) > 5000:
        raise HTTPException(status_code=400, detail="cover_letter_template cannot exceed 5000 characters")

    cid = _cid(user)
    updates: dict[str, Any] = {}
    for k in ("timezone", "profile_photo_ref", "headline", "about_you", "cover_letter_template"):
        val = getattr(req, k)
        if val is not None:
            updates[k] = val.strip()
    if req.include_photo_in_applications is not None:
        updates["include_photo_in_applications"] = 1 if req.include_photo_in_applications else 0
    if req.send_cover_letter is not None:
        updates["send_cover_letter"] = 1 if req.send_cover_letter else 0
    if not updates:
        return _repo.fetch_one("SELECT * FROM candidate_profile WHERE candidate_id = ?", (cid,))
    updates["updated_at"] = now_iso()
    sets = ", ".join(f"{k} = ?" for k in updates)
    with _repo.transaction() as conn:
        conn.execute(f"UPDATE candidate_profile SET {sets} WHERE candidate_id = ?", (*updates.values(), cid))
        return dict(conn.execute("SELECT * FROM candidate_profile WHERE candidate_id = ?", (cid,)).fetchone())


@router.put("/contacts/{contact_id}")
def update_contact(contact_id: str, req: ContactUpdateRequest, user=Depends(get_current_user)):
    cid = _cid(user)
    try:
        with _repo.transaction() as conn:
            row = _identity.assert_record_ownership(conn, "candidate_contacts", "contact_id", contact_id, cid)
            val = req.contact_value.strip() if req.contact_value is not None else row["contact_value"]
            label = req.link_label.strip() if req.link_label is not None else (row.get("link_label") or "")
            primary = (1 if req.is_primary else 0) if req.is_primary is not None else row["is_primary"]
            conn.execute(
                "UPDATE candidate_contacts SET contact_value = ?, link_label = ?, is_primary = ?, updated_at = ? WHERE contact_id = ? AND candidate_id = ?",
                (val, label, primary, now_iso(), contact_id, cid),
            )
            return dict(conn.execute("SELECT * FROM candidate_contacts WHERE contact_id = ?", (contact_id,)).fetchone())
    except CandidateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


@router.delete("/contacts/{contact_id}")
def delete_contact(contact_id: str, user=Depends(get_current_user)):
    cid = _cid(user)
    try:
        with _repo.transaction() as conn:
            _identity.assert_record_ownership(conn, "candidate_contacts", "contact_id", contact_id, cid)
            conn.execute("DELETE FROM candidate_contacts WHERE contact_id = ? AND candidate_id = ?", (contact_id, cid))
            return {"deleted": True}
    except CandidateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("/references")
def list_references(user=Depends(get_current_user)):
    cid = _cid(user)
    return {"items": _repo.fetch_all("SELECT * FROM candidate_references WHERE candidate_id = ? ORDER BY created_at DESC", (cid,))}


@router.post("/references")
def create_reference(req: ReferenceRequest, user=Depends(get_current_user)):
    name = (req.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Reference name is required")
    rtype = req.reference_type if req.reference_type in ("professional", "personal") else "professional"
    cid = _cid(user)
    rid = f"ref_{uuid.uuid4().hex[:12]}"
    now = now_iso()
    with _repo.transaction() as conn:
        conn.execute(
            """
            INSERT INTO candidate_references (
                reference_id, candidate_id, reference_type, name, designation, company,
                relationship, email, phone_country_code, phone_number, notes,
                verification_status, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'UNVERIFIED', ?, ?)
            """,
            (
                rid, cid, rtype, name, req.designation.strip(), req.company.strip(),
                req.relationship.strip(), req.email.strip(), req.phone_country_code.strip(),
                req.phone_number.strip(), req.notes.strip(), now, now,
            ),
        )
        return dict(conn.execute("SELECT * FROM candidate_references WHERE reference_id = ?", (rid,)).fetchone())


@router.put("/references/{reference_id}")
def update_reference(reference_id: str, req: ReferenceRequest, user=Depends(get_current_user)):
    name = (req.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Reference name is required")
    rtype = req.reference_type if req.reference_type in ("professional", "personal") else "professional"
    cid = _cid(user)
    try:
        with _repo.transaction() as conn:
            _identity.assert_record_ownership(conn, "candidate_references", "reference_id", reference_id, cid)
            conn.execute(
                """
                UPDATE candidate_references
                SET reference_type = ?, name = ?, designation = ?, company = ?, relationship = ?,
                    email = ?, phone_country_code = ?, phone_number = ?, notes = ?, updated_at = ?
                WHERE reference_id = ? AND candidate_id = ?
                """,
                (
                    rtype, name, req.designation.strip(), req.company.strip(), req.relationship.strip(),
                    req.email.strip(), req.phone_country_code.strip(), req.phone_number.strip(),
                    req.notes.strip(), now_iso(), reference_id, cid,
                ),
            )
            return dict(conn.execute("SELECT * FROM candidate_references WHERE reference_id = ?", (reference_id,)).fetchone())
    except CandidateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


@router.delete("/references/{reference_id}")
def delete_reference(reference_id: str, user=Depends(get_current_user)):
    cid = _cid(user)
    try:
        with _repo.transaction() as conn:
            _identity.assert_record_ownership(conn, "candidate_references", "reference_id", reference_id, cid)
            conn.execute("DELETE FROM candidate_references WHERE reference_id = ? AND candidate_id = ?", (reference_id, cid))
            return {"deleted": True}
    except CandidateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


@router.put("/education/reorder")
def reorder_education(req: ReorderRequest, user=Depends(get_current_user)):
    cid = _cid(user)
    with _repo.transaction() as conn:
        for idx, rid in enumerate(req.ordered_ids):
            conn.execute(
                "UPDATE education_records SET display_order = ? WHERE record_id = ? AND candidate_id = ?",
                (idx, rid, cid),
            )
    return {"reordered": len(req.ordered_ids)}


@router.put("/employment/reorder")
def reorder_employment(req: ReorderRequest, user=Depends(get_current_user)):
    cid = _cid(user)
    with _repo.transaction() as conn:
        for idx, rid in enumerate(req.ordered_ids):
            conn.execute(
                "UPDATE employment_records SET display_order = ? WHERE record_id = ? AND candidate_id = ?",
                (idx, rid, cid),
            )
    return {"reordered": len(req.ordered_ids)}


@router.put("/documents/{doc_id}/primary")
def set_primary_document(doc_id: str, user=Depends(get_current_user)):
    cid = _cid(user)
    try:
        with _repo.transaction() as conn:
            row = _identity.assert_record_ownership(conn, "document_references", "doc_id", doc_id, cid)
            conn.execute(
                "UPDATE document_references SET is_primary = 0 WHERE candidate_id = ? AND doc_type = ?",
                (cid, row["doc_type"]),
            )
            conn.execute(
                "UPDATE document_references SET is_primary = 1, updated_at = ? WHERE doc_id = ? AND candidate_id = ?",
                (now_iso(), doc_id, cid),
            )
            return dict(conn.execute("SELECT * FROM document_references WHERE doc_id = ?", (doc_id,)).fetchone())
    except CandidateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("/documents/{doc_id}/download")
def download_document(doc_id: str, user=Depends(get_current_user)):
    cid = _cid(user)
    try:
        with _repo.transaction() as conn:
            row = _identity.assert_record_ownership(conn, "document_references", "doc_id", doc_id, cid)
    except CandidateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    ref = str(row.get("secure_storage_ref") or "")
    prefix = f"local_private://{cid}/"
    if not ref.startswith(prefix):
        raise HTTPException(status_code=404, detail="Document binary not available on local storage")
    safe_name = Path(ref[len(prefix):]).name
    base_dir = (PRIVATE_UPLOADS_DIR / cid).resolve()
    target = (base_dir / safe_name).resolve()
    if base_dir not in target.parents or not target.exists():
        raise HTTPException(status_code=404, detail="Document file not found")
    return FileResponse(path=str(target), filename=row.get("original_filename") or safe_name, media_type=row.get("mime_type") or "application/octet-stream")


@router.post("/documents/upload-video")
async def upload_showcase_video(file: UploadFile = File(...), user=Depends(get_current_user)):
    cid = _cid(user)
    orig_name = Path(file.filename or "video.mp4").name
    ext = Path(orig_name).suffix.lower()
    if ext not in _VIDEO_EXTS:
        raise HTTPException(status_code=400, detail=f"Unsupported video format '{ext}'. Allowed: {sorted(_VIDEO_EXTS)}")
    safe_name = f"{uuid.uuid4().hex}{ext}"
    user_dir = (PRIVATE_UPLOADS_DIR / cid).resolve()
    base_dir = PRIVATE_UPLOADS_DIR.resolve()
    if base_dir not in user_dir.parents:
        raise HTTPException(status_code=400, detail="Invalid storage path")
    user_dir.mkdir(parents=True, exist_ok=True)
    target = (user_dir / safe_name).resolve()
    if user_dir not in target.parents:
        raise HTTPException(status_code=400, detail="Path traversal blocked")

    total = 0
    hasher = hashlib.sha256()
    try:
        with target.open("wb") as out:
            while True:
                chunk = await file.read(_VIDEO_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > _VIDEO_MAX_BYTES:
                    out.close()
                    target.unlink(missing_ok=True)
                    raise HTTPException(status_code=400, detail="Video exceeds 500 MB limit")
                hasher.update(chunk)
                out.write(chunk)
    except HTTPException:
        raise
    except Exception as exc:
        target.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"Streaming upload failed: {exc}")
    if total == 0:
        target.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="Uploaded video is empty")

    return _doc_svc.register_document(
        user["user_id"],
        document_type="other",
        original_filename=orig_name,
        secure_storage_ref=f"local_private://{cid}/{safe_name}",
        content_type=file.content_type or "video/mp4",
        storage_backend="local_private",
        role_track="showcase_video",
        sha256_hash=hasher.hexdigest(),
        is_primary=False,
    )


@router.put("/work-preferences-ext")
def update_work_prefs_ext(req: WorkPrefsExtRequest, user=Depends(get_current_user)):
    cid = _cid(user)
    now = now_iso()
    with _repo.transaction() as conn:
        existing = conn.execute("SELECT * FROM candidate_availability WHERE candidate_id = ?", (cid,)).fetchone()
        if not existing:
            conn.execute(
                "INSERT INTO candidate_availability (availability_id, candidate_id, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (f"avail_{uuid.uuid4().hex[:12]}", cid, now, now),
            )
        updates: dict[str, Any] = {}
        for k in ("security_clearance", "willing_to_relocate", "willing_to_travel", "drivers_license", "background_check_consent", "drug_test_consent"):
            val = getattr(req, k)
            if val is not None:
                updates[k] = val.strip()
        if req.no_work_authorization is not None:
            updates["no_work_authorization"] = 1 if req.no_work_authorization else 0
        if updates:
            updates["updated_at"] = now
            sets = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE candidate_availability SET {sets} WHERE candidate_id = ?", (*updates.values(), cid))
        return dict(conn.execute("SELECT * FROM candidate_availability WHERE candidate_id = ?", (cid,)).fetchone())


@router.delete("/demographics")
def withdraw_demographics(user=Depends(get_current_user)):
    cid = _cid(user)
    with _repo.transaction() as conn:
        conn.execute(
            "UPDATE candidate_onboarding_state SET eeo_declarations_json = '{}', updated_at = ? WHERE candidate_id = ?",
            (now_iso(), cid),
        )
    return {"cleared": True, "eeo_declarations": {}}


@router.get("/completion")
def get_profile_completion(user=Depends(get_current_user)):
    """Dynamic component completeness based on persisted data (no hardcoded percentage)."""
    cid = _cid(user)
    with _repo.transaction() as conn:
        prof = dict(conn.execute("SELECT * FROM candidate_profile WHERE candidate_id = ?", (cid,)).fetchone() or {})
        cnt_email = conn.execute("SELECT COUNT(*) FROM candidate_contacts WHERE candidate_id = ? AND contact_type IN ('email','alt_email')", (cid,)).fetchone()[0]
        cnt_phone = conn.execute("SELECT COUNT(*) FROM candidate_contacts WHERE candidate_id = ? AND contact_type IN ('phone','alt_phone')", (cid,)).fetchone()[0]
        cnt_addr = conn.execute("SELECT COUNT(*) FROM candidate_addresses WHERE candidate_id = ?", (cid,)).fetchone()[0]
        cnt_edu = conn.execute("SELECT COUNT(*) FROM education_records WHERE candidate_id = ?", (cid,)).fetchone()[0]
        cnt_emp = conn.execute("SELECT COUNT(*) FROM employment_records WHERE candidate_id = ?", (cid,)).fetchone()[0]
        cnt_skill = conn.execute("SELECT COUNT(*) FROM candidate_skill_evidence WHERE candidate_id = ?", (cid,)).fetchone()[0]
        cnt_doc = conn.execute("SELECT COUNT(*) FROM document_references WHERE candidate_id = ? AND doc_type = 'resume'", (cid,)).fetchone()[0]
        cnt_comp = conn.execute("SELECT COUNT(*) FROM candidate_compensation WHERE candidate_id = ?", (cid,)).fetchone()[0]
        cnt_avail = conn.execute("SELECT COUNT(*) FROM candidate_availability WHERE candidate_id = ?", (cid,)).fetchone()[0]
        cnt_links = conn.execute("SELECT COUNT(*) FROM candidate_contacts WHERE candidate_id = ? AND contact_type IN ('linkedin','github','portfolio','other')", (cid,)).fetchone()[0]
        cnt_refs = conn.execute("SELECT COUNT(*) FROM candidate_references WHERE candidate_id = ?", (cid,)).fetchone()[0]

    components = {
        "personal": bool((prof.get("first_name") or prof.get("full_name")) and (cnt_email or prof.get("email")) and (cnt_phone or prof.get("phone_number")) and cnt_addr),
        "profile_info": bool((prof.get("headline") or prof.get("about_you")) and cnt_skill >= 1),
        "education_or_experience": bool(cnt_edu >= 1 or cnt_emp >= 1),
        "documents": bool(cnt_doc >= 1),
        "work_preferences": bool(cnt_comp >= 1 or cnt_avail >= 1),
        "links": bool(cnt_links >= 1),
    }
    completed = sum(1 for v in components.values() if v)
    total = len(components)
    return {
        "candidate_id": cid,
        "components": components,
        "completed_components": completed,
        "total_components": total,
        "completion_ratio": round(completed / total, 2) if total else 0.0,
        "optional_counts": {
            "references": cnt_refs,
            "education_records": cnt_edu,
            "employment_records": cnt_emp,
        },
        "note": "Optional references, showcase video, and demographics never block completion. Final UI weighting pending C3 review.",
    }
