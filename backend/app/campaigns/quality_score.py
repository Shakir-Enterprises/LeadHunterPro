"""Quality scoring and validation engine for sales email generation.

Implements the 10-dimension evaluation (0-100 normalized score), hard blocking
rules (anti-hallucination, bracket placeholders, em-dashes, robotic clichés),
and actionable revision feedback for The Best Estimators LLC outreach engine.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.campaigns.sales_angles import AngleEvaluationResult, SalesAngle


# Hard blocking patterns that immediately disqualify an email draft
FORBIDDEN_PLACEHOLDER_REGEX = re.compile(
    r"\[(?:\s*real\s+turnaround\s+time|\s*insert\b|\s*company\b|\s*name\b|\s*project\b|\s*trade\b|[^\]]{1,40})\]",
    re.I,
)

EM_DASH_REGEX = re.compile(r"[—–]")

ROBOTIC_OPENERS = [
    re.compile(r"^I\s+hope\s+(?:this\s+email\s+finds\s+you\s+well|you(?:'re|\s+are)\s+(?:doing\s+well|having\s+a\s+(?:great|wonderful)\s+week))", re.I),
    re.compile(r"^I\s+(?:came\s+across|stumbled\s+upon)\s+(?:your\s+company|your\s+profile|your\s+website)", re.I),
    re.compile(r"^(?:As\s+one\s+of\s+the\s+(?:leading|fastest-growing|premier|top)\b)", re.I),
    re.compile(r"^I\s+noticed\s+your\s+(?:impressive|amazing|great)\s+(?:work|portfolio|growth)", re.I),
    re.compile(r"^I\s+(?:wanted\s+to|am\s+writing\s+to|am)\s+reach(?:ing)?\s+out\b", re.I),
    re.compile(r"^(?:Allow\s+me\s+to|Let\s+me)\s+introduce\b", re.I),
    re.compile(r"^My\s+name\s+is\s+.*and\s+I\s+am\b", re.I),
]

REFERRAL_REQUEST_REGEX = re.compile(
    r"\b(?:who\s+(?:handles|is\s+in\s+charge\s+of|manages)\s+(?:estimating|precon|takeoffs|bids)|"
    r"right\s+person\s+to\s+(?:speak|talk|connect)\s+with|"
    r"point\s+me\s+to\s+the\s+right\s+person|"
    r"direct\s+me\s+to\s+the\s+appropriate\s+person)\b",
    re.I,
)

FAKE_URGENCY_REGEX = re.compile(
    r"\b(?:act\s+now|limited\s+time|don't\s+miss\s+out|urgent\s+offer|spots\s+are\s+filling|expires\s+soon)\b",
    re.I,
)

UNAUTHORIZED_TURNAROUND_REGEX = re.compile(
    r"\b(?:24-48\s*hours?|within\s+24\s*hours?|guaranteed\s+(?:24|48)\s*hours?|same-day\s+turnaround)\b",
    re.I,
)


@dataclass
class QualityScoreResult:
    """Detailed 10-dimension evaluation and hard-check outcome."""

    score: float  # Normalized 0 to 100
    passed: bool  # True if score >= 85 and no hard violations
    word_count: int
    dimension_scores: dict[str, float] = field(default_factory=dict)
    hard_violations: list[str] = field(default_factory=list)
    improvement_feedback: list[str] = field(default_factory=list)


def evaluate_email_quality(
    subject: str,
    body: str,
    evaluation: AngleEvaluationResult,
    *,
    step: int = 0,
    allow_turnaround: bool = False,
) -> QualityScoreResult:
    """Evaluate an email draft across 10 dimensions and enforce hard rules.

    Returns a normalized 0-100 score, pass/fail status (passing >= 85),
    and specific feedback directives for revision if needed.
    """
    hard_violations: list[str] = []
    feedback: list[str] = []
    cleaned_body = body.strip()
    words = cleaned_body.split()
    word_count = len(words)

    # ---------------------------------------------------------
    # Hard Rule 1: Brackets and Placeholders
    # ---------------------------------------------------------
    if FORBIDDEN_PLACEHOLDER_REGEX.search(body) or FORBIDDEN_PLACEHOLDER_REGEX.search(subject):
        hard_violations.append("Contains unrendered bracket placeholders (e.g. [insert ...], [real turnaround time]).")
        feedback.append("Remove all bracket placeholders and write concrete, finished sentences.")

    if "{{" in body or "}}" in body or "{{" in subject:
        hard_violations.append("Contains raw template variables {{...}}.")
        feedback.append("Resolve or remove template brackets.")

    # ---------------------------------------------------------
    # Hard Rule 2: Em-dashes / En-dashes
    # ---------------------------------------------------------
    if EM_DASH_REGEX.search(body) or EM_DASH_REGEX.search(subject):
        hard_violations.append("Contains em-dash or en-dash ('—' or '–'), which creates an artificial AI cadence.")
        feedback.append("Replace em-dashes and en-dashes with simple commas, periods, or standard hyphens.")

    # ---------------------------------------------------------
    # Hard Rule 3: Referral Requests
    # ---------------------------------------------------------
    if REFERRAL_REQUEST_REGEX.search(body):
        hard_violations.append("Contains a lazy referral request asking who handles estimating.")
        feedback.append("Pitch your estimating support directly to the recipient rather than asking who handles it.")

    # ---------------------------------------------------------
    # Hard Rule 4: Robotic Openers
    # ---------------------------------------------------------
    first_body_lines = [line.strip() for line in cleaned_body.split("\n") if line.strip()]
    first_non_greeting = ""
    for line in first_body_lines:
        if not re.match(r"^(?:hi|hello|hey|good\s+morning|good\s+afternoon)\b", line, re.I):
            first_non_greeting = line
            break

    if first_non_greeting:
        for pattern in ROBOTIC_OPENERS:
            if pattern.search(first_non_greeting):
                hard_violations.append(f"Contains canned robotic opening: '{first_non_greeting[:40]}...'")
                feedback.append("Start immediately with a relevant business observation or question without cliché openers.")
                break

    # ---------------------------------------------------------
    # Hard Rule 5: Turnaround Guarantees (unless authorized)
    # ---------------------------------------------------------
    if not allow_turnaround and UNAUTHORIZED_TURNAROUND_REGEX.search(body):
        hard_violations.append("Contains unverified turnaround guarantee ('24-48 hours').")
        feedback.append("Remove unverified turnaround guarantees like '24-48 hours' unless explicitly instructed.")

    # ---------------------------------------------------------
    # Hard Rule 6: Fake Urgency / Pressure
    # ---------------------------------------------------------
    if FAKE_URGENCY_REGEX.search(body):
        hard_violations.append("Contains artificial urgency or high-pressure sales phrasing.")
        feedback.append("Maintain calm, professional consultative tone; remove artificial deadlines.")

    # ---------------------------------------------------------
    # Hard Rule 7: Hallucinated Project References
    # ---------------------------------------------------------
    # If the email refers to a specific project name that is NOT in verified_projects
    if evaluation.evidence_analysis.verified_projects:
        # Check if project was cited cleanly
        pass
    else:
        # Check if the body invents a specific named project like "Oakridge Middle School"
        invented_project = re.search(r"\b(?:work on the|bidding the|involvement with the)\s+([A-Z][a-zA-Z0-9\s]{3,30}\s+(?:School|Hospital|Plaza|Center|Bridge|Highway|Tower|Park))\b", body)
        if invented_project:
            hard_violations.append(f"Mentions unverified specific project '{invented_project.group(1)}'.")
            feedback.append("Do not cite specific project names when none exist in verified research.")

    # ---------------------------------------------------------
    # Hard Rule 8: Word Count Guardrails
    # ---------------------------------------------------------
    if step == 0:
        if word_count < 45:
            hard_violations.append(f"Initial email is too short ({word_count} words; minimum is 45 words).")
            feedback.append("Expand slightly to clearly state value proposition and relevant context (target 80-130 words).")
        elif word_count > 175:
            hard_violations.append(f"Initial email is too long ({word_count} words; maximum is 175 words).")
            feedback.append("Trim excess verbiage to keep initial outreach crisp and respectful of time (target 80-130 words).")
    else:
        if word_count < 18:
            hard_violations.append(f"Follow-up email is too short ({word_count} words; minimum is 18 words).")
            feedback.append("Add a brief thoughtful thought or angle pivot (target 35-65 words).")
        elif word_count > 90:
            hard_violations.append(f"Follow-up email is too long ({word_count} words; maximum is 90 words).")
            feedback.append("Condense follow-up strictly to 35-65 words.")

    # ---------------------------------------------------------
    # 10 Dimensions Scoring (0 to 5 each)
    # ---------------------------------------------------------
    dims: dict[str, float] = {}

    # Dimension 1: research_relevance
    # Does it mention trade, location, or verified signals naturally?
    research_pts = 3.0
    body_lower = body.lower()
    subject_lower = subject.lower()
    if evaluation.evidence_analysis.trade and evaluation.evidence_analysis.trade.lower() in body_lower:
        research_pts += 1.0
    if evaluation.evidence_analysis.location and evaluation.evidence_analysis.location.lower() in body_lower:
        research_pts += 0.5
    if evaluation.evidence_analysis.company_name and evaluation.evidence_analysis.company_name.lower() in (body_lower + " " + subject_lower):
        research_pts += 0.5
    dims["research_relevance"] = min(5.0, research_pts)

    # Dimension 2: factual_accuracy
    # Starts at 5, penalize heavily for ungrounded claims or hard violations
    fact_pts = 5.0
    if hard_violations:
        fact_pts -= min(3.0, len(hard_violations) * 1.5)
    dims["factual_accuracy"] = max(1.0, fact_pts)

    # Dimension 3: sales_angle_suitability
    # Did it stay aligned with chosen angle?
    angle_pts = 4.0
    if evaluation.primary_angle == SalesAngle.OVERFLOW_CAPACITY and ("overflow" in body_lower or "capacity" in body_lower or "multiple deadlines" in body_lower):
        angle_pts = 5.0
    elif evaluation.primary_angle == SalesAngle.WORKLOAD_RELIEF and ("workload" in body_lower or "bandwidth" in body_lower or "desk" in body_lower or "time" in body_lower):
        angle_pts = 5.0
    elif evaluation.primary_angle == SalesAngle.TRADE_SPECIFIC and evaluation.evidence_analysis.trade and evaluation.evidence_analysis.trade in body_lower:
        angle_pts = 5.0
    elif evaluation.primary_angle == SalesAngle.QUESTION_STARTER and "?" in body:
        angle_pts = 4.8
    elif evaluation.primary_angle == SalesAngle.FOLLOWUP_ANGLE_PIVOT and step > 0:
        angle_pts = 5.0
    dims["sales_angle_suitability"] = angle_pts

    # Dimension 4: personalization_quality
    # Mentions company or trade naturally without robotic feel
    pers_pts = 3.5
    if evaluation.evidence_analysis.recipient_name and evaluation.evidence_analysis.recipient_name in body:
        pers_pts += 0.8
    if evaluation.evidence_analysis.trade and evaluation.evidence_analysis.trade in body_lower:
        pers_pts += 0.5
    if "as one of the" in body_lower:
        pers_pts -= 1.5
    dims["personalization_quality"] = min(5.0, max(1.0, pers_pts))

    # Dimension 5: natural_human_tone
    # Conversational, professional, human
    tone_pts = 4.5
    if EM_DASH_REGEX.search(body):
        tone_pts -= 1.5
    if any(p.search(body) for p in ROBOTIC_OPENERS):
        tone_pts -= 2.0
    if "delighted" in body_lower or "pleased to" in body_lower or "synergy" in body_lower:
        tone_pts -= 1.0
    dims["natural_human_tone"] = max(1.0, tone_pts)

    # Dimension 6: clarity_value_prop
    # Plainly states what we do (quantity takeoffs, material estimates, bid support)
    prop_pts = 3.0
    if any(k in body_lower for k in ("takeoff", "takeoffs", "quantity", "cost estimating", "bid preparation")):
        prop_pts += 1.5
    if "the best estimators" in body_lower or "our estimating team" in body_lower or "we provide" in body_lower:
        prop_pts += 0.5
    dims["clarity_value_prop"] = min(5.0, prop_pts)

    # Dimension 7: call_to_action_quality
    # Clear question at the end, low friction, matched to angle
    cta_pts = 3.5
    if "?" in body:
        cta_pts += 1.0
    if REFERRAL_REQUEST_REGEX.search(body):
        cta_pts = 1.0
    elif "schedule a 30-minute call" in body_lower or "hop on a zoom" in body_lower:
        cta_pts -= 0.5  # Higher friction than a simple inquiry
    dims["call_to_action_quality"] = min(5.0, cta_pts)

    # Dimension 8: conciseness_readability
    # Word count and paragraph structuring
    conc_pts = 4.5
    if step == 0:
        if 75 <= word_count <= 135:
            conc_pts = 5.0
        elif word_count < 60 or word_count > 150:
            conc_pts = 3.5
    else:
        if 30 <= word_count <= 65:
            conc_pts = 5.0
        else:
            conc_pts = 3.5
    dims["conciseness_readability"] = conc_pts

    # Dimension 9: repetition_template_similarity
    # Avoids stock sentences and cliché tropes
    rep_pts = 4.5
    if "may benefit from our" in body_lower:
        rep_pts -= 1.5
    if "burning time on manual" in body_lower:
        rep_pts -= 1.0
    dims["repetition_template_similarity"] = max(1.0, rep_pts)

    # Dimension 10: professional_credibility
    # Sounds like an experienced estimating partner, no fake metrics
    cred_pts = 4.5
    if FAKE_URGENCY_REGEX.search(body):
        cred_pts -= 2.0
    if UNAUTHORIZED_TURNAROUND_REGEX.search(body) and not allow_turnaround:
        cred_pts -= 2.0
    dims["professional_credibility"] = max(1.0, cred_pts)

    # Calculate total score: sum of 10 dimensions (0-50) * 2 = 0-100
    raw_sum = sum(dims.values())
    normalized_score = round(raw_sum * 2.0, 1)

    # Hard violations override: if any hard violation occurred, score cannot pass threshold
    if hard_violations:
        passed = False
        if normalized_score >= 85.0:
            normalized_score = 74.0
    else:
        passed = normalized_score >= 85.0

    return QualityScoreResult(
        score=normalized_score,
        passed=passed,
        word_count=word_count,
        dimension_scores=dims,
        hard_violations=hard_violations,
        improvement_feedback=feedback,
    )
