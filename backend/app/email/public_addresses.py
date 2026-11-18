"""Canonical public HTML address extraction for discovery and research."""
from bs4 import BeautifulSoup
from urllib.parse import unquote
from app.email.email_cleaner import EMAIL_CLEAN_PATTERN, clean_emails


def public_addresses(html: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    for anchor in soup.find_all("a", href=True):
        href = anchor.get("href", "").strip()
        if not href.lower().startswith("mailto:"):
            continue
        mailto = clean_emails(EMAIL_CLEAN_PATTERN.findall(unquote(href.split(":", 1)[1].split("?", 1)[0])))
        visible = clean_emails(EMAIL_CLEAN_PATTERN.findall(anchor.get_text(" ")))
        joined = clean_emails(EMAIL_CLEAN_PATTERN.findall(anchor.get_text("", strip=True)))
        # Suppress a split suffix only within the anchor that proves the intact
        # address. A separately published obs@ address remains independent evidence.
        visible = [email for email in visible if not any(
            other != email and other.endswith(email) and other in joined for other in mailto)]
        anchor.replace_with(" ".join(mailto + visible))
    return clean_emails(EMAIL_CLEAN_PATTERN.findall(soup.get_text(" ")))
