"""Owned phone leads only; uses the same request store and access gate as phones."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from app.api.v1 import phones
from app.auth.models import User
from app.phones.intelligence import jobs

gate = getattr(phones, "require_isolated_phones", None)
router = APIRouter(prefix="/phones", tags=["Phone intelligence"],
                   dependencies=[Depends(gate("phones"))] if gate else [])


def tenant_context(request: Request, user: User = Depends(phones.require_phone_category)):
    # Legacy production is single tenant. Source builds use the phone API's
    # membership-checked tenant resolver and isolated-store factory.
    resolver = getattr(phones, "phone_tenant_id", None)
    return resolver(request, user) if resolver else None


def owned(lead_id, user, tenant):
    factory = getattr(phones, "_store_for", None)
    store = factory(user, tenant) if factory else phones._store
    if hasattr(store, "_owned_lead"):
        lead = store._owned_lead(lead_id, user.id, tenant) if factory else store._owned_lead(lead_id, user.id)
    else:
        # PostgreSQL reader is tenant-bound through list_owned and RLS.
        lead = next((l for l in store.list_owned(user.id, limit=5000, tenant_id=tenant)
                     if int(l["id"]) == lead_id), None)
    if not lead:
        raise HTTPException(status_code=404, detail="This phone lead is not on your sheet.")
    return lead


class StartIn(BaseModel):
    retry: bool = False


@router.get("/leads/{lead_id}/research")
def read(lead_id: int, user: User = Depends(phones.require_phone_category),
         tenant=Depends(tenant_context)):
    lead = owned(lead_id, user, tenant)
    return jobs.get([tenant, str(user.id)], lead)


@router.post("/leads/{lead_id}/research")
def start(lead_id: int, body: StartIn, user: User = Depends(phones.require_phone_category),
          tenant=Depends(tenant_context)):
    lead = owned(lead_id, user, tenant)
    return jobs.start([tenant, str(user.id)], lead, retry=body.retry)
