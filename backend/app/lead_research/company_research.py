"""AI Lead Research — CompanyResearcher (Stage 1: refine domain + company facts).

Reusable, deterministic domain refinement (reuses ``domain_has_mx``) plus
AI-cited company research. All seams are injectable for testing — zero
network calls in production code paths.

Safety rules enforced:
- Every fact has a source_url or is marked ``unverified``.
- Company name is never fabricated — empty string means "could not determine".
- AI output is parsed from JSON; malformed output yields a partial profile
  with source_errors, never fabricated data.
"""

from __future__ import annotations

import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Protocol

from app.lead_research.models import AIEvidence, CompanyProfile
from app.lead_research.prompts import company_research_prompt, deep_research_prompt
from app.lead_research.provenance import (
    find_linkedin_company_url,
    guard_evidence_location,
    labeled_page_block,
    linkedin_block,
    linkedin_lane_enabled,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Protocols (injectable seams)
# ---------------------------------------------------------------------------

class AIAskFn(Protocol):
    """Signature matching ``AIGateway().ask``."""
    def __call__(self, prompt: str) -> str: ...


class SearchFn(Protocol):
    """Returns a list of search results, each with url/title/snippet."""
    def __call__(self, query: str) -> list[dict[str, str]]: ...


class FetchPageFn(Protocol):
    """Fetches a URL and returns an object with .ok (bool) and .html (str)."""
    def __call__(self, url: str) -> Any: ...


class RefineDomainFn(Protocol):
    """Given a raw domain, returns the best-guess refined domain."""
    def __call__(self, domain: str) -> str: ...


# ---------------------------------------------------------------------------
# Deterministic domain refinement
# ---------------------------------------------------------------------------

# TLDs to try when the original looks malformed (e.g. ".comz" → ".com")
_TLD_CANDIDATES = (".com", ".net", ".org", ".us")


def _normalize_domain(domain: str) -> str:
    """Strip scheme, www, path, trailing dot, whitespace."""
    d = domain.strip().lower()
    d = re.sub(r"^https?://", "", d)
    d = re.sub(r"^www\.", "", d)
    d = re.sub(r"/.*$", "", d)
    d = d.rstrip(".")
    return d


def default_refine_domain(
    domain: str,
    *,
    mx_check: Callable[[str], bool] | None = None,
) -> str:
    """Deterministic domain refinement.

    1. Normalize (strip scheme/www/path).
    2. If MX resolves → keep.
    3. Else try replacing the final TLD with common alternatives and check MX.
    4. Return the best guess (original if nothing better).

    ``mx_check`` defaults to the fast native resolver ``domain_has_mx_fast``
    (dnspython over public IPv4 DNS) — the HTTPS-DoH ``domain_has_mx`` is
    correct but ~20s per lookup on some networks, which would dominate per-lead
    latency.
    """
    if mx_check is None:
        from app.email.domain_verifier import domain_has_mx_fast
        mx_check = domain_has_mx_fast

    norm = _normalize_domain(domain)
    if not norm:
        return domain

    # Already resolves?
    try:
        if mx_check(norm):
            return norm
    except Exception:
        logger.debug("MX check failed for %s", norm)

    # Try TLD corrections
    parts = norm.rsplit(".", 1)
    if len(parts) == 2:
        base = parts[0]
        for tld in _TLD_CANDIDATES:
            candidate = f"{base}{tld}"
            try:
                if mx_check(candidate):
                    logger.info("Domain refined: %s → %s (MX verified)", domain, candidate)
                    return candidate
            except Exception:
                continue

    return norm  # best guess even if MX didn't resolve


def domain_delivers_email(
    domain: str,
    *,
    mx_check: Callable[[str], bool] | None = None,
) -> bool:
    """True when *domain* actually resolves MX — the address can receive mail.

    Reuses :func:`default_refine_domain` so TLD corrections are applied first
    (e.g. ``acme.comm`` → ``acme.com``); the final verdict is whether the
    refined domain has a resolvable MX record. A domain with no MX cannot
    receive email, so a lead on it is undeliverable (dead/expired) — this is
    the hard gate that keeps such leads out of ``contact_now``.
    """
    if mx_check is None:
        from app.email.domain_verifier import domain_has_mx_fast
        mx_check = domain_has_mx_fast

    refined = default_refine_domain(domain, mx_check=mx_check)
    try:
        return mx_check(refined)
    except Exception:
        logger.debug("MX check failed for refined domain %s", refined)
        return False


# ---------------------------------------------------------------------------
# Search + fetch helpers
# ---------------------------------------------------------------------------

def _format_search_results(results: list[dict[str, str]], max_results: int = 4) -> str:
    from app.lead_research.grounding import format_search_sources
    return format_search_sources(results, max_results)


def _truncate_html(html: str, max_chars: int = 2500) -> str:
    """Rough truncation of HTML content — strip tags for prompt."""
    # Remove script/style blocks
    cleaned = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", html, flags=re.DOTALL | re.IGNORECASE)
    # Remove HTML tags
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    # Collapse whitespace
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_chars]


# ---------------------------------------------------------------------------
# Concurrency helpers
# ---------------------------------------------------------------------------

#: Cap on parallel search workers. Real search providers (Tavily) rate-limit,
#: and each worker spins its own event loop, so we parallelize the big win
#: (sequential -> one round) without hammering the provider with unbounded
#: threads. 5 stays well under typical per-minute limits while collapsing
#: 5-6 sequential queries into ~1 round-trip.
_MAX_SEARCH_WORKERS = 5


def _search_workers(n: int) -> int:
    """Bounded worker count for a batch of ``n`` queries."""
    if n <= 1:
        return 1
    return min(_MAX_SEARCH_WORKERS, n)


# ---------------------------------------------------------------------------
# Contractor-licence region
#
# Licence registries are per-state, so a licence query must name the state the
# company is actually in. The deep query used to hardcode "Texas" while only
# 6.5% of live dossiers are TX (FL 37, TX 33, CT 19, IA 12, WI 11 of 505), so
# it queried the wrong registry for ~93% of leads.
#
# Full names are mapped as well as codes because the researched location field
# arrives in both shapes ("Houston, Texas" and "Dallas, TX" both occur live).
# ---------------------------------------------------------------------------
_STATE_NAMES: dict[str, str] = {
    "alabama": "Alabama", "alaska": "Alaska", "arizona": "Arizona",
    "arkansas": "Arkansas", "california": "California", "colorado": "Colorado",
    "connecticut": "Connecticut", "delaware": "Delaware", "florida": "Florida",
    "georgia": "Georgia", "hawaii": "Hawaii", "idaho": "Idaho",
    "illinois": "Illinois", "indiana": "Indiana", "iowa": "Iowa",
    "kansas": "Kansas", "kentucky": "Kentucky", "louisiana": "Louisiana",
    "maine": "Maine", "maryland": "Maryland", "massachusetts": "Massachusetts",
    "michigan": "Michigan", "minnesota": "Minnesota", "mississippi": "Mississippi",
    "missouri": "Missouri", "montana": "Montana", "nebraska": "Nebraska",
    "nevada": "Nevada", "new hampshire": "New Hampshire",
    "new jersey": "New Jersey", "new mexico": "New Mexico", "new york": "New York",
    "north carolina": "North Carolina", "north dakota": "North Dakota",
    "ohio": "Ohio", "oklahoma": "Oklahoma", "oregon": "Oregon",
    "pennsylvania": "Pennsylvania", "rhode island": "Rhode Island",
    "south carolina": "South Carolina", "south dakota": "South Dakota",
    "tennessee": "Tennessee", "texas": "Texas", "utah": "Utah",
    "vermont": "Vermont", "virginia": "Virginia", "washington": "Washington",
    "west virginia": "West Virginia", "wisconsin": "Wisconsin",
    "wyoming": "Wyoming", "district of columbia": "District of Columbia",
}

_STATE_CODES: dict[str, str] = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas",
    "CA": "California", "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware",
    "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana",
    "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan",
    "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
    "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey",
    "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah",
    "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}


def _license_region(location: str) -> str:
    """US state named in ``location``, or ``""`` when none can be read.

    Returning ``""`` matters: the caller then asks a state-neutral licence
    question instead of naming a state the evidence does not support
    (CLAUDE.md §12 — nothing invented).
    """
    text = (location or "").strip()
    if not text:
        return ""
    low = text.lower()
    # Full state name anywhere in the string ("Houston, Texas", "Texas").
    # Longest first so "West Virginia" is not shadowed by "Virginia".
    for name in sorted(_STATE_NAMES, key=len, reverse=True):
        if re.search(rf"\b{re.escape(name)}\b", low):
            return _STATE_NAMES[name]
    # Two-letter code as its own token ("Dallas, TX"). Case-sensitive: a
    # lowercase "in"/"or"/"me" is an English word, not a state.
    for token in re.findall(r"\b[A-Z]{2}\b", text):
        state = _STATE_CODES.get(token)
        if state:
            return state
    return ""


# ---------------------------------------------------------------------------
# JSON parsing
# ---------------------------------------------------------------------------

def _parse_ai_json(raw: str) -> dict[str, Any]:
    """Robustly parse JSON from AI output. Handles markdown fences."""
    text = raw.strip()
    # Strip markdown code fences
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*\n?", "", text)
        text = re.sub(r"\n?```\s*$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        logger.warning("Failed to parse AI JSON response (length=%d)", len(raw))
        return {}


def _dict_to_evidence(d: dict[str, Any]) -> AIEvidence:
    """Convert a single evidence dict to AIEvidence, handling extra/missing keys."""
    return AIEvidence(
        claim=d.get("claim", ""),
        source_url=d.get("source_url", ""),
        source_type=d.get("source_type", ""),
        confidence=d.get("confidence", "unverified"),
        source_note=d.get("source_note", ""),
        source_quote=d.get("source_quote", ""),
    )


# ---------------------------------------------------------------------------
# CompanyResearcher
# ---------------------------------------------------------------------------

class CompanyResearcher:
    """Stage 1: refine domain + AI-cited company research.

    All seams are injectable — ``_default_*`` implementations call real
    network services; tests inject fakes.
    """

    def __init__(
        self,
        *,
        ai_ask: AIAskFn | None = None,
        search: SearchFn | None = None,
        fetch_page: FetchPageFn | None = None,
        refine_domain: RefineDomainFn | None = None,
        linkedin_extract: Callable[[str], str] | None = None,
        page_extract: Callable[[list[str]], dict[str, str]] | None = None,
    ) -> None:
        self._ai_ask = ai_ask
        self._injected_ai_ask = ai_ask
        self._search = search
        self._fetch_page = fetch_page
        self._refine_domain = refine_domain
        self._linkedin_extract = linkedin_extract
        self._page_extract = page_extract

    # -- seam defaults (lazy — avoid import at module level) ----

    def _get_ai_ask(self) -> AIAskFn:
        if self._ai_ask is None:
            from app.ai.structured import JSONAsk
            self._ai_ask = JSONAsk()
        return self._ai_ask

    def _get_deep_ai_ask(self) -> AIAskFn:
        """AI callable for the deep-research stage, on the second key.

        Uses ``AI_API_KEY_2`` (falling back to the primary key) so deep
        research runs on its own rate limit, parallel to the main pipeline.
        When a test injects ``ai_ask``, that fake is reused (no network).
        """
        if self._injected_ai_ask is not None:
            return self._injected_ai_ask
        from app.ai.structured import JSONAsk
        return JSONAsk(lane="deep")

    def _get_search(self) -> SearchFn:
        if self._search is not None:
            return self._search
        # Fallback: try RegistryIndexedSearch (callable AND exposes ``search_many``
        # for the concurrent path used by _gather_search).
        try:
            from app.person_research.search_adapter import RegistryIndexedSearch
            return RegistryIndexedSearch()
        except Exception:
            return lambda q: []

    def _get_fetch_page(self) -> FetchPageFn:
        if self._fetch_page is not None:
            return self._fetch_page
        from app.lead_research.public_fetch import fetch_public_page
        return fetch_public_page

    def _get_refine_domain(self) -> RefineDomainFn:
        if self._refine_domain is not None:
            return self._refine_domain
        return default_refine_domain

    def _get_linkedin_extract(self) -> Callable[[str], str]:
        """Extract-callable for the LinkedIn lane (Tavily ``/extract`` via the
        registry adapter — replaceable, never a hardcoded connector).

        Falls back to returning "" for every URL when no enabled provider
        exposes extraction, so a missing capability is a silent no-op (the
        lane is additive — CLAUDE.md §4/§12).
        """
        if self._linkedin_extract is not None:
            return self._linkedin_extract
        try:
            from app.person_research.search_adapter import RegistryIndexedSearch
            adapter = RegistryIndexedSearch()
            if getattr(adapter, "extract_one", None) is not None:
                return lambda url: (adapter.extract_one(url) or "")
        except Exception:
            logger.debug("LinkedIn extract seam unavailable", exc_info=True)
        return lambda url: ""

    def _get_page_extract(self, search_fn: SearchFn) -> Callable[[list[str]], dict[str, str]]:
        """Reuse the configured provider's extraction capability for unreadable pages."""
        if self._page_extract is not None:
            return self._page_extract
        extract = getattr(search_fn, "extract_many", None)
        if not callable(extract):
            return lambda urls: {}

        def read(urls: list[str]) -> dict[str, str]:
            from app.lead_research.public_fetch import public_destination
            checked = []
            for url in urls:
                try:
                    public_destination(url)
                    checked.append(url)
                except (OSError, ValueError):
                    continue
            if not checked:
                return {}
            results = extract(checked, max_length=30000)
            public = {}
            for url, text in (results or {}).items():
                try:
                    public_destination(url)
                    public[url] = text
                except (OSError, ValueError):
                    continue
            return public
        return read

    def _service_source_fallback(self, content: str, domain: str, search_fn: SearchFn,
                                 search_results: list[dict[str, str]], email: str = "") -> str:
        """Read at most three observed own-site routes when useful excerpts are absent."""
        from urllib.parse import urlsplit
        from app.lead_research.grounding import canonical_url, source_blocks

        from app.lead_research.service_facts import source_company_name, source_service_facts, verified_site_domains
        sources = source_blocks(content)
        name = source_company_name(content, sources, domain, email)
        if source_service_facts(content, sources, name, verified_site_domains(name, sources, domain, email)):
            return content
        host = domain.casefold().removeprefix("www.")
        urls = list(sources)
        urls.extend(result.get("url", "") for result in search_results)
        urls.append(f"https://{domain}")
        urls = list(dict.fromkeys(canonical_url(url) for url in urls
            if canonical_url(url) and (urlsplit(url).hostname or "").casefold().removeprefix("www.") == host))
        def priority(url):
            path = urlsplit(url).path.casefold()
            return (0 if any(term in path for term in ("service", "what-we-do", "expertise")) else
                    1 if path == "/" else 2 if any(term in path for term in ("about", "company")) else 3)
        urls = sorted(urls, key=priority)[:3]
        try:
            extracted = self._get_page_extract(search_fn)(urls)
        except Exception:
            logger.debug("Company page extraction unavailable for %s", domain, exc_info=True)
            return content
        chunks = []
        for url, text in list((extracted or {}).items())[:3]:
            if canonical_url(url) and isinstance(text, str) and text.strip():
                chunks.append(labeled_page_block(url, text[:30000], max_chars=6000))
        if not chunks:
            return content
        # Extraction adds readable evidence, including exact service headings,
        # without replacing a previous direct read or inventing a source URL.
        return ("" if content == "(website not reachable)" else content) + "".join(chunks)

    # -- public API ----

    def _public_profile_fallback(self, content: str, domain: str, search_fn: SearchFn,
                                 search_results: list[dict[str, str]], email: str = "") -> str:
        """Read two observed public profiles if company pages supply no service fact."""
        from urllib.parse import urlsplit
        from app.lead_research.grounding import canonical_url, source_blocks
        from app.lead_research.profile_facts import public_profile_host, source_profile_name
        from app.lead_research.service_facts import source_company_name, source_service_facts, verified_site_domains
        sources = source_blocks(content)
        name = source_company_name(content, sources, domain, email)
        if source_profile_name(content, sources, domain) or source_service_facts(
                content, sources, name, verified_site_domains(name, sources, domain, email)):
            return content
        urls = []
        for row in search_results:
            url = canonical_url(row.get("url", ""))
            host = (urlsplit(url).hostname or "").casefold()
            # The existing LinkedIn lane keeps its own configuration gate.
            if url and public_profile_host(url) and not (host == "linkedin.com" or host.endswith(".linkedin.com")):
                if url not in sources and url not in urls:
                    urls.append(url)
        if not urls:
            return content
        try:
            extracted = self._get_page_extract(search_fn)(urls[:2])
        except Exception:
            logger.debug("Public company profile extraction unavailable for %s", domain, exc_info=True)
            return content
        chunks = [labeled_page_block(url, text[:30000], max_chars=6000)
                  for url, text in list((extracted or {}).items())[:2]
                  if canonical_url(url) and public_profile_host(url) and isinstance(text, str) and text.strip()]
        return ("" if content == "(website not reachable)" else content) + "".join(chunks) if chunks else content

    def _gather_contact_profiles(self, content: str, domain: str, search_results: list[dict[str, str]]) -> str:
        """Read at most two observed public business profiles, without new searches."""
        from app.lead_research.contact_sources import linked_profiles, page_blocks, profile_url, host
        from app.lead_research.grounding import canonical_url
        seen = {url for url, _ in page_blocks(content)}
        linked = linked_profiles(content, domain)
        candidates = linked + [row.get("url", "") for row in search_results]
        urls = list(dict.fromkeys(profile_url(url) for url in candidates if isinstance(url, str)
                    and profile_url(url) and canonical_url(url) not in seen
                    and host(url) != "linkedin.com"))[:2]
        if not urls:
            return content
        fetch = self._get_fetch_page()
        def read(url):
            try:
                page = fetch(url)
                final = getattr(page, "url", "") or url
                if getattr(page, "ok", False) and isinstance(final, str) and profile_url(final):
                    return labeled_page_block(final, getattr(page, "html", ""), requested_url=url)
            except Exception:
                logger.debug("Public contact profile read failed: %s", url, exc_info=True)
            return ""
        with ThreadPoolExecutor(max_workers=2) as pool:
            chunks = list(pool.map(read, urls))
        return ("" if content == "(website not reachable)" else content) + "".join(chunks) if any(chunks) else content

    def research(
        self, email: str, domain: str, *, trade: str = "", location: str = "",
        query_planner: Any | None = None,
        site_content: str | None = None,
    ) -> CompanyProfile:
        """Research the company behind ``email``/``domain``.

        ``trade``/``location`` (optional) carry the known construction context
        from the discovery layer, so the AI verifies the company as a
        construction-bid contractor rather than drifting to generic results.

        ``site_content`` (optional) is a PRE-FETCHED page crawl (from
        :meth:`pre_verdict`) — supplied, the crawl is not repeated; the kept
        lead pays one extra AI call for the pre-verdict, never a second crawl.

        Returns a :class:`CompanyProfile` with cited facts. On any failure,
        returns a partial profile with ``source_errors`` in the dict (accessible
        via ``profile.to_dict()["source_errors"]``).
        """
        refine = self._get_refine_domain()
        refined_domain = refine(domain)

        # Gather data
        search_fn = self._get_search()
        search_results = self._gather_search(
            search_fn, email, refined_domain, query_planner=query_planner
        )

        if site_content is None:
            site_content = self._gather_site(self._get_fetch_page(), refined_domain)
        site_content = self._service_source_fallback(site_content, refined_domain, search_fn, search_results, email)
        site_content = self._public_profile_fallback(site_content, refined_domain, search_fn, search_results, email)

        # LinkedIn company activity lane (additive, config-gated): the public
        # LinkedIn company page surfaced in search results is extracted +
        # labeled exactly like a website page, so the AI can cite its activity/
        # news/hiring (thence source_type "linkedin"). A login-walled page
        # contributes nothing — never fabricated (CLAUDE.md §12).
        if linkedin_lane_enabled() and search_results:
            li_url = find_linkedin_company_url(search_results)
            if li_url:
                li_block = linkedin_block(li_url, self._get_linkedin_extract(), max_chars=3000)
                if li_block:
                    site_content += li_block

        site_content = self._gather_contact_profiles(site_content, refined_domain, search_results)
        from app.lead_research.contact_capture import remember_pages
        remember_pages(site_content)

        # Build prompt
        from app.lead_research.company_emails import company_emails
        contacts = company_emails(site_content, refined_domain, email)

        prompt = company_research_prompt(
            email=email,
            refined_domain=refined_domain,
            search_results=_format_search_results(search_results),
            site_content=site_content,
            trade=trade,
            location=location,
        )

        # Call AI
        ai_fn = self._get_ai_ask()
        error_fact = None
        try:
            from app.lead_research.research_json import research_response
            raw = research_response(ai_fn, prompt, "company")
        except Exception as exc:
            logger.error("AI call failed for %s: %s", email, exc)
            raw = ""
            error_fact = AIEvidence(claim=f"AI call failed: {exc}", confidence="unverified")

        # Parse
        data = _parse_ai_json(raw)
        if not data:
            error_fact = error_fact or AIEvidence(claim="AI returned unparseable response", confidence="unverified")
            data = {"facts": [error_fact.to_dict()]}

        facts = [_dict_to_evidence(f) for f in data.get("facts", []) if isinstance(f, dict)]

        # Identity fabrication guard (CLAUDE.md §12 — never return synthetic
        # companies as production results): if the site itself was unreadable
        # AND the AI returned no source-bearing fact that would let it actually
        # see the company (no cited URL anywhere in the evidence), then a
        # name/industry/location is at best the model inventing identity from
        # nothing. Wipe the identity block so the company reads "unknown" and
        # can never be scored as a real contractor. This is the exact failure
        # behind nsarro@unitedcr.com: an unreachable site + fabricated
        # "Insurance Restoration Contractor" that passed the scorer's keyword.
        site_unreadable = (
            not site_content or "(website not reachable)" in site_content
        )
        from app.lead_research.grounding import ground_evidence, identity_supported, source_blocks
        sources = source_blocks(site_content)
        for url, snippet in source_blocks(_format_search_results(search_results)).items():
            sources.setdefault(url, snippet)
        facts = ground_evidence(facts, sources)
        from app.lead_research.service_facts import (
            company_identity_supported, source_company_name, source_service_facts, verified_site_domains,
        )
        from app.lead_research.profile_facts import (
            profile_identity_bound, public_profile_host, source_profile_facts, source_profile_name,
        )
        name = str(data.get("company_name", "")).strip()
        observed_name = source_company_name(site_content, sources, refined_domain, email) or source_profile_name(site_content, sources, refined_domain)
        if (observed_name and not company_identity_supported(name, {"publisher": observed_name})) or not company_identity_supported(name, sources):
            name = observed_name
            data["company_name"] = name
        from dataclasses import replace
        facts = [replace(fact, confidence="unverified", verification_method="",
                         source_note="The public profile does not link this company to the recipient domain")
                 if fact.confidence == "verified" and public_profile_host(fact.source_url)
                 and not profile_identity_bound(site_content, sources, name, refined_domain, fact.source_url)
                 else fact for fact in facts]
        own_domains = verified_site_domains(name, sources, refined_domain, email)
        # Keep useful exact page details even when the model returned a weaker
        # generic service sentence. The composer can then choose the most
        # specific supported activity instead of losing the better research.
        existing = {fact.claim.strip() for fact in facts}
        facts.extend(fact for fact in source_service_facts(site_content, sources, name, own_domains)
                     if fact.claim.strip() not in existing)
        existing.update(fact.claim.strip() for fact in facts)
        facts.extend(fact for fact in source_profile_facts(site_content, sources, name, refined_domain)
                     if fact.claim.strip() not in existing)
        has_cited_fact = any(f.confidence == "verified" for f in facts)
        if site_unreadable and not has_cited_fact:
            logger.info(
                "Identity guard %s: site unreadable and no cited fact — wiping company identity",
                email,
            )
            data["company_name"] = ""
            data["industry"] = ""
            data["location"] = ""

        # Exact-page guard (enforcement behind the provenance rule): a
        # "verified" claim whose source is a bare domain root with no exact
        # location reported is demoted to "unverified" with the honest reason
        # in source_note — a claim the model cannot place on a page must not
        # claim verification.
        facts = guard_evidence_location(facts)
        if not any(f.confidence == "verified" for f in facts):
            data["company_name"] = data["industry"] = data["location"] = ""
            data["is_our_client"] = "unsure"
        else:
            for field in ["company_name", "location"]:
                supported = company_identity_supported if field == "company_name" else identity_supported
                if data.get(field) and not supported(data[field], sources):
                    data[field] = ""

        # Client-fit verdict from the SAME call (no extra credit): normalize the
        # AI's yes/no/unsure so downstream gates can trust it. Anything the model
        # returns that is not a clean yes/no collapses to "unsure" (default-keep,
        # never a silent skip — CLAUDE.md §6).
        from app.lead_research.client_fit import verified_company_result
        data, facts = verified_company_result(data, facts, sources, refined_domain, email)
        verdict = data["is_our_client"]

        return CompanyProfile(
            name=data.get("company_name", ""),
            industry=data.get("industry", ""),
            location=data.get("location", ""),
            website=data.get("website", f"https://{refined_domain}"),
            facts=facts,
            is_our_client=verdict,
            client_reason=str(data.get("client_reason", "")).strip(),
            other_emails=contacts,
            verified_site_domains=data.get("verified_site_domains", []),
        )

    def pre_verdict(
        self, email: str, domain: str, *, trade: str = "", location: str = "",
    ) -> dict[str, Any] | None:
        """Stage 0.7 — homepage-only client-fit pre-verdict (Phase 3).

        Fetches the company's own pages (direct HTTP, ZERO search-engine
        load) and asks the AI only the verdict question on that evidence.
        Returns ``{"refined_domain", "site_content", "name", "industry",
        "verdict" ("yes"/"no"/"unsure"), "reason"}`` — or ``None`` when the
        pre-verdict cannot run (homepage unreadable / AI failed / unparseable
        reply), in which case the caller falls through to full research.
        ``None`` is the safe answer, never a skip (CLAUDE.md §6).

        ``site_content`` is returned so a KEPT lead reuses the fetch in
        Stage 1 instead of re-crawling — the kept-lead cost is one extra AI
        call, never a duplicate crawl.
        """
        from app.lead_research.prompts import company_pre_verdict_prompt

        refine = self._get_refine_domain()
        refined_domain = refine(domain)
        site_content = self._gather_site(self._get_fetch_page(), refined_domain)
        # _gather_site reports an unreadable site as the placeholder string
        # "(website not reachable)" — truthy, so an empty-check alone would
        # run the verdict on a placeholder and burn an AI call for nothing.
        # Same idiom as research()'s reachability gate below.
        if not site_content or "(website not reachable)" in site_content:
            return None  # no readable pages — the full research decides

        prompt = company_pre_verdict_prompt(
            email=email,
            refined_domain=refined_domain,
            site_content=site_content,
            trade=trade,
            location=location,
        )
        try:
            from app.lead_research.research_json import research_response
            raw = research_response(self._get_ai_ask(), prompt, "company")
        except Exception as exc:
            logger.info("pre-verdict: AI call failed for %s: %s", email, exc)
            return None
        data = _parse_ai_json(raw)
        if not data:
            return None
        from app.lead_research.client_fit import verified_company_result
        from app.lead_research.grounding import ground_evidence, source_blocks
        sources = source_blocks(site_content)
        facts = guard_evidence_location(ground_evidence(
            [_dict_to_evidence(f) for f in data.get("facts", []) if isinstance(f, dict)], sources))
        data, _ = verified_company_result(data, facts, sources, refined_domain)
        verdict = data["is_our_client"]
        return {
            "refined_domain": refined_domain,
            "site_content": site_content,
            "name": str(data.get("company_name", "")).strip(),
            "industry": str(data.get("industry", "")).strip(),
            "verdict": verdict,
            "reason": str(data.get("client_reason", "")).strip(),
        }

    def research_with_domain(
        self, email: str, domain: str, *, trade: str = "", location: str = "",
        query_planner: Any | None = None,
        site_content: str | None = None,
    ) -> dict[str, Any]:
        """Like ``research()`` but returns a dict including the refined domain."""
        refine = self._get_refine_domain()
        refined_domain = refine(domain)

        profile = self.research(
            email, refined_domain, trade=trade, location=location,
            query_planner=query_planner, site_content=site_content,
        )

        result = profile.to_dict()
        result["refined_domain"] = refined_domain
        result["original_domain"] = domain
        return result

    def research_deep(
        self, domain: str, company_name: str, *, location: str = "",
        query_planner: Any | None = None,
    ) -> list[AIEvidence]:
        """Stage 1b — deep-dive growth/need signals for a qualifying lead.

        Runs the 5 growth queries (licence, news, hiring, expansion, bid-win)
        and returns an AI-cited list of growth facts. Returns ``[]`` on any
        failure (graceful — deep dive is additive, never fatal).

        ``location`` is the company location already researched in Stage 1. It
        aims the contractor-licence query at the RIGHT state registry; without
        it the query stays state-neutral rather than guessing (see
        :func:`_license_region`).
        """
        search_fn = self._get_search()
        # Confirmed segment for the deep queries (Phase F): the bucket is
        # deterministic from company text (confirmed_bucket), never the AI
        # industry label, so deep:license's yield is tracked PER bucket.
        from app.lead_research.query_learning import confirmed_bucket

        segment = confirmed_bucket(company=company_name, domain=domain)
        search_results = self._gather_search(
            search_fn, "", domain,
            queries=self._deep_queries(domain, location),
            query_planner=query_planner, segment=segment,
        )

        prompt = deep_research_prompt(
            domain=domain,
            company_name=company_name,
            search_results=_format_search_results(search_results),
        )

        # Deep research runs on its own lane (AI_API_KEY_2) so it does not
        # share a rate limit with the main pipeline.
        ai_fn = self._get_deep_ai_ask()
        try:
            from app.lead_research.research_json import research_response
            raw = research_response(ai_fn, prompt, "facts")
        except Exception as exc:
            logger.error("Deep research AI call failed for %s: %s", domain, exc)
            return []

        data = _parse_ai_json(raw)
        if not data:
            return []

        facts = [_dict_to_evidence(f) for f in data.get("facts", []) if isinstance(f, dict)]
        from app.lead_research.grounding import ground_evidence, source_blocks
        return guard_evidence_location(ground_evidence(facts, source_blocks(_format_search_results(search_results))))

    # -- private helpers ----

    def _screening_queries(self, email: str, domain: str) -> list[tuple[str, str]]:
        """Fast screening queries — identity + verification (used on every lead).

        Returns ``(query, template_label)`` pairs. Queries are only emitted
        when their anchor term is present. An empty ``domain`` would otherwise
        produce a bare ``site:`` query (e.g. ``"" site:linkedin.com/company``),
        which Tavily rejects with HTTP 400 "Query cannot consist only of site:
        operators" — the empty quoted string is stripped, leaving only the
        site: operator.

        Query set is MEASURED, not guessed. Across 506 live dossiers the
        citation yield per target was:

            site:linkedin.com/company   105 dossiers (20.9%)  <- kept
            site:bbb.org                  5 dossiers ( 1.0%)  <- dropped

        The BBB dork spent a credit on every single lead to be cited by one in
        a hundred, and every fact it ever produced (company name, phone,
        address) is also carried by the LinkedIn company page and the site
        crawl. Dropping it removes a paid call without removing a fact — the
        only kind of reduction that does not cost quality (CLAUDE.md §11).

        Since then the SAME judgment runs live: each template label is fed to
        the deterministic query-yield loop (query_learning), which auto-drops a
        template whose dispatched runs never once produced a verified citation
        (CLAUDE.md §7 — the hardcoded numbers become a continuous loop).
        """
        queries: list[tuple[str, str]] = []
        if (email or "").strip():
            queries.append((f'"{email}"', "screening:email"))
        if (domain or "").strip():
            queries.extend([
                (domain, "screening:domain"),
                (f'"{domain}" company', "screening:company"),
                (f'"{domain}" site:linkedin.com/company', "screening:linkedin_company"),
            ])
        return queries

    def _deep_queries(self, domain: str, location: str = "") -> list[tuple[str, str]]:
        """Deep-dive queries — growth/need signals (only for qualifying leads).

        Returns ``(query, template_label)`` pairs. Two measured corrections
        over the previous 6-query set:

        1. **The maps query is gone.** ``"google maps" OR "google business"``
           was cited by **0 of 506** dossiers — a guaranteed-waste credit on
           every deep lead. Its intent (does this company physically exist)
           is already served by the site crawl and the LinkedIn company page.

        2. **The licence query is no longer hardcoded to Texas.** Only 33 of
           505 dossiers (6.5%) are TX; the live mix is FL 37, TX 33, CT 19,
           IA 12, WI 11. So ``"{domain}" Texas contractor license`` was asking
           the wrong state's registry for ~93% of leads — a correctness bug,
           not just a wasted credit. The state now comes from the researched
           company location, and with no known location the query falls back
           to a state-neutral ``contractor license`` form rather than naming a
           state we have no evidence for (CLAUDE.md §12 — never invent a fact).

        The four surviving signal queries are the ones the evidence actually
        cites: bid/award (272 keyword hits in intent evidence), hiring (131),
        estimator (103), expansion (101). Each label feeds the query-yield loop
        so a template that stops producing verified citations is auto-dropped.
        """
        state = _license_region(location)
        license_query = (
            f'"{domain}" {state} contractor license'
            if state
            else f'"{domain}" contractor license'
        )
        return [
            (license_query, "deep:license"),
            (f'"{domain}" news construction', "deep:news"),
            (f'"{domain}" hiring estimator OR "cost estimator" OR "project manager"', "deep:hiring"),
            (f'"{domain}" "new office" OR expansion OR "opening location"', "deep:expansion"),
            (f'"{domain}" "awarded" OR "low bidder" OR "bid award" OR "contract award"', "deep:bidaward"),
        ]

    def _gather_search(
        self,
        search_fn: SearchFn,
        email: str,
        domain: str,
        queries: list[tuple[str, str]] | None = None,
        *,
        query_planner: Any | None = None,
        segment: str = "",
    ) -> list[dict[str, str]]:
        """Run multiple search queries (CONCURRENTLY) and merge unique results.

        Two-stage search breadth:
        - Screening (4 tuples): email, domain, company, LinkedIn
        - Deep (5 tuples, via ``research_deep``): license, news, hiring,
          expansion, bid-win

        ``queries`` are ``(query, template_label)`` pairs (label stable per
        template, used by the query-yield learn loop). When ``query_planner``
        is given (a :class:`~app.lead_research.query_learning.QueryYieldPlanner`)
        a template the loop has proven zero-verified is pruned HERE, before any
        search is issued — that is the whole credit-saving point: the pruned
        query never runs, so it costs nothing.

        The queries are independent network calls, so they run in a thread
        pool instead of one-after-another. Each search adapter call spins its
        own event loop (see search_adapter), so threads are safe; this is the
        biggest single reduction in per-lead latency (11-16 queries -> ~1
        round). ``seen_urls`` is only touched by the collecting thread, so
        dedup stays race-free.
        """
        if queries is None:
            pairs = self._screening_queries(email, domain)
        else:
            pairs = list(queries)

        # Learn-loop prune: drop templates proven to yield no verified citation
        # (> MIN_TRIALS runs, zero verified). No planner → keep everything.
        if query_planner is not None:
            pairs = [
                (q, lbl) for (q, lbl) in pairs
                if not query_planner.should_skip(lbl, segment)
            ]

        if not pairs:
            logger.debug("All search queries pruned by yield loop for %s", domain)
            return []
        q_strs = [q for q, _ in pairs]
        labels = [lbl for _, lbl in pairs]

        seen_urls: set[str] = set()
        results: list[dict[str, str]] = []

        # Preferred path: the real adapter runs all queries concurrently in ONE
        # event loop (thread-safe — providers hold a shared aiohttp session that
        # must stay in one loop). Fall back to a threaded fan-out for injected
        # plain-callable seams (test fakes, no aiohttp).
        many = getattr(search_fn, "search_many", None)
        if many is not None:
            # search_many returns one result-list per query, same order as input.
            batches = many(q_strs)
            for lbl, batch in zip(labels, batches, strict=True):
                urls = [r.get("url", "") for r in batch if r.get("url")]
                if query_planner is not None:
                    query_planner.note(lbl, urls, segment=segment)
                for r in batch:
                    url = r.get("url", "")
                    if url and url not in seen_urls:
                        seen_urls.add(url)
                        results.append(r)
            return results

        def _one(q: str, lbl: str) -> list[dict[str, str]]:
            try:
                found = list(search_fn(q))
            except Exception as exc:
                logger.debug("Search query %r failed: %s", q, exc)
                found = []
            if query_planner is not None:
                query_planner.note(lbl, [r.get("url", "") for r in found if r.get("url")], segment=segment)
            return found

        with ThreadPoolExecutor(max_workers=_search_workers(len(q_strs))) as ex:
            futures = [ex.submit(_one, q, lbl) for q, lbl in pairs]
            for fut in as_completed(futures):
                for r in fut.result():
                    url = r.get("url", "")
                    if url and url not in seen_urls:
                        seen_urls.add(url)
                        results.append(r)
        return results

    def _gather_site(self, fetch_fn: FetchPageFn, domain: str) -> str:
        """Fetch homepage and likely subpages for company info (CONCURRENTLY).

        Every successfully fetched page becomes a LABELED block —
        ``[PAGE: About us — https://acme.com/about]`` + text — so the AI can
        cite the EXACT page each fact came from. This is the root fix for the
        user's evidence complaint: the previous anonymous concatenation made it
        impossible for the model to know which block was ``/about``, so the
        only URL it could honestly cite was the bare domain root.
        """
        from app.lead_research.site_links import research_page_links

        def _one(url: str) -> tuple[str, str, str]:
            try:
                page = fetch_fn(url)
                if getattr(page, "ok", False):
                    html = getattr(page, "html", "")
                    reported_url = getattr(page, "url", "")
                    actual_url = reported_url.strip() if isinstance(reported_url, str) else ""
                    actual_url = actual_url or url
                    return actual_url, html, labeled_page_block(actual_url, html, max_chars=3000, requested_url=url)
            except Exception:
                pass
            return url, "", ""

        root = f"https://{domain}"
        actual_root, html, homepage = _one(root)
        if not homepage:
            for fallback in (f"https://www.{domain.removeprefix('www.')}/", f"http://{domain}/"):
                candidate_url, candidate_html, candidate_page = _one(fallback)
                if candidate_page:
                    actual_root, html, homepage = candidate_url, candidate_html, candidate_page
                    break
        discovered = research_page_links(html, actual_root)
        # Actual routes take precedence; guessed conventional paths remain a
        # bounded fallback for pages that publish no useful navigation.
        from urllib.parse import urljoin
        urls_to_try = list(dict.fromkeys(discovered + [
            urljoin(actual_root, "/" + path) for path in
            ("contact", "team", "about", "services", "projects", "careers")
        ]))[:8]
        chunks = [homepage] if homepage else []
        seen = {actual_root}
        with ThreadPoolExecutor(max_workers=min(6, len(urls_to_try))) as ex:
            futures = [ex.submit(_one, u) for u in urls_to_try]
            for fut in futures:
                url, _, chunk = fut.result()
                if chunk and url not in seen:
                    seen.add(url)
                    chunks.append(chunk)
        return "".join(chunks) or "(website not reachable)"
