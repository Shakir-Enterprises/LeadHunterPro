"""Product access follows the account's persisted signup category."""

from fastapi import Depends, HTTPException

from app.auth.dependencies import get_current_user
from app.auth.models import User


def is_phone_only(user: User) -> bool:
    return not user.is_admin and user.category == "phones"


def require_phone_access(user: User = Depends(get_current_user)) -> User:
    if user.is_admin or user.category in ("phones", "both"):
        return user
    raise HTTPException(status_code=403, detail="Phones access is not enabled for this account")


def require_email_access(user: User = Depends(get_current_user)) -> User:
    if user.is_admin or user.category in ("emails", "both"):
        return user
    raise HTTPException(status_code=403, detail="This account has Phones access only")
