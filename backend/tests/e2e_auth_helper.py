"""Reusable browser UI authentication helper for Smart Job Autopilot E2E tests.

Reads non-secret account metadata from ``backend/tests/e2e_test_account.json``
and the secret password from gitignored ``backend/.env.test.local``.
Never prints, logs, or returns the password.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

TESTS_DIR = Path(__file__).resolve().parent
BACKEND_DIR = TESTS_DIR.parent
ACCOUNT_CONFIG_PATH = TESTS_DIR / "e2e_test_account.json"
SECRET_ENV_PATH = BACKEND_DIR / ".env.test.local"


def load_test_account_meta() -> dict[str, Any]:
    if not ACCOUNT_CONFIG_PATH.exists():
        raise FileNotFoundError(f"Missing non-secret E2E account config: {ACCOUNT_CONFIG_PATH}")
    return json.loads(ACCOUNT_CONFIG_PATH.read_text(encoding="utf-8"))


def _load_secret_password() -> str:
    if not SECRET_ENV_PATH.exists():
        raise FileNotFoundError(f"Missing local secret env file: {SECRET_ENV_PATH}")
    for raw_line in SECRET_ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        if key.strip() == "TEST_ACCOUNT_PASSWORD":
            return val.strip()
    raise KeyError("TEST_ACCOUNT_PASSWORD not found in backend/.env.test.local")


def login_via_ui(page: Any, timeout_ms: int = 15000) -> dict[str, Any]:
    """Authenticate ``page`` through the actual Smart Job Autopilot login UI.

    Returns non-secret account metadata after verifying the signed-in identity.
    """
    meta = load_test_account_meta()
    base_url = str(meta.get("TEST_BASE_URL") or "http://127.0.0.1:5173").rstrip("/")
    email = str(meta["TEST_ACCOUNT_EMAIL"])
    password = _load_secret_password()

    page.goto(base_url, wait_until="domcontentloaded", timeout=timeout_ms)

    # Already signed in with the expected test account?
    body_text = page.locator("body").inner_text(timeout=timeout_ms)
    if email in body_text:
        return meta

    # Navigate from Landing Page to Login form if Sign In button is visible
    sign_in_btn = page.get_by_role("button", name="Sign In").first
    if sign_in_btn.is_visible(timeout=5000):
        sign_in_btn.click()

    # Fill login form and submit
    id_input = page.locator('input[type="text"], input[type="email"]').first
    pw_input = page.locator('input[type="password"]').first
    id_input.fill(email)
    pw_input.fill(password)

    submit_btn = page.locator('button[type="submit"]').first
    submit_btn.click()

    # Verify authenticated identity appears in the UI
    page.get_by_text(email, exact=False).first.wait_for(state="visible", timeout=timeout_ms)
    return meta
