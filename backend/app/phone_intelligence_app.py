"""Small independent phone-facts service; no harvesting or campaign workers.

Uses the same JWT, user store, ownership checks and phone access gates as the
main app. Allows shipping phone intelligence without interrupting research.
"""
from fastapi import Depends, FastAPI
from app.api.v1.phone_intelligence import router

app = FastAPI(title="LeadHunter phone intelligence", docs_url=None, redoc_url=None, openapi_url=None)
try:
    from app.auth.vertical_access import require_phone_access
except ModuleNotFoundError as exc:
    if exc.name != "app.auth.vertical_access":
        raise
    # Source tenant build carries the gates directly on the phone router.
    app.include_router(router, prefix="/api/v1")
else:
    app.include_router(router, prefix="/api/v1", dependencies=[Depends(require_phone_access)])
