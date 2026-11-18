"""Choose actual, same-site research routes from the homepage."""
import re
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

_TOPICS = ("service", "what-we-do", "expertise", "capabilities", "our-work", "portfolio",
           "about", "company", "project", "contact", "team", "leadership", "career", "job")
_FILES = (".pdf", ".jpg", ".jpeg", ".png", ".svg", ".zip", ".doc", ".docx")


def research_page_links(html: str, base_url: str, *, limit: int = 8) -> list[str]:
    base = urlsplit(base_url)
    domain = (base.hostname or "").lower().removeprefix("www.")
    choices: dict[str, int] = {}
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    links = [(anchor["href"], anchor.get_text(" ", strip=True)) for anchor in soup.find_all("a", href=True)]
    # A configured extractor may return Markdown rather than HTML. Its actual
    # links are research routes too; no URL is inferred from a heading.
    links.extend((url, label) for label, url in re.findall(r"(?<!!)\[([^\]]+)\]\((https?://[^\s)]+)(?:\s+\"[^\"]*\")?\)", html or ""))
    for href, text in links:
        try:
            parsed = urlsplit(urljoin(base_url, href.strip()))
            host = (parsed.hostname or "").lower().removeprefix("www.")
            if (parsed.scheme not in ("http", "https") or not domain or host != domain
                    or parsed.username or parsed.password or parsed.path.lower().endswith(_FILES)):
                continue
            label = (parsed.path + " " + text).casefold()
            ranks = [index for index, topic in enumerate(_TOPICS) if topic in label]
            if not ranks or (parsed.path.rstrip("/") or "/") == (base.path.rstrip("/") or "/"):
                continue
            url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, ""))
            choices[url] = min(ranks)
        except (TypeError, ValueError):
            continue
    def group(url):
        topic = _TOPICS[choices[url]]
        return ("contact" if topic == "contact" else "team" if topic in {"team", "leadership"}
                else "company" if topic in {"about", "company"} else "service" if choices[url] < 6 else "other")
    ordered = sorted(choices, key=lambda url: (choices[url], urlsplit(url).path.count("/"), url))
    # Reserve an observed route for each research purpose before a large
    # service-area menu consumes the entire page budget.
    selected = []
    for purpose in ("contact", "team", "company", "service", "other"):
        candidate = next((url for url in ordered if group(url) == purpose), None)
        if candidate:
            selected.append(candidate)
    return (selected + [url for url in ordered if url not in selected])[:max(0, limit)]
