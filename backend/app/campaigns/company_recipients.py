"""Source-backed company contacts usable by campaigns without another AI crawl."""
from __future__ import annotations

from copy import deepcopy
from urllib.parse import urlparse

from app.lead_research.models import AIEvidence, PersonFindings
from app.lead_research.company_emails import usable_company_contact


def company_recipients(dossier, blocked=()):
    """Keep each recipient's identity separate from the original contact."""
    blocked = set(blocked)
    seen = {dossier.email.strip().lower()}
    yield dossier
    domain = (dossier.refined_domain or dossier.domain).lower().removeprefix("www.")
    for contact in dossier.company.other_emails:
        email = str(contact.get("email", "")).strip().lower()
        source = str(contact.get("source_url", ""))
        host = (urlparse(source).hostname or "").lower().removeprefix("www.")
        if email in seen or email in blocked or not usable_company_contact(contact, domain):
            continue
        seen.add(email)
        recipient = deepcopy(dossier)
        recipient.email = email
        recipient.person = PersonFindings()
        # Intent/timing may describe the primary person. Share company facts,
        # never another person's claims, phone, LinkedIn, or opening line.
        recipient.intent = type(dossier.intent)()
        recipient.timing = type(dossier.timing)()
        recipient.signal_intelligence = {}
        recipient.company.other_emails = []
        identity_source = str(contact.get("attribution_source_url", ""))
        identity_host = (urlparse(identity_source).hostname or "").lower().removeprefix("www.")
        if (contact.get("attribution_status") == "confirmed"
                and contact.get("mailbox_type") == "person"
                and contact.get("person_name") and contact.get("evidence_quote")
                and urlparse(identity_source).scheme in ("http", "https")
                and (identity_host == domain or identity_host.endswith("." + domain)
                     or identity_host == host)):
            recipient.person = PersonFindings(
                name=contact["person_name"], role=contact.get("person_role", ""), bound=True,
                evidence=[AIEvidence(claim=contact["evidence_quote"], source_url=identity_source,
                                     source_type=contact.get("source_type", "website"),
                                     source_note="Public company contact")],
            )
        recipient.sources_checked = list(dict.fromkeys([*recipient.sources_checked, source]))
        yield recipient


def resolve_company_recipient(store, email: str, user_id: str, *, include_legacy=False):
    """Resolve an extra email only through a dossier visible to this user."""
    email = email.strip().lower()
    if not user_id or not hasattr(store, "query_leads"):
        return None
    blocked = store.deleted_emails() | store.taken_by_others(user_id)
    if email in blocked:
        return None
    offset = 0
    while True:
        page, total = store.query_leads(user_id=user_id, is_admin=False,
            include_legacy=include_legacy, folder="*", recommendation=None,
            limit=500, offset=offset)
        for item in page:
            for recipient in company_recipients(item["dossier"], blocked):
                if recipient.email.lower() == email:
                    return recipient
        offset += len(page)
        if not page or offset >= total:
            return None
