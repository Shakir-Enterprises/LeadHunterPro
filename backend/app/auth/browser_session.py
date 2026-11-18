"""Same-origin browser sessions without exposing credentials to JavaScript."""
from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response

from app.core.config import settings

SESSION_COOKIE_NAME = "__Host-leadhunter-session"
SESSION_HOURS = 8


def browser_session_requested(request: Request) -> bool:
    return request.headers.get("X-LeadHunter-Session") == "cookie"


def require_browser_origin(request: Request) -> None:
    configured = urlsplit(settings.PUBLIC_BASE_URL)
    if configured.scheme != "https" or not configured.hostname or configured.username or configured.password:
        raise HTTPException(503, "Browser sessions need a trusted HTTPS public origin.")
    expected = f"https://{configured.netloc}"
    if request.headers.get("Origin") != expected or request.headers.get("X-LeadHunter-Request") != "1":
        raise HTTPException(403, "This browser request must originate from the trusted website.")


def set_browser_cookie(response: Response, token: str) -> None:
    lifetime = max(1, min(SESSION_HOURS, settings.AUTH_TOKEN_EXPIRE_HOURS)) * 3600
    response.set_cookie(SESSION_COOKIE_NAME, token, max_age=lifetime, path="/", secure=True,
                        httponly=True, samesite="lax")
    response.headers["Cache-Control"] = "no-store"


def clear_browser_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE_NAME, path="/", secure=True, httponly=True, samesite="lax")
    response.headers["Cache-Control"] = "no-store"
