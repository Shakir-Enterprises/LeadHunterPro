"""AI Lead Research — Intent + Timing Analysis (Stage 3).

Purely AI-reasoned: takes gathered company facts + person findings and
assesses whether the company likely needs preconstruction/estimation
services, and when the buying window is.

Safety rules enforced:
- Reasoning must be based on provided facts — no assumed facts.
- "unknown" when information is insufficient — never guess.
- Every supporting claim should cite a source_url where possible.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Protocol

from app.lead_research.models import AIEvidence, CompanyProfile, IntentAssessment, PersonFindings, TimingAssessment
from app.lead_research.prompts import intent_timing_prompt
from app.lead_research.provenance import guard_evidence_location

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Protocols
# ---------------------------------------------------------------------------

class AIAskFn(Protocol):
    def __call__(self, prompt: str) -> str: ...


# ---------------------------------------------------------------------------
# JSON parsing
# ---------------------------------------------------------------------------

def _parse_ai_json(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*\n?", "", text)
        text = re.sub(r"\n?```\s*$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        logger.warning("Failed to parse AI JSON response (length=%d)", len(raw))
        return {}


def _dict_to_evidence(d: dict[str, Any]) -> AIEvidence:
    return AIEvidence(
        claim=d.get("claim", ""),
        source_url=d.get("source_url", ""),
        source_type=d.get("source_type", ""),
        confidence=d.get("confidence", "unverified"),
        source_note=d.get("source_note", ""),
        source_quote=d.get("source_quote", ""),
    )


# ---------------------------------------------------------------------------
# IntentTimingAnalyzer
# ---------------------------------------------------------------------------

class IntentTimingAnalyzer:
    """Stage 3: buying-intent + timing analysis (AI reasoned).

    Takes a CompanyProfile + PersonFindings, builds a facts summary,
    and asks the AI to assess need + timing.
    """

    def __init__(self, *, ai_ask: AIAskFn | None = None) -> None:
        self._ai_ask = ai_ask

    def _get_ai_ask(self) -> AIAskFn:
        if self._ai_ask is None:
            from app.ai.structured import JSONAsk
            self._ai_ask = JSONAsk()
        return self._ai_ask

    def analyze(
        self,
        email: str,
        company: CompanyProfile,
        person: PersonFindings,
    ) -> tuple[IntentAssessment, TimingAssessment]:
        """Analyze buying intent and timing for this lead.

        Returns (intent, timing) tuple.
        """
        # Build facts summary from company + person
        facts_summary = self._build_facts_summary(company, person)

        prompt = intent_timing_prompt(
            email=email,
            company_name=company.name,
            industry=company.industry,
            facts_summary=facts_summary,
        )

        ai_fn = self._get_ai_ask()
        try:
            from app.lead_research.research_json import research_response
            raw = research_response(ai_fn, prompt, "intent")
        except Exception as exc:
            logger.error("AI call failed for %s: %s", email, exc)
            return (
                IntentAssessment(
                    needs_estimation="unknown",
                    reason=f"AI call failed: {exc}",
                ),
                TimingAssessment(
                    window="unknown",
                    reason=f"AI call failed: {exc}",
                ),
            )

        data = _parse_ai_json(raw)
        if not data:
            return (
                IntentAssessment(
                    needs_estimation="unknown",
                    reason="AI returned unparseable response",
                ),
                TimingAssessment(
                    window="unknown",
                    reason="AI returned unparseable response",
                ),
            )

        # Parse intent
        # Exact-page guard (same enforcement as company/person research): a
        # "verified" observation citing only a bare domain root is demoted, so
        # intent/timing never claims verification for an unlocatable source.
        evidence = guard_evidence_location(
            [_dict_to_evidence(e) for e in data.get("evidence", []) if isinstance(e, dict)]
        )
        events = guard_evidence_location(
            [_dict_to_evidence(e) for e in data.get("timing_events", []) if isinstance(e, dict)]
        )
        from app.lead_research.grounding import ground_evidence
        sources: dict[str, str] = {}
        for item in company.facts + person.evidence:
            if item.confidence == "verified" and item.verification_method == "source_text" and item.source_quote:
                sources[item.source_url] = sources.get(item.source_url, "") + "\n" + item.source_quote
        evidence = ground_evidence(evidence, sources)
        events = ground_evidence(events, sources)
        if data.get("needs_estimation") in {"yes", "no"} and not any(
            item.confidence == "verified" for item in evidence
        ):
            data["needs_estimation"] = "unknown"
            data["signal"] = ""
            data["reason"] = "No source-backed evidence supports a buying-intent assessment"
        if data.get("timing_window") in {"now", "soon", "later"} and not any(
            event.confidence == "verified" for event in events
        ):
            data["timing_window"] = "unknown"
            data["timing_reason"] = "No source-backed timing event supports a buying window"
        elif data.get("timing_window") in {"now", "soon", "later"}:
            dates = []
            for event in events:
                if event.confidence != "verified":
                    continue
                for value in re.findall(r"\b\d{4}-\d{2}-\d{2}\b|\b[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}\b",
                                        event.claim + " " + event.source_quote):
                    for pattern in ["%Y-%m-%d", "%b %d %Y", "%B %d %Y", "%b %d, %Y", "%B %d, %Y"]:
                        try:
                            dates.append(datetime.strptime(value, pattern).date())
                            break
                        except ValueError:
                            pass
            if not dates or max(dates) < datetime.now(timezone.utc).date():
                data["timing_window"] = "unknown"
                data["timing_reason"] = "No current dated source event supports a buying window"

        intent = IntentAssessment(
            needs_estimation=data.get("needs_estimation", "unknown"),
            signal=data.get("signal", ""),
            reason=data.get("reason", ""),
            evidence=evidence,
        )

        # Parse timing
        timing = TimingAssessment(
            window=data.get("timing_window", "unknown"),
            reason=data.get("timing_reason", ""),
            events=events,
        )

        return intent, timing

    def _build_facts_summary(
        self,
        company: CompanyProfile,
        person: PersonFindings,
    ) -> str:
        """Build a human-readable facts summary for the prompt."""
        lines = []

        if company.name:
            lines.append(f"Company: {company.name}")
        if company.industry:
            lines.append(f"Industry: {company.industry}")
        if company.location:
            lines.append(f"Location: {company.location}")
        if company.website:
            lines.append(f"Website: {company.website}")

        # Company facts
        if company.facts:
            lines.append("\nCompany facts:")
            for f in company.facts:
                prefix = "[verified]" if f.confidence == "verified" else "[unverified]"
                lines.append(f"  {prefix} {f.claim} (source: {f.source_url}; quote: {f.source_quote})")

        # Person findings
        if person.name:
            lines.append(f"\nContact person: {person.name} ({person.role})")
            lines.append(f"  Role relevant to estimation: {person.role_relevance}")
            lines.append(f"  Bound to email: {person.bound}")
        elif person.evidence:
            lines.append("\nPerson: not conclusively identified")
        if person.evidence:
            for e in person.evidence:
                prefix = "[verified]" if e.confidence == "verified" else "[unverified]"
                lines.append(f"  {prefix} {e.claim} (source: {e.source_url}; quote: {e.source_quote})")

        if not lines:
            return "(no facts available)"

        return "\n".join(lines)
