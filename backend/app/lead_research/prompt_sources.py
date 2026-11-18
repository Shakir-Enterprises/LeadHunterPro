"""Compact source text for inference; full source blocks remain the verifier input."""

from __future__ import annotations

import json
import re


def compact_page_sources(content: str) -> str:
    """Keep URLs, exact excerpts and contacts without repeating their metadata.

    DOM-derived service/contact excerpts include content beyond the prose limit.
    Pages without these excerpts retain their original prose. This function is
    only a prompt view: callers still ground returned evidence against the full
    original pages, never against generated summaries.
    """
    parts = re.split(r"(\[PAGE:\s*[^\n]*?\s[—–-]\s+https?://[^\]\s]+\]\s*\n?)", content or "")
    if len(parts) == 1:
        return content
    chunks = [parts[0]]
    repeated_identity: set[str] = set()
    for index in range(1, len(parts), 2):
        header, block = parts[index], parts[index + 1]
        lines, excerpts = [], []
        for marker, raw in re.findall(r"(?m)^\[(RESEARCH EXCERPTS|PUBLIC CONTACTS|COMPANY BRAND|PUBLIC COMPANY PROFILE)\] ([^\n]*)", block):
            try:
                value = json.loads(raw)
            except (TypeError, ValueError):
                # Malformed metadata remains visible as source data.
                lines.append('[' + marker + '] ' + raw)
                continue
            if marker == 'RESEARCH EXCERPTS' and isinstance(value, list):
                excerpts.extend(item['source_quote'] for item in value if isinstance(item, dict)
                                and isinstance(item.get('source_quote'), str))
            elif marker == 'PUBLIC CONTACTS' and isinstance(value, list):
                # Do not construct a name/email association from separate fields.
                quotes = [item['evidence_quote'] for item in value if isinstance(item, dict)
                          and isinstance(item.get('evidence_quote'), str)]
                lines.append('Contact quotes: ' + json.dumps(list(dict.fromkeys(quotes)), ensure_ascii=False))
            else:
                lines.append('[' + marker + '] ' + json.dumps(value, ensure_ascii=False, separators=(',', ':')))
        if excerpts:
            lines.append('Exact service quotes: ' + json.dumps(list(dict.fromkeys(excerpts)), ensure_ascii=False))
        for raw in re.findall(r"(?m)^\[PAGE IDENTITY\] ([^\n]*)", block):
            if raw not in repeated_identity:
                # Long title/footer bundles mostly repeat navigation. Separate
                # excerpts preserve exact words without joining distant clauses.
                identity = [raw] if len(raw) <= 600 else [raw[:300], raw[-300:]]
                lines.append('Published identity excerpts: ' + json.dumps(identity, ensure_ascii=False))
                repeated_identity.add(raw)
        for marker in ('PUBLIC EMAILS', 'PAGE REQUEST'):
            lines.extend('[' + marker + '] ' + value for value in re.findall(r'(?m)^\[' + marker + r'\] ([^\n]*)', block))
        prose = re.sub(r"(?m)^\[(?:RESEARCH EXCERPTS|PUBLIC CONTACTS|COMPANY BRAND|PUBLIC COMPANY PROFILE|PAGE IDENTITY|PUBLIC EMAILS|PAGE REQUEST|PUBLIC COMPANY LINKS|PUBLIC COMPANY CONTACTS)\] [^\n]*\n?", '', block).strip()
        # Exact service snippets are preferred over long repeated navigation.
        # Do not shorten evidence-poor pages, where prose is the only source.
        if excerpts and len(prose) > 900:
            prose = prose[:900]
        if prose:
            lines.append(prose)
        chunks.append(header + '\n'.join(lines) + '\n')
    return ''.join(chunks)
