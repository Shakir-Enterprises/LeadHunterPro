"""Validate extracted claims against the source text actually supplied to AI."""

from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import replace
from urllib.parse import urlsplit, urlunsplit

from app.lead_research.models import AIEvidence

_STOP = frozenset("a an the and or of to in on at for from by with as is are was were be been being its their our your it this that company team business firm has have provides provide offering offers performs perform uses holds email".split())
_NEGATIONS = frozenset({"not", "never", "without", "no"})
_ALIASES = {"construction": "construct", "contracting": "contract", "contractor": "contract", "contractors": "contract", "renovations": "renovation", "renovating": "renovation", "estimating": "estimate", "estimates": "estimate", "located": "locate", "location": "locate", "services": "service", "commercial": "commercial"}


def visible_text(value: str) -> str:
    value = re.sub(r"<([\w.+-]+@[^<>\s]+)>", r"\1", value or "")
    value = re.sub(r"<(script|style|noscript)\b[^>]*>.*?</\1>", " ", value or "", flags=re.I | re.S)
    value = re.sub(r"<[^>]+>", " ", value)
    return re.sub(r"\s+", " ", html.unescape(unicodedata.normalize("NFKC", value))).strip()


def normalized(value: str) -> str:
    return " ".join(re.findall(r"[\w]+", visible_text(value).casefold()))


def numbers(value: str) -> set[str]:
    return set(re.findall(r"(?<!\w)\d+(?:[.,]\d+)*(?:%|[kKmMbB])?", value or ""))


def content_words(value: str) -> set[str]:
    words = re.findall(r"[a-z]+", visible_text(value).casefold())
    result = set()
    for word in words:
        if word in _STOP:
            continue
        word = _ALIASES.get(word, word)
        if word.endswith("s") and len(word) > 4 and not word.endswith("ss"):
            word = word[:-1]
        result.add(word)
    return result


# Split only an explicit second predicate, keeping noun lists such as
# "shingles and roofing products" or "installation or repair" together.
_CLAUSE_BOUNDARY = re.compile(
    r"(?<=[.!?])\s+|\s*[;|]\s*|\s+(?:and|but|while|whereas)\s+"
    r"(?=(?:(?:does?|did|is|are|was|were|has|have|can|will)\s+(?:not|never)\b|"
    r"(?:provides|performs|offers|sells|employs|completes|completed)\b))",
    re.I,
)
_NAMED_SERVICES = frozenset({
    "installation", "repair", "maintenance", "renovation", "estimate",
    "takeoff", "plumbing", "consulting", "restoration", "remodeling",
})


def _supported_in_unit(claim: str, quote: str) -> bool:
    claim_text, quote_text = normalized(claim), normalized(quote)
    if not claim_text or not quote_text or not numbers(claim) <= numbers(quote):
        return False
    if (set(claim_text.split()) & _NEGATIONS) != (set(quote_text.split()) & _NEGATIONS):
        return False
    if claim_text in quote_text:
        return True
    words, quoted_words = content_words(claim), content_words(quote)
    # "Repair services" may paraphrase "repair". The bare word "services"
    # cannot stand in for an unspecified business activity.
    if "service" in words and "service" not in quoted_words:
        if words & quoted_words & _NAMED_SERVICES:
            words = words - {"service"}
    return bool(words) and words <= quoted_words


def _predicate_units(quote: str):
    # A shared subject belongs to the coordinated predicate, but never crosses
    # a sentence boundary. These units are only for checking; stored quotes
    # always remain the original verbatim source text.
    for statement in re.split(r"(?<=[.!?])\s+|\s*[;|]\s*", visible_text(quote)):
        parts = _CLAUSE_BOUNDARY.split(statement)
        match = re.match(r"^(.+?)\s+(?:does?|did|is|are|was|were|has|have|can|will|"
                         r"provides|performs|offers|sells|employs|completes|completed)\b", parts[0], re.I)
        subject = match.group(1) if match and len(match.group(1).split()) <= 8 else ""
        for index, part in enumerate(parts):
            if part.strip():
                yield part
                if index and subject:
                    yield subject + " " + part


def claim_supported(claim: str, quote: str) -> bool:
    """Require support within the same sentence or explicit predicate clause."""
    if normalized(claim) and normalized(claim) == normalized(quote):
        return True
    return any(_supported_in_unit(claim, unit) for unit in _predicate_units(quote))


def canonical_url(value: str) -> str:
    try:
        if re.search(r"[\s\[\]]", value or ""):
            return ""
        parsed = urlsplit((value or "").strip())
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            return ""
        return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/") or "/", parsed.query, ""))
    except ValueError:
        return ""


def escape_source_text(value: str) -> str:
    return re.sub(r"\[PAGE:", "[page text:", visible_text(value), flags=re.I)


def format_search_sources(results: list[dict[str, str]], max_results: int) -> str:
    """Escape provider text before adding our own trusted citation labels."""
    lines = []
    for item in results[:max_results]:
        url = canonical_url(item.get("url", ""))
        if not url:
            continue
        title = escape_source_text(item.get("title", "")).replace("[", "(").replace("]", ")")
        snippet = escape_source_text(item.get("snippet", ""))
        lines.append(f"- [{title}]({url}): {snippet}")
    return "\n".join(lines) or "(no search results available)"


def name_email_associated(name: str, email: str, quote: str) -> bool:
    """Require the name and exact inbox in one statement, allowing final punctuation."""
    if not name or not email:
        return False
    pattern = r"(?<![\w.+-])" + re.escape(email) + r"(?![\w+-]|\.[\w-])"
    for statement in re.split(r"(?<=[.!?])\s+", visible_text(quote)):
        match = re.search(pattern, statement, re.I)
        if match and identity_supported(name, {"statement": statement}):
            if not re.search(r"\b(?:not|never|no|without)\b", statement, re.I):
                return True
    return False


def identity_supported(value: str, sources: dict[str, str]) -> bool:
    words = content_words(value)
    return bool(words) and any(words <= content_words(text) for text in sources.values())


def source_blocks(context: str) -> dict[str, str]:
    """Read actual labeled pages/search snippets, never URLs invented by AI."""
    result: dict[str, str] = {}
    pattern = re.compile(r"\[PAGE:\s*[^\]\n]*?\s[—–-]\s+(https?://[^\]\s]+)\]\s*\n?(.*?)(?=\[PAGE:|\Z)", re.S)
    for match in pattern.finditer(context or ""):
        url = canonical_url(match.group(1))
        if url:
            block = match.group(2)
            # App-generated excerpts preserve full-DOM service text beyond
            # the prose limit. Keep each exact quote in its own predicate unit;
            # JSON keys or a separate brand label cannot support a rewritten
            # company-name-prefixed claim.
            units = []
            import json
            for line in re.findall(r"(?m)^\[RESEARCH EXCERPTS\] ([^\n]*)", block):
                try:
                    values = json.loads(line)
                except (TypeError, ValueError):
                    continue
                if isinstance(values, list):
                    units.extend(v["source_quote"] for v in values if isinstance(v, dict)
                                 and isinstance(v.get("source_quote"), str))
            block = re.sub(r"(?m)^\[RESEARCH EXCERPTS\] [^\n]*\n?", "", block)
            block = re.sub(r"(?m)^(\[COMPANY BRAND\]|\[PAGE IDENTITY\]|\[PAGE REQUEST\]) ([^\n]*)\n?",
                           lambda value: " | " + value.group(1) + " " + value.group(2) + " | ", block)
            result[url] = result.get(url, "") + " " + visible_text(" | ".join(units + [block]))
    for match in re.finditer(r"(?m)^-\s*\[([^\]]*)\]\((https?://[^)]+)\):\s*([^\n]*)", context or ""):
        url = canonical_url(match.group(2))
        if url:
            result[url] = result.get(url, "") + " " + visible_text(match.group(1) + " " + match.group(3))
    return result


def supporting_quote(claim: str, text: str, supplied_quote: str = "") -> str:
    text = visible_text(text)
    if supplied_quote:
        quote = visible_text(supplied_quote)
        if len(quote) <= 800 and normalized(quote) in normalized(text) and claim_supported(claim, quote):
            return quote
        if normalized(quote) in normalized(text):
            for sentence in re.split(r"(?<=[.!?])\s+", quote):
                if len(sentence) <= 800 and claim_supported(claim, sentence):
                    return sentence
        return ""
    sentences = re.split(r"(?<=[.!?])\s+|\s*[|]\s*", text)
    for i, sentence in enumerate(sentences):
        for candidate in [sentence, " ".join(sentences[i:i + 2])]:
            if len(candidate) <= 800 and claim_supported(claim, candidate):
                return candidate
    if len(text) <= 800 and claim_supported(claim, text):
        return text
    return ""


def ground_evidence(facts: list[AIEvidence], sources: dict[str, str]) -> list[AIEvidence]:
    """Keep unsupported observations visible as unverified, with a reason."""
    result = []
    canonical_sources = {canonical_url(url): text for url, text in sources.items() if canonical_url(url)}
    for fact in facts:
        if fact.confidence != "verified" and not (fact.source_url and fact.source_quote):
            result.append(fact)
            continue
        text = canonical_sources.get(canonical_url(fact.source_url), "")
        quote = supporting_quote(fact.claim, text, fact.source_quote) if text else ""
        source_url, source_note = fact.source_url, fact.source_note
        if not quote and fact.source_quote:
            matches = [(url, supporting_quote(fact.claim, source_text, fact.source_quote))
                       for url, source_text in canonical_sources.items()]
            matches = [(url, matched) for url, matched in matches if matched]
            if len(matches) == 1:
                source_url, quote = matches[0]
                source_note = "Citation corrected to the unique supplied page containing the exact supporting quote"
        if quote:
            result.append(replace(fact, confidence="verified", source_url=source_url,
                                  source_note=source_note, source_quote=quote, verification_method="source_text"))
        else:
            note = "claim not supported by the supplied source text" if text else "source URL was not supplied to the model"
            result.append(replace(fact, confidence="unverified", source_note=note, verification_method="", source_quote=""))
    return result

