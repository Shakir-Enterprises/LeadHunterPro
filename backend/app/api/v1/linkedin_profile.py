"""Authenticated public profile capture and user-visible text conversion."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from fastapi.responses import Response
import json
from app.auth.dependencies import get_current_user
from app.linkedin.profile_json import fetch_profile, snapshot

router = APIRouter(prefix="/linkedin", tags=["LinkedIn"], dependencies=[Depends(get_current_user)])


class ProfileIn(BaseModel):
    url: str = Field(max_length=2048)
    visible_text: str | None = Field(default=None, max_length=48000)


@router.post("/profile-json")
def capture_profile(body: ProfileIn):
    try:
        if body.visible_text is not None:
            return snapshot(body.url, body.visible_text, method="user_visible_text")
        return fetch_profile(body.url)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/profile-json/download")
def download_profile(body: ProfileIn):
    packet = capture_profile(body)
    return Response(json.dumps(packet, ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="linkedin-profile.json"'})
