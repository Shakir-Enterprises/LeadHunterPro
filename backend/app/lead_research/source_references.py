"""Let inference select existing company excerpts instead of rewriting them."""

from __future__ import annotations

from copy import deepcopy
import json
import re
from urllib.parse import urlsplit

from app.lead_research.grounding import canonical_url


def company_source_catalog(prompt: str) -> dict[str, dict[str, str]]:
    catalog = {}
    seen = set()
    pattern = r"\[PAGE:\s*[^\n]*?\s[—–-]\s+(https?://[^\]\s]+)\]\s*\n?(.*?)(?=\[PAGE:|\Z)"
    for page in re.finditer(pattern, prompt, re.S):
        url = canonical_url(page.group(1))
        if not url:
            continue
        for raw in re.findall(r"(?m)^Exact service quotes: ([^\n]*)", page.group(2)):
            try:
                quotes = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(quotes, list):
                continue
            for quote in quotes:
                if not isinstance(quote, str) or not quote.strip() or len(quote) > 160:
                    continue
                if (url, quote) in seen or len(catalog) >= 60:
                    continue
                seen.add((url, quote))
                catalog[f"S{len(catalog) + 1:03}"] = {
                    "claim": quote, "source_quote": quote, "source_url": page.group(1),
                    "source_type": "homepage" if urlsplit(url).path == "/" else "website_other",
                    "source_note": "Published company service excerpt", "confidence": "verified",
                }
    return catalog


def reference_schema(schema: dict, catalog: dict) -> dict:
    schema = deepcopy(schema)
    schema["properties"]["facts"] = {"type":"array", "maxItems":1,
        "items":{"type":"object", "additionalProperties":False,
                 "properties":{"source_id":{"type":"string", "enum":list(catalog)}},
                 "required":["source_id"]}}
    schema["required"] = list(schema["properties"])
    return schema


def resolve_company_references(data: dict, catalog: dict) -> dict:
    # Unknown references raise instead of yielding a fabricated citation.
    return {**data, "facts":[dict(catalog[item["source_id"]]) for item in data["facts"]]}
