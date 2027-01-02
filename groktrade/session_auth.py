"""HttpOnly session cookies for admin password login.

Password comes from TRADING_ADMIN_PASSWORD (owner-typed App Secret).
Any non-empty string is accepted — including symbols; no length/format rules.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Any

from fastapi import Request, Response

from groktrade import config

COOKIE_NAME = "grok_admin_session"
SESSION_TTL_SEC = 7 * 24 * 60 * 60  # 7 days


def admin_password() -> str:
    return config.admin_password()


def password_configured() -> bool:
    return bool(admin_password())


def password_matches(submitted: str) -> bool:
    """Exact UTF-8 byte match to TRADING_ADMIN_PASSWORD. No trim/case fold."""
    expected = admin_password()
    if expected == "" or submitted is None:
        return False
    if not isinstance(submitted, str):
        return False
    if submitted == "":
        return False
    # Exact bytes; digest so compare_digest stays constant-time across lengths.
    got_b = submitted.encode("utf-8")
    exp_b = expected.encode("utf-8")
    return hmac.compare_digest(hashlib.sha256(got_b).digest(), hashlib.sha256(exp_b).digest())


def _signing_key() -> bytes:
    material = (
        config.env("SETTINGS_ENCRYPTION_KEY")
        or admin_password()
        or config.env("CURSOR_APP_ID")
        or "local-dev-session"
    )
    return hashlib.sha256(f"session:{material}".encode("utf-8")).digest()


def mint_session_value() -> str:
    exp = int(time.time()) + SESSION_TTL_SEC
    nonce = secrets.token_urlsafe(24)
    body = f"{exp}.{nonce}"
    sig = hmac.new(_signing_key(), body.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def verify_session_value(value: str) -> bool:
    if not value or value.count(".") != 2:
        return False
    exp_s, nonce, sig = value.split(".", 2)
    try:
        exp = int(exp_s)
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    if not nonce or len(nonce) < 8:
        return False
    body = f"{exp_s}.{nonce}"
    expect = hmac.new(_signing_key(), body.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expect, sig):
        return False
    return True


def session_valid(request: Request) -> bool:
    if config.published() and not password_configured():
        return False
    raw = request.cookies.get(COOKIE_NAME) or ""
    return verify_session_value(raw)


def set_session_cookie(response: Response, request: Request) -> None:
    secure = config.published() or request.url.scheme == "https"
    response.set_cookie(
        key=COOKIE_NAME,
        value=mint_session_value(),
        httponly=True,
        secure=secure,
        samesite="lax",
        max_age=SESSION_TTL_SEC,
        path="/",
    )


def clear_session_cookie(response: Response, request: Request) -> None:
    secure = config.published() or request.url.scheme == "https"
    response.delete_cookie(key=COOKIE_NAME, path="/", secure=secure, httponly=True, samesite="lax")


def public_auth_status(request: Request) -> dict[str, Any]:
    configured = password_configured()
    return {
        "logged_in": configured and session_valid(request),
        "password_configured": configured,
    }
