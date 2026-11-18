"""Public company contact evidence; no search or model calls."""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from app.email.public_addresses import public_addresses
from app.lead_research.grounding import canonical_url, normalized


def host(url: str) -> str:
    return (urlsplit(canonical_url(url)).hostname or "").lower().removeprefix("www.")


def on_domain(url: str, domain: str) -> bool:
    value = host(url)
    domain = domain.lower().removeprefix("www.")
    return bool(value and domain and (value == domain or value.endswith("." + domain)))


def page_blocks(content: str):
    parts = re.split(r"\[PAGE:\s*[^\n]*?\s[—–-]\s+(https?://[^\]\s]+)\]\s*\n?", content or "")
    for index in range(1, len(parts), 2):
        url = canonical_url(parts[index])
        if url:
            yield parts[index].strip(), parts[index + 1]


def records(text: str, marker: str):
    for line in re.findall(r"(?m)^\[" + re.escape(marker) + r"\] ([^\n]*)", text):
        try:
            value = json.loads(line)
        except (TypeError, ValueError):
            continue
        if isinstance(value, list):
            yield from (item for item in value if isinstance(item, dict))


def profile_url(url: str) -> str:
    """Observed business profiles only; exclude share, login and post routes."""
    from app.lead_research.profile_facts import public_profile_host
    url = canonical_url(url)
    parsed = urlsplit(url)
    domain = host(url)
    path = parsed.path.strip("/")
    if not url or not path or not public_profile_host(url):
        return ""
    if re.search(r"(?:^|/)(?:login|signin|share|sharer|sharer.php|intent|search|posts|status|reel|reels|stories|p)(?:/|$)", path, re.I):
        return ""
    if domain == "linkedin.com" and not path.startswith("company/"):
        return ""
    if domain in {"x.com", "twitter.com", "instagram.com"} and "/" in path:
        return ""
    if domain == "yellowpages.com" and "/mip/" not in "/" + path:
        return ""
    if domain == "yelp.com" and not path.startswith("biz/"):
        return ""
    if domain == "bbb.org" and "/profile/" not in "/" + path:
        return ""
    if domain == "angi.com" and "-reviews-" not in path:
        return ""
    return url


def _business_entries(soup):
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text()
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            continue
        roots = data if isinstance(data, list) else [data]
        for root in roots:
            entries = [root, *root.get("@graph", [])] if isinstance(root, dict) and isinstance(root.get("@graph", []), list) else [root]
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                types = entry.get("@type", [])
                types = [types] if isinstance(types, str) else types
                if isinstance(types, list) and set(types) & {
                    "Organization", "LocalBusiness", "GeneralContractor", "Electrician", "Plumber",
                    "HVACBusiness", "RoofingContractor", "HomeAndConstructionBusiness",
                }:
                    yield entry, raw


def contact_metadata(html: str, url: str) -> str:
    """Keep official links and explicitly published organization contact fields."""
    from app.lead_research.service_facts import _company_base
    soup = BeautifulSoup(html or "", "html.parser")
    links = [profile_url(a.get("href", "")) for a in soup.find_all("a", href=True)]
    links += [profile_url(link) for link in re.findall(r"\[[^\]]+\]\((https?://[^\s)]+)\)", html or "")]
    identities = [t.get_text(" ", strip=True) for t in soup.find_all(["title", "h1"])]
    identities += [t.get("content", "") for t in soup.find_all("meta", attrs={"property": "og:site_name"})]
    # Schema alone can describe a customer/agency. Require a separate page
    # identity plus the organization's published URL on this same site.
    identities = {normalized(_company_base(part)) for value in identities
                  for part in re.split(r"\s+[|—–-]\s+", value)}
    contacts = []
    for entry, raw in _business_entries(soup):
        name = entry.get("name", "")
        website = entry.get("url", "")
        if (not isinstance(name, str) or normalized(_company_base(name)) not in identities
                or not isinstance(website, str) or not on_domain(website, host(url))):
            continue
        same_as = entry.get("sameAs", [])
        same_as = [same_as] if isinstance(same_as, str) else same_as
        if isinstance(same_as, list):
            links.extend(profile_url(link) for link in same_as if isinstance(link, str))
        regions = [entry]
        points = entry.get("contactPoint", [])
        points = [points] if isinstance(points, dict) else points
        if isinstance(points, list):
            regions += [item for item in points if isinstance(item, dict)]
        for region in regions:
            value = region.get("email", "")
            values = value if isinstance(value, list) else [value]
            for value in values:
                if not isinstance(value, str):
                    continue
                for email in public_addresses(value):
                    if len(raw) > 12000:
                        continue
                    contacts.append({"email": email, "company_name": name,
                        "company_domain": host(website), "company_binding": "official_schema",
                        "company_evidence_quote": raw, "contact_type": str(region.get("contactType", ""))[:100]})
    metadata = ""
    urls = list(dict.fromkeys(link for link in links if link))[:8]
    if urls:
        metadata += "[PUBLIC COMPANY LINKS] " + json.dumps([{"url": value} for value in urls]) + "\n"
    if contacts:
        metadata += "[PUBLIC COMPANY CONTACTS] " + json.dumps(contacts[:40], ensure_ascii=False) + "\n"
    return metadata


def linked_profiles(content: str, domain: str) -> list[str]:
    return list(dict.fromkeys(record["url"] for url, text in page_blocks(content)
        if on_domain(url, domain) for record in records(text, "PUBLIC COMPANY LINKS")
        if isinstance(record.get("url"), str) and profile_url(record["url"])))[:8]
