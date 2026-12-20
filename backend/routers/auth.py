"""Authentication & Extension Session API routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from auth import (
    authenticate_user,
    change_user_password,
    get_current_user,
    refresh_session,
    register_user,
    revoke_refresh_token,
)
from db import list_user_extension_sessions, register_extension_session

router = APIRouter(tags=["auth"])


class RegisterRequest(BaseModel):
    email: str
    username: str
    password: str
    confirm_password: str | None = None
    full_name: str = ""
    mobile_number: str = ""


class LoginRequest(BaseModel):
    identifier: str
    password: str
    device_name: str = "web"


class RefreshRequest(BaseModel):
    refresh_token: str
    device_name: str = "web"


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class ExtensionSessionRegisterRequest(BaseModel):
    session_id: str
    browser_info: str = "Chrome Extension"


@router.post("/auth/register")
def api_register(req: RegisterRequest):
    user = register_user(
        email=req.email,
        username=req.username,
        password=req.password,
        confirm_password=req.confirm_password,
        full_name=req.full_name,
        mobile_number=req.mobile_number,
        enforce_strong_policy=True,
    )
    return {"status": "registered", "user": user}


@router.post("/auth/login")
def api_login(req: LoginRequest):
    return authenticate_user(identifier=req.identifier, password=req.password, device_name=req.device_name)


@router.post("/auth/refresh")
def api_refresh(req: RefreshRequest):
    return refresh_session(req.refresh_token, device_name=req.device_name)


@router.post("/auth/logout")
def api_logout(req: RefreshRequest):
    revoke_refresh_token(req.refresh_token)
    return {"status": "logged_out"}


@router.get("/auth/me")
def api_me(user=Depends(get_current_user)):
    return {"user": user}


@router.post("/auth/change-password")
def api_change_password(req: ChangePasswordRequest, user=Depends(get_current_user)):
    change_user_password(user["user_id"], req.current_password, req.new_password)
    return {"status": "password_updated"}


@router.post("/extension/sessions/register")
def api_register_extension_session(req: ExtensionSessionRegisterRequest, user=Depends(get_current_user)):
    sess = register_extension_session(
        session_id=req.session_id,
        user_id=user["user_id"],
        browser_info=req.browser_info,
    )
    return {"status": "registered", "session": sess}


@router.get("/extension/sessions")
def api_list_extension_sessions(user=Depends(get_current_user)):
    return {"sessions": list_user_extension_sessions(user["user_id"])}
