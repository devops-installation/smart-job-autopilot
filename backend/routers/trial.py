"""Authenticated 7-Day Trial Entitlement API routes (SJA-004A)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from auth import get_current_user
from candidate.services import CandidateError
from candidate.trial_service import TrialEntitlementService

router = APIRouter(prefix="/api/trial", tags=["trial"])
_trial_svc = TrialEntitlementService()


@router.get("/status")
def get_trial_status(user=Depends(get_current_user)):
    try:
        return _trial_svc.get_status(user["user_id"])
    except CandidateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


@router.post("/activate")
def activate_trial(user=Depends(get_current_user)):
    try:
        return _trial_svc.activate_trial(user["user_id"])
    except CandidateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
