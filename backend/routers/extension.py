"""Chrome Extension Connection & Session Lifecycle API routes (SJA-004B)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel

from auth import get_current_user
from candidate.extension_service import ExtensionConnectionService
from candidate.services import CandidateError, CandidateIdentityService

router = APIRouter(prefix="/api/extension", tags=["extension"])
_ext_svc = ExtensionConnectionService()
_identity_svc = CandidateIdentityService()


class CompleteConnectRequest(BaseModel):
    handoff_code: str
    browser_info: str = "Chrome Extension"


class DisconnectRequest(BaseModel):
    session_id: str | None = None


def _require_ext_session(authorization: str | None = Header(default=None)):
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Extension Bearer token required")
    tok = authorization.split(" ", 1)[1].strip()
    try:
        return _ext_svc.authenticate_extension_token(tok, update_heartbeat=True)
    except CandidateError as exc:
        raise HTTPException(status_code=401 if exc.status_code == 403 else exc.status_code, detail=str(exc))


@router.post("/connect/request")
def api_request_extension_connect(user=Depends(get_current_user)):
    try:
        return _ext_svc.request_handoff_code(user["user_id"])
    except CandidateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


@router.post("/connect/complete")
def api_complete_extension_connect(req: CompleteConnectRequest):
    try:
        return _ext_svc.complete_connection(req.handoff_code, browser_info=req.browser_info)
    except CandidateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("/status")
def api_extension_status(user=Depends(get_current_user)):
    try:
        return _ext_svc.get_status(user["user_id"])
    except CandidateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


@router.post("/disconnect")
def api_extension_disconnect(req: DisconnectRequest | None = None, user=Depends(get_current_user)):
    try:
        sid = req.session_id if req else None
        return _ext_svc.disconnect(user["user_id"], session_id=sid)
    except CandidateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


@router.post("/heartbeat")
def api_extension_heartbeat(ext_sess=Depends(_require_ext_session)):
    return ext_sess


@router.get("/me")
def api_extension_me(ext_sess=Depends(_require_ext_session)):
    profile = _identity_svc.get_or_create_profile(ext_sess["user_id"])
    return {
        "session_id": ext_sess["session_id"],
        "user_id": ext_sess["user_id"],
        "email": ext_sess["email"],
        "full_name": ext_sess["full_name"],
        "candidate_id": profile["candidate_id"],
        "profile_status": profile.get("profile_status", "INCOMPLETE"),
    }
