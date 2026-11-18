"""Additional company contacts from fetched, attributable public evidence."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from app.email.email_cleaner import EMAIL_CLEAN_PATTERN, clean_emails
from app.lead_research.company_contacts import default_identity
from app.lead_research.contact_sources import host, linked_profiles, on_domain, page_blocks, profile_url, records
from app.lead_research.grounding import canonical_url


def addresses(text: str) -> list[str]:
    return clean_emails(EMAIL_CLEAN_PATTERN.findall(text))


def contact_purpose(email: str, contact_type: str = "") -> str:
    local = email.split("@", 1)[0].lower().split("+", 1)[0]
    if local in {"jobs", "careers", "hr", "hiring", "recruitment", "recruiting"} or re.search(r"\b(?:jobs|careers|hiring|recruitment|recruiting)\b", contact_type, re.I):
        return "employment"
    if local in {"press", "media", "pr"} or re.search(r"\b(?:press|media)\b", contact_type, re.I):
        return "media"
    if local in {"bids", "bid", "estimating", "estimate", "estimation", "bidding", "procurement", "purchasing"}:
        return "bids"
    return "general" if default_identity(email)["mailbox_type"] == "generic" else "unknown"


def usable_company_contact(contact: dict, domain: str) -> bool:
    """The same company/source checks used for campaign recipient resolution."""
    email = str(contact.get("email", "")).strip().lower()
    source = str(contact.get("source_url", ""))
    domain = domain.lower().removeprefix("www.")
    if not domain or addresses(email) != [email] or not canonical_url(source):
        return False
    if contact.get("contact_purpose") in {"employment", "media"}:
        return False
    mail_domain = email.rsplit("@", 1)[-1]
    own_mail = mail_domain == domain or mail_domain.endswith("." + domain)
    own_page = on_domain(source, domain)
    if own_page and own_mail:
        return True
    if contact.get("company_domain") != domain:
        return False
    binding = contact.get("company_binding")
    if own_page and binding == "official_schema":
        return bool(contact.get("company_evidence_quote"))
    return bool(own_mail and profile_url(source) and binding in {"website_link", "public_profile"})


def company_emails(content: str, domain: str, primary_email: str = "") -> list[dict]:
    """Capture exact published inboxes, bound to their company and source.

    Own-domain inboxes use own pages or company-bound public profiles. Other
    inbox domains require the official site's explicit organization schema.
    Search snippets, AI guesses, arbitrary social pages and agency emails are
    never contact evidence. Department addresses remain labeled for review.
    """
    domain = domain.lower().removeprefix("www.")
    if not domain:
        return []
    linked = {canonical_url(url) for url in linked_profiles(content, domain)}
    by_email, identities = {}, {}
    captured_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for url, text in page_blocks(content):
        own = on_domain(url, domain)
        binding = "own_domain" if own else "website_link" if canonical_url(url) in linked else ""
        if not own and not binding and profile_url(url):
            for line in re.findall(r"(?m)^\[PUBLIC COMPANY PROFILE\] ([^\n]*)", text):
                try:
                    profile = json.loads(line)
                except (TypeError, ValueError):
                    continue
                if (isinstance(profile, dict) and isinstance(profile.get("domains"), list)
                        and domain in profile["domains"] and profile.get("name")):
                    binding = "public_profile"
        if not own and not binding:
            continue
        official = {str(row.get("email", "")).lower(): row
            for row in records(text, "PUBLIC COMPANY CONTACTS")
            if own and row.get("company_domain") == domain
            and row.get("company_binding") == "official_schema" and row.get("company_evidence_quote")}
        email_lines = re.findall(r"(?m)^\[PUBLIC EMAILS\] ([^\n]*)", text)
        found = addresses(" ".join(email_lines) if email_lines else text)
        found += list(official)
        for contact in records(text, "PUBLIC CONTACTS"):
            if canonical_url(str(contact.get("attribution_source_url", ""))) == canonical_url(url):
                identities.setdefault(str(contact.get("email", "")).lower(), []).append(contact)
        for email in found:
            email = email.lower()
            mail_domain = email.rsplit("@", 1)[-1]
            if email == primary_email.strip().lower() or addresses(email) != [email]:
                continue
            schema = official.get(email, {})
            if not (mail_domain == domain or mail_domain.endswith("." + domain) or schema):
                continue
            company_binding = schema.get("company_binding", binding)
            source_type = "website" if own else "social" if host(url) in {
                "linkedin.com", "facebook.com", "instagram.com", "x.com", "twitter.com",
            } else "public_profile"
            row = by_email.setdefault(email, {"email": email, "source_url": url,
                "source_type": source_type, "company_domain": domain, "company_binding": company_binding,
                "captured_at": captured_at, "contact_purpose": contact_purpose(email, schema.get("contact_type", "")),
                "sources": [], **default_identity(email)})
            source = {"url": url, "type": source_type, "company_binding": company_binding}
            if source not in row["sources"]:
                row["sources"].append(source)
            if own and not on_domain(row["source_url"], domain):
                row.update(source_url=url, source_type=source_type, company_binding=company_binding)
            if schema:
                row.update(company_evidence_quote=schema["company_evidence_quote"], company_name=schema.get("company_name", ""))
    for email, row in by_email.items():
        if row["mailbox_type"] == "generic":
            continue
        candidates = identities.get(email, [])
        names = {str(c.get("person_name", "")).lower() for c in candidates}
        roles = {str(c.get("person_role", "")).lower() for c in candidates}
        if len(names) == 1 and "" not in names and len(roles) == 1 and "" not in roles:
            chosen = min(candidates, key=lambda c: len(str(c.get("evidence_quote", ""))))
            if chosen.get("attribution_status") == "confirmed" and chosen.get("evidence_quote"):
                row.update({key: str(chosen.get(key, "")) for key in default_identity(email)})
        elif len(names) > 1 or len(roles) > 1:
            row["attribution_status"] = "conflicting"
    return sorted(by_email.values(), key=lambda row: row["email"])
