"""Bind additional addresses to people only in explicit fetched contact regions."""
from __future__ import annotations

import re
from html import escape
from bs4 import BeautifulSoup

from app.discovery.people_parser import PeopleParser
from app.email.public_addresses import public_addresses
from app.engines.lead.lead_models import is_generic_email_local_part


_DEPARTMENT_MAILBOXES = frozenset({
    "bid", "bids", "bidding", "estimating", "estimation", "estimate", "estimators",
    "subs", "subcontractors", "vendors", "procurement", "purchasing", "tenders",
    "enquiries", "inquiries", "recruiting", "recruitment", "marketing", "press",
})


def is_shared_mailbox(email: str) -> bool:
    local = email.split("@", 1)[0].lower().split("+", 1)[0]
    return is_generic_email_local_part(local) or local in _DEPARTMENT_MAILBOXES


def default_identity(email: str) -> dict[str, str]:
    return {"person_name": "", "person_role": "",
            "mailbox_type": "generic" if is_shared_mailbox(email) else "unknown",
            "attribution_status": "generic" if is_shared_mailbox(email) else "unconfirmed",
            "attribution_source_url": "", "evidence_quote": ""}


def page_contacts(html: str, url: str) -> list[dict[str, str]]:
    """No guessed names, search calls or AI calls. Reuse the people parser.

    A small region must publish ONE address and ONE unique named role. Wider
    containers containing multiple addresses/people cannot bind a mailbox.
    """
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    parser = PeopleParser()
    public = set(public_addresses(str(soup)))
    # Some sites put several contacts in ONE paragraph, separated by blank
    # lines. Preserve those explicit boundaries before the general parser
    # flattens them; never split by guessed name/email proximity.
    for tag in list(soup.find_all(("p", "li", "td"))):
        if len(public_addresses(str(tag))) < 2:
            continue
        copied = BeautifulSoup(str(tag), "html.parser")
        for br in copied.find_all("br"):
            br.replace_with("\n")
        chunks = re.split(r"\n\s*\n", copied.get_text("", strip=False))
        if len(chunks) < 2:
            continue
        for chunk in chunks:
            if len(public_addresses(escape(chunk))) == 1:
                fragment = BeautifulSoup("<section>" + escape(chunk) + "</section>", "html.parser")
                soup.append(fragment)
    regions: dict[str, list] = {}
    for tag in soup.find_all(("div", "section", "article", "li", "tr", "p")):
        regions.setdefault(tag.get_text(" ", strip=True), []).append(tag)
    candidates: dict[str, list[dict[str, str]]] = {}
    for record in parser.extract_candidates(soup, page_url=url):
        emails = {entry.email.lower() for entry in record.emails}
        if len(emails) != 1:
            continue
        email = next(iter(emails))
        if email not in public or is_shared_mailbox(email):
            continue
        # The parser chooses the nearest role, but do not allow that choice
        # to bind a whole multi-person region to its first/last person.
        matching_regions = regions.get(record.region_text, [])
        if len(parser.named_role_people(record.region_text)) != 1:
            continue
        safe = False
        for tag in matching_regions:
            region = BeautifulSoup(str(tag), "html.parser")
            region_people = parser.extract_candidates(region, page_url=url)
            identities = {(r.person.name.lower(), r.person.role.lower()) for r in region_people}
            region_emails = set(public_addresses(str(tag)))
            if len(identities) == 1 and region_emails == {email}:
                safe = True
                break
        if not safe:
            continue
        name, role = record.person.name.strip(), record.person.role.strip()
        if not name or not role:
            continue
        quote = record.region_text[:600]
        # Keep an explicitly printed composite title (Owner / Administrator)
        # rather than reducing it to the parser's one matching role keyword.
        for line in record.region_text.splitlines():
            line = line.strip()
            if (re.search(r"\b" + re.escape(role) + r"\b", line, re.I)
                    and name.lower() not in line.lower() and "@" not in line
                    and len(line.split()) <= 8 and len(line) <= 100):
                role = line
                break
        candidates.setdefault(email, []).append({
            "email": email, "person_name": name, "person_role": role,
            "mailbox_type": "person", "attribution_status": "confirmed",
            "attribution_source_url": url, "evidence_quote": quote,
        })
    result = []
    for email, records in candidates.items():
        names = {r["person_name"].lower() for r in records}
        if len(names) != 1:
            continue
        # Prefer the tightest source card; do not silently combine unrelated roles.
        result.append(min(records, key=lambda r: len(r["evidence_quote"])))
    return result
