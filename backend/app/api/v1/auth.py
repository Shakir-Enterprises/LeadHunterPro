"""Auth API — signup, login, password reset, me.

All endpoints are PUBLIC (no token required) except GET /me.
"""

from __future__ import annotations

import logging
import re

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, field_validator

from app.auth.activity import get_activity
from app.auth.dependencies import get_current_user
from app.auth.jwt import create_access_token
from app.auth.models import User, UserStore
from app.auth.browser_session import (SESSION_HOURS, browser_session_requested,
                                     clear_browser_cookie, require_browser_origin, set_browser_cookie)
from app.auth.security import (INVALID_RESET_MESSAGE, RESET_MESSAGE, ThrottleRule,
                               dummy_password_check, get_security_store, validate_password)

logger = logging.getLogger(__name__)

class SecretSafeRoute(APIRoute):
    """Validation errors must never return submitted login/recovery secrets."""
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await original(request)
            except RequestValidationError as exc:
                errors = [{key: value for key, value in error.items() if key in {"type", "loc", "msg"}}
                          for error in exc.errors()]
                raise RequestValidationError(errors) from None
        return handle


router = APIRouter(prefix="/auth", tags=["Auth"], route_class=SecretSafeRoute)

_store: UserStore | None = None


def _get_store() -> UserStore:
    global _store
    if _store is None:
        _store = UserStore()
    return _store


# ---------------------------------------------------------------------------
# Request / Response schemas
# ---------------------------------------------------------------------------

class SignupRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=30)
    email: str = Field(..., min_length=5, max_length=100)
    password: str = Field(..., min_length=12, max_length=100)
    name: str = Field("", max_length=100)
    #: P3 signup question — which vertical is this account for?
    #: "emails" | "phones" | "both" (default both; anything else -> both).
    category: str = Field("both", max_length=10)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return ForgotPasswordRequest.validate_email(value)

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 3:
            raise ValueError("Username must contain at least 3 characters.")
        if value.casefold() == "shared":
            raise ValueError("Choose a different username.")
        return value


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=1, max_length=256)


class ForgotPasswordRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=254)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        value = value.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError("Enter a valid email address.")
        return value


class ResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=20, max_length=200)
    new_password: str = Field(..., min_length=12, max_length=100)


class AuthOut(BaseModel):
    user_id: str
    username: str
    name: str = ""
    is_admin: bool = False
    category: str = "both"
    token: str


class MeOut(BaseModel):
    user_id: str
    username: str
    name: str = ""
    email: str
    is_admin: bool
    category: str = "both"


def _client_ip(request: Request) -> str:
    # Only the ASGI server's verified client address is used. Forwarded
    # headers from arbitrary callers cannot pick a fresh throttle identity.
    return request.client.host if request.client else "unknown"


def _throttle(store: UserStore, rules: list[ThrottleRule]) -> None:
    retry = get_security_store(store).reserve(rules)
    if retry:
        raise HTTPException(429, "Too many attempts. Try again later.", headers={"Retry-After": str(retry)})


def _auth_result(user: User, store: UserStore, request: Request, response: Response,
                 *, credential_epoch: int | None = None) -> AuthOut:
    cookie_mode = browser_session_requested(request)
    if cookie_mode:
        require_browser_origin(request)
    epoch = credential_epoch if credential_epoch is not None else get_security_store(store).verified_credential_epoch(user.id, user.password_hash)
    if epoch is None:
        raise HTTPException(401, "Credentials changed. Sign in again.")
    token = create_access_token(
        user.id, user.is_admin, username=user.username, name=user.name,
        category=user.category, credential_epoch=epoch,
        expires_hours=SESSION_HOURS if cookie_mode else None,
    )
    response.headers["Cache-Control"] = "no-store"
    if cookie_mode:
        set_browser_cookie(response, token)
    return AuthOut(user_id=user.id, username=user.username, name=user.name,
                   is_admin=user.is_admin, category=user.category, token="" if cookie_mode else token)


def _deliver_password_reset(store: UserStore, email: str, token: str) -> None:
    try:
        from app.auth.reset_email import send_password_reset_email
        send_password_reset_email(email=email, token=token)
        logger.info("Password reset email accepted by transport")
    except Exception as exc:
        get_security_store(store).invalidate_reset(token)
        # Do not log recovery secrets, recipient addresses or transport errors
        # that could contain credentials. Delivery failure stays neutral.
        logger.warning("Password reset email delivery failed (%s)", type(exc).__name__)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.post("/signup", response_model=AuthOut, status_code=201)
def signup(body: SignupRequest, request: Request, response: Response) -> AuthOut:
    """Register a new user account."""
    store = _get_store()
    if browser_session_requested(request):
        require_browser_origin(request)
    _throttle(store, [ThrottleRule("signup-ip", _client_ip(request), 10, 3600)])
    try:
        validate_password(body.password, username=body.username, email=body.email)
        ForgotPasswordRequest.validate_email(body.email)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    try:
        user = store.create(
            username=body.username,
            email=body.email,
            password=body.password,
            name=body.name,
            category=body.category,
        )
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e

    logger.info("Signup: user %s created (category=%s)", user.username, user.category)
    get_activity().record(user.id, user.username, "signup")
    return _auth_result(user, store, request, response)


@router.post("/login", response_model=AuthOut)
def login(body: LoginRequest, request: Request, response: Response) -> AuthOut:
    """Authenticate and return a JWT token."""
    store = _get_store()
    if browser_session_requested(request):
        require_browser_origin(request)
    pair = _client_ip(request) + "\n" + body.username.strip().casefold()
    _throttle(store, [ThrottleRule("login-ip", _client_ip(request), 30, 300),
                      ThrottleRule("login-account", body.username.strip().lower(), 10, 300),
                      ThrottleRule("login-pair", pair, 5, 300)])
    user = store.get_by_username(body.username)
    if user is None or user.username == "shared":
        dummy_password_check(body.password)
        user = None
    else:
        try:
            user = store.verify_password(body.username, body.password)
        except (ValueError, TypeError):
            dummy_password_check(body.password)
            user = None
    if user is not None and not get_security_store(store).account_active(user.id):
        user = None
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid username or password")

    get_security_store(store).clear_throttle("login-pair", pair)
    logger.info("Login: user %s", user.username)
    get_activity().record(user.id, user.username, "login")
    return _auth_result(user, store, request, response)


@router.post("/forgot-password", status_code=202)
def forgot_password(body: ForgotPasswordRequest, request: Request, response: Response,
                    background_tasks: BackgroundTasks) -> dict:
    from app.auth.reset_email import reset_mail_available
    if not reset_mail_available():
        raise HTTPException(503, "Password recovery email is not configured. Contact your administrator.")
    store = _get_store()
    security = get_security_store(store)
    _throttle(store, [ThrottleRule("forgot-ip", _client_ip(request), 10, 900),
                      ThrottleRule("forgot-email", body.email, 3, 900)])
    user = store.get_by_email(body.email)
    if user is not None and user.username != "shared" and security.account_active(user.id):
        token = security.issue_reset(user.id, user.password_hash, email=user.email)
        if token is not None:
            background_tasks.add_task(_deliver_password_reset, store, user.email, token)
    response.headers["Cache-Control"] = "no-store"
    return {"success": True, "message": RESET_MESSAGE}


@router.post("/reset-password")
def reset_password(body: ResetPasswordRequest, request: Request, response: Response) -> dict:
    """Only a valid email-delivered, expiring one-use proof can reset a password."""
    store = _get_store()
    _throttle(store, [ThrottleRule("reset-ip", _client_ip(request), 20, 900)])
    try:
        user_id = get_security_store(store).consume_reset(body.token, body.new_password)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if user_id is None:
        raise HTTPException(400, INVALID_RESET_MESSAGE)
    clear_browser_cookie(response)
    user = store.get_by_id(user_id)
    if user is not None:
        get_activity().record(user.id, user.username, "password-reset")
    return {"success": True, "message": "Password updated"}


@router.post("/session", response_model=AuthOut)
def migrate_browser_session(request: Request, response: Response,
                            user: User = Depends(get_current_user)) -> AuthOut:
    """Exchange an already verified legacy bearer for a browser-only cookie."""
    if not request.headers.get("Authorization", "").startswith("Bearer ") or not browser_session_requested(request):
        raise HTTPException(401, "A valid existing bearer session is required.")
    require_browser_origin(request)
    store = _get_store()
    epoch = get_security_store(store).migrate_session(user.id, request.state.auth_payload, user.password_hash)
    if epoch is None:
        raise HTTPException(401, "Session changed or expired. Sign in again.")
    return _auth_result(user, store, request, response, credential_epoch=epoch)


@router.get("/mode")
def auth_mode() -> dict:
    """PUBLIC — the frontend boot check: is the login page on or off?

    The admin can turn login auth off from the admin panel; the site then
    opens straight into the normal user UI.
    """
    from app.auth.settings import get_settings

    return {"auth_enabled": get_settings().auth_enabled(), "browser_session": "cookie"}


@router.get("/me", response_model=MeOut)
def me(request: Request, user: User = Depends(get_current_user)) -> MeOut:
    """Return the current authenticated user's info."""
    if not getattr(request.state, "auth_payload", None):
        raise HTTPException(401, "Sign in to view your account.")
    return MeOut(
        user_id=user.id,
        username=user.username,
        name=user.name,
        email=user.email,
        is_admin=user.is_admin,
        category=user.category,
    )


@router.post("/logout")
def logout(request: Request, response: Response, user: User = Depends(get_current_user)) -> dict:
    """Revoke this session and clear its browser cookie."""
    payload = getattr(request.state, "auth_payload", None)
    if payload is not None:
        get_security_store(_get_store()).revoke_session(user.id, payload)
    clear_browser_cookie(response)
    logger.info("Logout: user %s", user.username)
    get_activity().record(user.id, user.username, "logout")
    return {"success": True}
