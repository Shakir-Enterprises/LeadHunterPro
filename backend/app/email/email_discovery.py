"""Email discovery — harvest emails from a company website.

Extraction reuses the canonical format pattern and the existing format
validators in ``app.email`` (rule #14 — no new validation logic), so only
plausible, deduplicated, lowercased addresses leave this layer.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from app.email.email_cleaner import clean_emails
from app.email.public_addresses import public_addresses
from app.lead_research.public_fetch import fetch_public_page

logger = logging.getLogger(__name__)


class EmailDiscovery:

    CANDIDATE_PAGES = [
        "/",
        "/contact",
        "/contact-us",
        "/about",
        "/about-us",
    ]

    _SMART_LINK_KEYWORDS = (
        "contact",
        "about",
        "team",
        "staff",
        "leadership",
        "people",
        "directory",
        "office",
        "reach",
        "touch",
    )

    def __init__(self, *, timeout: int = 5, max_workers: int = 5) -> None:
        self._timeout = timeout
        self._max_workers = max_workers

    def discover(
        self,
        website: str,
    ) -> dict:
        emails: set[str] = set()
        sources: dict[str, str] = {}

        if not website:
            return {"emails": [], "count": 0, "sources": {}}

        base_url = website if website.startswith(("http://", "https://")) else f"https://{website}"
        domain = (urlparse(base_url).netloc or "").lower().removeprefix("www.")

        urls_to_fetch = [urljoin(base_url, page) for page in self.CANDIDATE_PAGES]

        def _fetch_page(url: str) -> tuple[str, str, str | None] | None:
            """Fetch one URL, returns (request_url, final_url, html_text) or None on failure."""
            try:
                response = fetch_public_page(
                    url,
                    timeout=self._timeout,
                )
                if not response.ok or not response.html:
                    return None
                final_url = getattr(response, "url", None) or url
                return (url, final_url, response.html)
            except Exception:
                return None

        def _extract_page_emails(html: str, page_url: str) -> tuple[set[str], list[str]]:
            """Extract clean emails from page HTML.

            Strips <script>, <style>, <noscript>, <svg> tags to prevent script/code leakage,
            extracts mailto: links and regex matches, and validates against is_acceptable_email.
            Also discovers candidate internal contact links.
            """
            found_on_page: set[str] = set()
            discovered_links: list[str] = []

            try:
                soup = BeautifulSoup(html, "html.parser")
            except Exception:
                return found_on_page, discovered_links

            # Strip non-visible script and style tags to avoid junk tokens
            for tag in soup(["script", "style", "noscript", "svg"]):
                tag.decompose()

            # Keep smart contact-link discovery; address extraction uses the shared parser.
            for a in soup.find_all("a", href=True):
                href = a.get("href", "").strip()
                if href and not href.lower().startswith(("mailto:", "#", "tel:", "javascript:")):
                    # Smart link detection for internal contact/team pages
                    full_link = urljoin(page_url, href)
                    link_parsed = urlparse(full_link)
                    link_domain = (link_parsed.netloc or "").lower().removeprefix("www.")
                    if link_domain == domain or not link_domain:
                        path_lower = link_parsed.path.lower()
                        if any(kw in path_lower for kw in self._SMART_LINK_KEYWORDS):
                            discovered_links.append(full_link)

            found_on_page.update(public_addresses(str(soup)))

            return found_on_page, discovered_links

        # Phase 1: Parallel fetch of candidate pages
        page_results: dict[str, tuple[str, str, str]] = {}
        with ThreadPoolExecutor(max_workers=min(self._max_workers, len(urls_to_fetch))) as executor:
            future_to_url = {executor.submit(_fetch_page, u): u for u in urls_to_fetch}
            for future in as_completed(future_to_url):
                res = future.result()
                if res:
                    page_results[res[0]] = res

        # Process in deterministic candidate order (homepage first)
        extra_urls: list[str] = []
        for req_url in urls_to_fetch:
            if req_url not in page_results:
                continue
            _, final_url, html = page_results[req_url]
            page_emails, disc_links = _extract_page_emails(html, final_url)
            for email in page_emails:
                emails.add(email)
                sources.setdefault(email, final_url)
            if disc_links and req_url == urls_to_fetch[0]:  # from homepage
                for link in disc_links:
                    if link not in urls_to_fetch and link not in extra_urls:
                        extra_urls.append(link)

        # Phase 2: If we found no/few emails, probe up to 2 discovered smart internal links
        if len(emails) < 2 and extra_urls:
            probe_urls = extra_urls[:2]
            with ThreadPoolExecutor(max_workers=len(probe_urls)) as executor:
                future_to_url = {executor.submit(_fetch_page, u): u for u in probe_urls}
                for future in as_completed(future_to_url):
                    res = future.result()
                    if not res:
                        continue
                    _, final_url, html = res
                    page_emails, _ = _extract_page_emails(html, final_url)
                    for email in page_emails:
                        emails.add(email)
                        sources.setdefault(email, final_url)

        # Batch format check + dedupe + lowercase
        cleaned = clean_emails(sorted(emails))
        sources = {e: sources.get(e, base_url) for e in cleaned}

        return {
            "emails": cleaned,
            "count": len(cleaned),
            "sources": sources,
        }
