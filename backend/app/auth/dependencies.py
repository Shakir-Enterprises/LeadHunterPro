"""FastAPI dependencies for auth — get_current_user, require_admin."""

from __future__ import annotations

from fastapi import Depends, HTTPException, Request

from app.auth import settings as auth_settings
from app.auth.jwt import decode_access_token
from app.auth.models import User, UserStore
from app.auth.browser_session import SESSION_COOKIE_NAME, require_browser_origin
from app.auth.security import get_security_store


def _user_store() -> UserStore:
    """Lazy singleton — same pattern as JobManager/LeadResearchStore."""
    if not hasattr(_user_store, "_instance"):
        _user_store._instance = UserStore()  # type: ignore[attr-defined]
    return _user_store._instance


def get_current_user(request: Request) -> User:
    """Extract and validate JWT from Authorization header.

    Returns the User if valid. Raises 401 if missing/invalid/expired —
    UNLESS login auth is OFF (the admin toggle): then token-less visitors run
    as the shared account, so the site opens straight into the normal user
    UI. A valid token always wins, so an admin session keeps working while
    the site is open.
    """
    auth_header = request.headers.get("Authorization", "")
    cookie = request.cookies.get(SESSION_COOKIE_NAME, "")
    if auth_header or cookie:
        cookie_auth = not auth_header
        token = cookie if cookie_auth else auth_header[7:] if auth_header.startswith("Bearer ") else ""
        payload = decode_access_token(token)
        if payload is not None:
            user_id = payload.get("sub", "")
            store = _user_store()
            user = store.get_by_id(user_id)
            security = get_security_store(store)
            if user is not None and security.session_is_current(user_id, payload):
                if cookie_auth and request.method not in {"GET", "HEAD", "OPTIONS"}:
                    require_browser_origin(request)
                request.state.auth_payload = payload
                request.state.auth_cookie = cookie_auth
                return user
        # A supplied invalid credential must never downgrade to shared access.
        raise HTTPException(401, "Session is invalid or expired. Sign in again.")

    # No valid token. Open site? → shared account. Otherwise → 401.
    if not auth_settings.get_settings().auth_enabled():
        return _user_store().ensure_shared()

    raise HTTPException(
        status_code=401,
        detail="Not authenticated — provide Authorization: Bearer <token>",
    )


def require_admin(user: User = Depends(get_current_user)) -> User:
    """Require the current user to be an admin."""
    if not user.is_admin:
        raise HTTPException(
            status_code=403,
            detail="Admin access required",
        )
    return user
