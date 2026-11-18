"""Independent deterministic QA. Maximum score 110; every hard finding blocks."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from app.campaigns.composition_constants import BANNED_PHRASES, SERVICE_TERMS, STOPWORDS, WORD_COUNT_MAX, WORD_COUNT_MIN
from app.campaigns.email_policy import QA_MAX_SCORE, body_text, claim_issues, fact_referenced, followup_issues, has_referral_request
from app.lead_research.grounding import normalized


@dataclass
class IndependentQAResult:
    overall_score: float
    passed: bool
    hard_failures: list[str]
    dimension_scores: dict[str, float]
    findings: list[dict[str, Any]]
    failure_details: list[dict[str, Any]]


def _finding(kind: str, message: str, lost: int, *, severity: str = "hard", matched: str = "") -> dict:
    return {"type": kind, "severity": severity, "message": message,
            "points_lost": lost, "matched_text": matched}


def check_word_count(body: str) -> tuple[float, list[dict], int]:
    count = len(body.split())
    if WORD_COUNT_MIN <= count <= WORD_COUNT_MAX:
        return 15.0, [], 0
    return 0.0, [_finding("word_count", f"Body word count {count}; required {WORD_COUNT_MIN}-{WORD_COUNT_MAX}", 15, matched=str(count))], 15


def check_grammar(body: str) -> tuple[float, list[dict], int]:
    patterns = [r"\bi'd (?:very )?happy\b", r"\bi could of\b", r"\b(?:we|they) was\b",
                r"\btheir is\b", r"\byour welcome\b"]
    for pattern in patterns:
        match = re.search(pattern, body, re.I)
        if match:
            return 0.0, [_finding("grammar", "Incorrect grammar", 15, matched=match.group(0))], 15
    return 15.0, [], 0


def check_banned_phrases(body: str) -> tuple[float, list[dict], int]:
    found = [phrase for phrase in BANNED_PHRASES if phrase in body.casefold()]
    if not found:
        return 15.0, [], 0
    return 0.0, [_finding("banned_phrase", "Forbidden template phrase", 15, matched=phrase) for phrase in found], 15


def check_fact_grounding(body: str, verified_facts: list[str], *, subject: str = "",
                         company_name: str = "", sender_details: str = "",
                         selected_fact: str = "") -> tuple[float, list[dict], int]:
    issues = claim_issues(body, subject, verified_facts, company_name=company_name, sender_details=sender_details)
    if not verified_facts:
        issues.append("no_verified_facts")
    required = [selected_fact] if selected_fact else verified_facts
    if required and not any(fact_referenced(body, fact, company_name) for fact in required):
        issues.append("selected_fact_not_referenced" if selected_fact else "no_fact_referenced")
    if issues:
        return 0.0, [_finding("factual_accuracy", issue, 25, matched=issue) for issue in dict.fromkeys(issues)], 25
    return 25.0, [], 0


def check_service_relevance(body: str) -> tuple[float, list[dict], int]:
    found = [term for term in SERVICE_TERMS if term in body.casefold()]
    if not found:
        return 0.0, [_finding("service_relevance", "No estimating service is offered", 15)], 15
    if len(found) == 1:
        return 10.0, [_finding("service_relevance", "Only one service term", 5, severity="soft", matched=found[0])], 5
    return 15.0, [], 0


def check_naturalness(body: str) -> tuple[float, list[dict], int]:
    findings = []
    for phrase in ["here's how", "let me explain", "to sum it up"]:
        if phrase in body.casefold():
            findings.append(_finding("naturalness", "Generic AI phrase", 3, severity="soft", matched=phrase))
    if body.count("!") > 2:
        findings.append(_finding("naturalness", "Excessive exclamation marks", 2, severity="soft"))
    lost = min(10, sum(finding["points_lost"] for finding in findings))
    return float(10 - lost), findings, lost


def check_cta_quality(body: str) -> tuple[float, list[dict], int]:
    if not body.rstrip().endswith("?") or body.count("?") != 1:
        return 0.0, [_finding("cta_quality", "End with one question", 10)], 10
    if has_referral_request(body):
        return 0.0, [_finding("cta_quality", "Referral request is forbidden", 10)], 10
    return 10.0, [], 0


def check_repetition(body: str) -> tuple[float, list[dict], int]:
    words = re.findall(r"\b[a-zA-Z]+\b", body.casefold())
    sentences = [normalized(part) for part in re.split(r"(?<=[.!?])\s+|\n+", body) if len(part.split()) >= 5]
    duplicates = [sentence for sentence, count in Counter(sentences).items() if count > 1]
    ratio = len({word for word in words if word not in STOPWORDS}) / max(1, len(words))
    if duplicates or (len(words) >= 10 and ratio < .3):
        return 0.0, [_finding("repetition", "Excessive repetition", 5, matched=duplicates[0] if duplicates else f"ratio={ratio:.2f}")], 5
    if len(words) >= 10 and ratio < .5:
        return 3.0, [_finding("repetition", "Some repeated words", 2, severity="soft", matched=f"ratio={ratio:.2f}")], 2
    return 5.0, [], 0


def run_independent_qa(body: str, subject: str, verified_facts: list[str],
                       recipient_email: str = "", company_name: str = "", *,
                       signature: str = "", selected_fact: str = "",
                       sender_details: str = "", previous_email: str = "",
                       template_context: dict | None = None) -> IndependentQAResult:
    del recipient_email
    if template_context is not None:
        from app.campaigns.template_engine import template_issues
        data = {**template_context["data"], "body": body, "subject": subject}
        issues = template_issues(data, template_context["fact"], **template_context["options"])
        scores = dict(word_count=15.0, grammar=15.0, banned_phrases=15.0, factual_accuracy=25.0,
                      service_relevance=15.0, naturalness=10.0, cta_quality=10.0, repetition=5.0)
        findings = [_finding("template_rule", issue, 25) for issue in issues]
        return IndependentQAResult(0.0 if issues else QA_MAX_SCORE, not issues, issues, scores, findings, findings.copy())
    main = body_text(body, signature=signature)
    checks = [
        ("word_count", check_word_count(main)),
        ("grammar", check_grammar(main)),
        ("banned_phrases", check_banned_phrases(main)),
        ("factual_accuracy", check_fact_grounding(main, verified_facts, subject=subject,
            company_name=company_name, sender_details=sender_details, selected_fact=selected_fact)),
        ("service_relevance", check_service_relevance(main)),
        ("naturalness", check_naturalness(main)),
        ("cta_quality", check_cta_quality(main)),
        ("repetition", check_repetition(main)),
    ]
    scores = {name: result[0] for name, result in checks}
    findings = [finding for _, result in checks for finding in result[1]]
    followup_failures = followup_issues(main, previous_email)
    if followup_failures:
        scores["repetition"] = 0.0
        findings.extend(_finding("repetition", issue, 5) for issue in followup_failures)
    hard = list(dict.fromkeys(finding["type"] + ":" + finding["message"]
                             for finding in findings if finding["severity"] == "hard"))
    total = sum(scores.values())
    assert total <= QA_MAX_SCORE
    return IndependentQAResult(total, not hard and total >= 100, hard, scores, findings, findings.copy())
