"""Named business statements on public profiles linked to the company domain."""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from app.lead_research.grounding import canonical_url, claim_supported, normalized, visible_text
from app.lead_research.models import AIEvidence

PROFILE_MARKER = "[PUBLIC COMPANY PROFILE]"
_PROFILE_HOSTS = (
    "linkedin.com", "facebook.com", "instagram.com", "x.com", "twitter.com", "yelp.com", "bbb.org",
    "thebluebook.com", "leadiq.com", "zoominfo.com", "apollo.io", "rocketreach.co",
    "dnb.com", "manta.com", "yellowpages.com", "chamberofcommerce.com",
    "buildzoom.com", "houzz.com", "angi.com", "homeadvisor.com", "porch.com",
    "birdeye.com", "yahoo.com", "cisleads.com", "nycmpc.org", "bestsavannahga.com",
    "tavily.com", "crunchbase.com", "business.site",
)


def public_profile_host(url: str) -> bool:
    host = (urlsplit(canonical_url(url)).hostname or "").casefold().removeprefix("www.")
    return any(host == value or host.endswith("." + value) for value in _PROFILE_HOSTS)


def profile_metadata(html: str, url: str) -> str:
    """Keep an actual profile's subject, website link and verbatim named statements."""
    if not public_profile_host(url):
        return ""
    from app.lead_research.service_facts import (
        _company_base, _excluded_element, company_identity_supported,
        page_company_names, page_service_excerpts, service_context_details,
    )
    soup = BeautifulSoup(html or "", "html.parser")
    headings = [visible_text(t.get_text(" ", strip=True)) for t in soup.find_all("h1")]
    if not headings:
        headings = [visible_text(re.sub(r"^\s*#\s+", "", line)).strip("* ")
                    for line in (html or "").splitlines() if re.match(r"^\s*#\s+", line)]
    names = page_company_names(html)
    if not headings:
        title = visible_text(soup.title.get_text(" ", strip=True)) if soup.title else ""
        headings = [visible_text(t.get_text(" ", strip=True)) for t in soup.find_all("h2")
                    if any(company_identity_supported(name, {"title": title})
                           and normalized(_company_base(t.get_text(" ", strip=True))) == normalized(_company_base(name))
                           for name in names)]
        if not headings:
            for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
                try:
                    data = json.loads(tag.string or tag.get_text())
                except (TypeError, ValueError):
                    continue
                entries = data if isinstance(data, list) else [data]
                for entry in entries:
                    if not isinstance(entry, dict) or not isinstance(entry.get("name"), str) or not isinstance(entry.get("url"), str):
                        continue
                    # A listing's exact URL and page title identify its primary
                    # entity. The provider's category is not used as a service.
                    types = entry.get("@type", [])
                    types = [types] if isinstance(types, str) else types
                    if (isinstance(types, list) and not set(types) & {"WebSite", "WebPage", "Person", "Product", "Review", "Article", "FAQPage", "ItemList"}
                            and canonical_url(entry["url"]).rstrip("/") == canonical_url(url).rstrip("/")
                            and company_identity_supported(entry["name"], {"title": title})):
                        headings.append(entry["name"])
    subject = next((name for heading in headings[:1] for name in names
                    if normalized(_company_base(heading)) == normalized(_company_base(name))), "")
    if not subject:
        return ""
    urls = []
    for tag in soup.find_all("a", href=True):
        link = canonical_url(tag["href"])
        label = visible_text(tag.get_text(" ", strip=True))
        host = (urlsplit(link).hostname or "").removeprefix("www.")
        if not _excluded_element(tag) and (re.search(r"\b(?:website|official site|visit site)\b", label, re.I)
                                           or host and host in label.casefold()):
            urls.append(link)
    urls += [canonical_url(value) for value in re.findall(
        r"\[(?:Website|Official (?:website|site)|Visit (?:website|site))\]\((https?://[^\s)]+)\)", html or "", re.I)]
    plain = re.sub(r"\*\*", "", html or "")
    urls += [canonical_url(value if re.match(r"https?://", value, re.I) else "https://" + value)
             for value in re.findall(r"\bWebsite\s*:\s*(?:\n\s*)?((?:https?://)?(?:www\.)?[a-z0-9.-]+\.[a-z]{2,}(?:/[^\s]*)?)",
                                     plain, re.I)]
    # A profile schema's website is useful only for the same primary subject.
    schema_urls = []
    for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(tag.string or tag.get_text())
        except (TypeError, ValueError):
            continue
        entries = data if isinstance(data, list) else [data]
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
                continue
            types = entry.get("@type", [])
            types = [types] if isinstance(types, str) else types
            if (isinstance(types, list) and set(types) & {"Organization", "LocalBusiness", "Electrician", "Plumber",
                    "GeneralContractor", "HVACBusiness", "HomeAndConstructionBusiness"}
                    and normalized(_company_base(entry["name"])) == normalized(_company_base(subject))):
                link = canonical_url(entry.get("url", "")) if isinstance(entry.get("url"), str) else ""
                if link and not public_profile_host(link):
                    schema_urls.append(link)
    if schema_urls:
        urls = schema_urls
    domains = sorted({(urlsplit(link).hostname or "").casefold().removeprefix("www.")
                      for link in urls if link and not public_profile_host(link)})
    if not domains:
        return ""
    facts = []
    forms = [subject, _company_base(subject)]
    prefix = r"^(?:" + "|".join(re.escape(v) for v in forms if v) + r")\s+(?:is|are|provides?|offers?|performs?|speciali[sz]es?)\b"
    for item in page_service_excerpts(html, limit=24):
        quote, short = item["source_quote"], item["claim"]
        if not re.match(prefix, quote, re.I):
            continue
        match = re.search(re.escape(short), quote, re.I)
        if not match:
            continue
        claim = quote[:match.end()].strip().rstrip(".")
        try:
            service_context_details(claim, quote, subject, own_site=False)
        except ValueError:
            claim = short
            try:
                service_context_details(claim, quote, subject, own_site=False)
            except ValueError:
                continue
        if claim_supported(claim, quote) and company_identity_supported(subject, {url: quote}):
            facts.append({"claim": claim, "source_quote": quote})
    return PROFILE_MARKER + " " + json.dumps({"name": subject, "domains": domains, "facts": facts[:3]}, ensure_ascii=False) + "\n"


def _profiles(content: str, sources: dict[str, str], domain: str):
    blocks = re.split(r"\[PAGE:\s*[^\n]*?\s[—–-]\s+(https?://[^\]\s]+)\]\s*\n?", content or "")
    for index in range(1, len(blocks), 2):
        url = canonical_url(blocks[index])
        if not public_profile_host(url):
            continue
        for line in re.findall(re.escape(PROFILE_MARKER) + r" ([^\n]*)", blocks[index + 1]):
            try:
                record = json.loads(line)
            except (TypeError, ValueError):
                continue
            if (isinstance(record, dict) and domain.casefold().removeprefix("www.") in record.get("domains", [])
                    and isinstance(record.get("name"), str) and isinstance(record.get("facts"), list)):
                yield url, record


def source_profile_name(content: str, sources: dict[str, str], domain: str) -> str:
    return next((record["name"] for _, record in _profiles(content, sources, domain)
                 if source_profile_facts(content, sources, record["name"], domain)), "")


def profile_identity_bound(content: str, sources: dict[str, str], name: str, domain: str, url: str) -> bool:
    from app.lead_research.service_facts import company_identity_supported
    return any(canonical_url(url) == page and company_identity_supported(name, {page: record["name"]})
               for page, record in _profiles(content, sources, domain))


def source_profile_facts(content: str, sources: dict[str, str], name: str, domain: str) -> list[AIEvidence]:
    from app.lead_research.service_facts import company_identity_supported, service_context_details
    facts = []
    for url, record in _profiles(content, sources, domain):
        if not company_identity_supported(name, {url: record["name"]}):
            continue
        for item in record["facts"]:
            if not isinstance(item, dict):
                continue
            claim, quote = item.get("claim", ""), item.get("source_quote", "")
            if not isinstance(claim, str) or not isinstance(quote, str) or not normalized(quote) in normalized(sources.get(url, "")):
                continue
            try:
                service_context_details(claim, quote, name, own_site=False)
            except ValueError:
                continue
            if claim_supported(claim, quote):
                facts.append(AIEvidence(claim, url, "website_other", "verified",
                    "Named public profile statement with a published company website link", quote, "source_text"))
    return list({normalized(f.claim): f for f in facts}.values())[:3]
