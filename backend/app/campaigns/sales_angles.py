"""Research-driven sales angle selection for construction estimating outreach.

Implements the 15 B2B sales angles for The Best Estimators LLC, evaluating
every prospect's verified evidence against company type, trade, active projects,
hiring signals, and previous communication to select the most commercially
intelligent, grounded sales strategy.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from app.lead_research.models import LeadDossier


class SalesAngle(str, Enum):
    """The 15 research-driven B2B sales angles."""

    DIRECT_SERVICE_OFFER = "direct_service_offer"
    WORKLOAD_RELIEF = "workload_relief"
    VERIFIED_PROJECT = "verified_project"
    OVERFLOW_CAPACITY = "overflow_capacity"
    BID_DEADLINE_PRESSURE = "bid_deadline_pressure"
    ESTIMATOR_HIRING_GAP = "estimator_hiring_gap"
    COST_EFFICIENCY = "cost_efficiency"
    QUANTITY_ACCURACY_RISK = "quantity_accuracy_risk"
    INDEPENDENT_REVIEW = "independent_review"
    WORK_SAMPLE_DEMO = "work_sample_demo"
    TRADE_SPECIFIC = "trade_specific"
    PARTNERSHIP = "partnership"
    QUESTION_STARTER = "question_starter"
    CREDIBILITY_CAPABILITIES = "credibility_capabilities"
    FOLLOWUP_ANGLE_PIVOT = "followup_angle_pivot"


@dataclass
class AngleDefinition:
    """Detailed metadata and copywriting guidelines for a sales angle."""

    angle: SalesAngle
    title: str
    description: str
    value_proposition: str
    cta_direction: str
    sample_hook_pattern: str


ANGLE_DEFINITIONS: dict[SalesAngle, AngleDefinition] = {
    SalesAngle.DIRECT_SERVICE_OFFER: AngleDefinition(
        angle=SalesAngle.DIRECT_SERVICE_OFFER,
        title="Direct Service Offer",
        description="Straightforward introduction of takeoff and cost estimating support tailored to their trade.",
        value_proposition="Accurate material takeoffs and quantity estimates that help your team bid consistently.",
        cta_direction="Ask if seeing a sample takeoff breakdown would be relevant for their upcoming bids.",
        sample_hook_pattern="I noticed your team's construction work across {location}.",
    ),
    SalesAngle.WORKLOAD_RELIEF: AngleDefinition(
        angle=SalesAngle.WORKLOAD_RELIEF,
        title="Workload & Bid Pressure Relief",
        description="Relieving the time-consuming takeoff burden during active bidding seasons.",
        value_proposition="Offloading the heavy takeoff and quantity measurement workload so your team can focus on project management and pricing.",
        cta_direction="Ask how their team currently manages takeoff volume during peak bid periods.",
        sample_hook_pattern="With active commercial work in {location}, bid preparation can take up significant team bandwidth.",
    ),
    SalesAngle.VERIFIED_PROJECT: AngleDefinition(
        angle=SalesAngle.VERIFIED_PROJECT,
        title="Verified Project-Specific Opportunity",
        description="Referencing a publicly verified project or bid involvement without pretending inside access.",
        value_proposition="Detailed trade takeoff support for upcoming bids of similar scope and scale.",
        cta_direction="Ask if external takeoff support would be useful on upcoming projects of similar scope.",
        sample_hook_pattern="I saw your team's involvement with {project} in {location}.",
    ),
    SalesAngle.OVERFLOW_CAPACITY: AngleDefinition(
        angle=SalesAngle.OVERFLOW_CAPACITY,
        title="Overflow Estimating Capacity",
        description="On-demand estimating bench when bid deadlines cluster in the same week.",
        value_proposition="Supplemental quantity takeoff support that expands your bid capacity without adding permanent payroll.",
        cta_direction="Ask if they ever use outside estimating support when multiple bid deadlines land in the same week.",
        sample_hook_pattern="When multiple tender deadlines hit simultaneously, takeoff capacity can quickly bottleneck.",
    ),
    SalesAngle.BID_DEADLINE_PRESSURE: AngleDefinition(
        angle=SalesAngle.BID_DEADLINE_PRESSURE,
        title="Bid Deadline & Time Pressure",
        description="Fast, reliable quantity turnarounds to prevent rushed bids or missed tender dates.",
        value_proposition="Quick, disciplined takeoffs that help you submit bids on time with full scope confidence.",
        cta_direction="Ask if they have any upcoming bid deadlines this month where takeoff support could save time.",
        sample_hook_pattern="Tight bid windows make it tough to get full quantity takeoffs completed without rushing.",
    ),
    SalesAngle.ESTIMATOR_HIRING_GAP: AngleDefinition(
        angle=SalesAngle.ESTIMATOR_HIRING_GAP,
        title="Estimator Hiring & Staffing Gaps",
        description="Bridge capacity while searching for or onboarding estimating staff.",
        value_proposition="Immediate, reliable takeoff coverage while your company recruits or trains estimating personnel.",
        cta_direction="Ask if supplemental takeoff assistance would be helpful while filling preconstruction roles.",
        sample_hook_pattern="Finding experienced estimators takes time, especially while bids keep coming in.",
    ),
    SalesAngle.COST_EFFICIENCY: AngleDefinition(
        angle=SalesAngle.COST_EFFICIENCY,
        title="Cost Efficiency & Flexible Resourcing",
        description="Pay-as-you-go estimating support as a cost-effective alternative to fixed overhead.",
        value_proposition="Flexible, project-based takeoff support that scales up or down with your bidding pipeline.",
        cta_direction="Ask whether flexible project-based estimating aligns with their current growth plans.",
        sample_hook_pattern="Keeping fixed estimating overhead balanced with seasonal bid flow is a common challenge for contractors.",
    ),
    SalesAngle.QUANTITY_ACCURACY_RISK: AngleDefinition(
        angle=SalesAngle.QUANTITY_ACCURACY_RISK,
        title="Quantity Accuracy, Scope Coverage & Risk Reduction",
        description="Preventing missed scope items and ensuring exact material takeoffs.",
        value_proposition="Comprehensive itemized material counts that reduce omissions and protect project margins.",
        cta_direction="Ask if an independent scope breakdown would be valuable on larger, complex bids.",
        sample_hook_pattern="Missing a single scope item on complex drawings can quickly erode project profitability.",
    ),
    SalesAngle.INDEPENDENT_REVIEW: AngleDefinition(
        angle=SalesAngle.INDEPENDENT_REVIEW,
        title="Independent Estimate Review / Second Opinion",
        description="Second set of eyes on high-stakes bids or large public tenders.",
        value_proposition="An independent quantity audit to cross-check in-house calculations before final submission.",
        cta_direction="Ask if a second opinion on material quantities would be useful on upcoming high-value proposals.",
        sample_hook_pattern="On high-value or high-risk tenders, having a second set of eyes on quantities provides peace of mind.",
    ),
    SalesAngle.WORK_SAMPLE_DEMO: AngleDefinition(
        angle=SalesAngle.WORK_SAMPLE_DEMO,
        title="Relevant Work Samples & Deliverable Demonstration",
        description="Demonstrating clear, clean Excel/Planswift takeoffs from similar trade work.",
        value_proposition="Formatted, transparent takeoff deliverables organized cleanly by trade division.",
        cta_direction="Offer to share a 1-page sample takeoff from a recent project so they can review the layout.",
        sample_hook_pattern="I wanted to share a quick example of how we format trade quantity takeoffs.",
    ),
    SalesAngle.TRADE_SPECIFIC: AngleDefinition(
        angle=SalesAngle.TRADE_SPECIFIC,
        title="Trade-Specific / Project-Type Expertise",
        description="Deep takeoff capability aligned directly to their specific trade specialty.",
        value_proposition="Trade-specific takeoff precision tailored to your exact scope, materials, and division requirements.",
        cta_direction="Ask if they are currently pricing any {trade} packages where takeoff support would help.",
        sample_hook_pattern="I noticed your focus on {trade} projects in {location}.",
    ),
    SalesAngle.PARTNERSHIP: AngleDefinition(
        angle=SalesAngle.PARTNERSHIP,
        title="Long-Term Estimating Partnership",
        description="Becoming a reliable, recurring takeoff partner that knows their bidding standards.",
        value_proposition="A dedicated outside estimating partner that learns your unit preferences and bidding templates over time.",
        cta_direction="Ask if they ever partner with external estimating firms for ongoing bid pipeline support.",
        sample_hook_pattern="Building an ongoing relationship with a trusted estimating team helps maintain steady bid volume.",
    ),
    SalesAngle.QUESTION_STARTER: AngleDefinition(
        angle=SalesAngle.QUESTION_STARTER,
        title="Question-Led Conversation Starter",
        description="Soft, respectful inquiry into their current estimating workflow without making assumptions.",
        value_proposition="Practical takeoff support ready when their team needs an extra set of hands.",
        cta_direction="Ask one simple, open question about how their estimating pipeline is looking this quarter.",
        sample_hook_pattern="I wanted to ask a quick question about your team's current estimating workflow.",
    ),
    SalesAngle.CREDIBILITY_CAPABILITIES: AngleDefinition(
        angle=SalesAngle.CREDIBILITY_CAPABILITIES,
        title="Experience, Credibility & Capabilities",
        description="Professional capability presentation across commercial, civil, and residential takeoffs.",
        value_proposition="Professional quantity takeoff and cost estimating support delivered to US contractors with accuracy and confidentiality.",
        cta_direction="Ask if exploring external takeoff capabilities would be worth a brief look for future work.",
        sample_hook_pattern="We support US commercial and residential contractors with detailed preconstruction takeoffs.",
    ),
    SalesAngle.FOLLOWUP_ANGLE_PIVOT: AngleDefinition(
        angle=SalesAngle.FOLLOWUP_ANGLE_PIVOT,
        title="Follow-Up Angle Pivot",
        description="Fresh perspective in follow-up outreach, adapting to prior context or in-house responses.",
        value_proposition="Flexible overflow support that complements in-house teams during sudden bid surges.",
        cta_direction="Ask if overflow takeoff help might be relevant even if they primarily handle estimating in-house.",
        sample_hook_pattern="I wanted to follow up briefly with a different perspective on your bidding pipeline.",
    ),
}


# Known trade keywords mapped to clean trade names
TRADE_KEYWORDS: dict[str, str] = {
    "electrical": "electrical",
    "electric": "electrical",
    "plumbing": "plumbing",
    "pipe": "plumbing & piping",
    "piping": "piping",
    "hvac": "HVAC & mechanical",
    "mechanical": "mechanical",
    "roofing": "roofing",
    "roof": "roofing",
    "drywall": "drywall & framing",
    "framing": "framing",
    "concrete": "concrete & masonry",
    "masonry": "masonry",
    "paving": "paving & asphalt",
    "asphalt": "paving",
    "painting": "painting & coatings",
    "paint": "painting",
    "flooring": "flooring",
    "earthwork": "earthwork & grading",
    "grading": "earthwork & grading",
    "excavation": "excavation & site work",
    "demolition": "demolition",
    "glazing": "glazing & glass",
    "steel": "structural steel",
    "insulation": "insulation",
    "landscaping": "landscaping & civil",
    "fire protection": "fire protection",
    "sprinkler": "fire protection",
    "general contractor": "general contracting",
    "general contracting": "general contracting",
    "builder": "building & construction",
}


@dataclass
class EvidenceAnalysis:
    """Classified research evidence separated into facts, signals, and gaps."""

    verified_facts: list[str] = field(default_factory=list)
    company_name: str = ""
    company_type: str = ""  # general_contractor | subcontractor | builder | commercial | residential
    trade: str = ""
    location: str = ""
    recipient_name: str = ""
    recipient_role: str = ""
    recipient_authority: str = ""  # owner_exec | estimator_precon | pm_super | general_inbox
    verified_projects: list[str] = field(default_factory=list)
    bidding_signals: list[str] = field(default_factory=list)
    hiring_signals: list[str] = field(default_factory=list)
    workload_signals: list[str] = field(default_factory=list)
    reasonable_inferences: list[str] = field(default_factory=list)
    missing_info: list[str] = field(default_factory=list)
    evidence_strength: str = "weak"  # strong | moderate | weak


@dataclass
class AngleEvaluationResult:
    """The strategic outcome of analyzing the prospect against the 15 angles."""

    primary_angle: SalesAngle
    secondary_angle: SalesAngle | None
    definition: AngleDefinition
    reasoning: str
    allowed_facts: list[str]
    forbidden_claims: list[str]
    value_proposition: str
    cta_direction: str
    evidence_analysis: EvidenceAnalysis


def analyze_research(dossier: LeadDossier) -> EvidenceAnalysis:
    """Classify and partition raw research evidence into structured signals.

    Ensures research is treated as verified evidence, separating confirmed facts
    from inferences and identifying missing signals.
    """
    analysis = EvidenceAnalysis()

    # 1. Company Name & Location
    analysis.company_name = (dossier.company.name or dossier.domain or "").strip()
    analysis.location = (dossier.company.location or "").strip()

    # 2. Extract verified facts backed by source URLs
    raw_facts: list[str] = []
    for group in (
        dossier.company.facts,
        dossier.person.evidence,
        dossier.intent.evidence,
        dossier.timing.events,
    ):
        for e in group:
            if getattr(e, "confidence", "") == "verified" and getattr(e, "claim", ""):
                claim = e.claim.strip()
                if claim and claim not in raw_facts:
                    raw_facts.append(claim)
    analysis.verified_facts = raw_facts

    # 3. Person & Authority
    person_name = (dossier.person.name or "").strip()
    person_role = (dossier.person.role or "").strip()
    analysis.recipient_name = person_name
    analysis.recipient_role = person_role

    role_lower = person_role.lower()
    if any(k in role_lower for k in ("owner", "president", "ceo", "principal", "partner", "founder", "vp", "vice president")):
        analysis.recipient_authority = "owner_exec"
    elif any(k in role_lower for k in ("estimator", "precon", "preconstruction", "estimating", "bid")):
        analysis.recipient_authority = "estimator_precon"
    elif any(k in role_lower for k in ("project manager", "pm", "superintendent", "director")):
        analysis.recipient_authority = "pm_super"
    else:
        email_lower = (dossier.email or "").lower()
        if any(k in email_lower for k in ("estimating", "estimator", "bid", "bids", "precon")):
            analysis.recipient_authority = "estimator_precon"
        else:
            analysis.recipient_authority = "general_inbox"

    # 4. Detect Trade
    industry_text = f"{dossier.company.industry} {analysis.company_name}".lower()
    for kw, trade_name in TRADE_KEYWORDS.items():
        if kw in industry_text:
            analysis.trade = trade_name
            break

    # If trade not found in industry, check verified facts
    if not analysis.trade:
        for f in raw_facts:
            f_lower = f.lower()
            for kw, trade_name in TRADE_KEYWORDS.items():
                if kw in f_lower:
                    analysis.trade = trade_name
                    break
            if analysis.trade:
                break

    # 5. Classify Company Type
    combined_text = f"{analysis.company_name} {dossier.company.industry} {' '.join(raw_facts)}".lower()
    if any(k in combined_text for k in ("general contractor", "gc", "general contracting", "commercial builder")):
        analysis.company_type = "general_contractor"
    elif any(k in combined_text for k in ("subcontractor", "trade contractor", "specialty contractor")):
        analysis.company_type = "subcontractor"
    elif any(k in combined_text for k in ("home builder", "residential builder", "custom home")):
        analysis.company_type = "residential_builder"
    elif analysis.trade:
        analysis.company_type = "subcontractor"
    else:
        analysis.company_type = "commercial_contractor"

    # 6. Extract Project Evidence (Verified Projects ONLY)
    project_indicators = re.compile(
        r"\b(?:project|featured project|completed|renovation|redevelopment|build-out|construction of|"
        r"middle school|elementary school|hospital|store|plaza|center|center redevelopment)\b",
        re.I,
    )
    for f in raw_facts:
        f_clean = f.strip()
        if project_indicators.search(f_clean):
            # Exclude generic claims like "completed over 50 projects" or "handles all types of projects"
            if not re.search(r"\b(?:over|hundreds of|many|various|all types of)\s+projects\b", f_clean, re.I):
                analysis.verified_projects.append(f_clean)

    # 7. Extract Bidding & Plan Holder Signals
    bid_indicators = re.compile(
        r"\b(?:fdot|plan holders?|planholder|bid proposal|invitation to bid|bidding|bid list|public tender|letting)\b",
        re.I,
    )
    for f in raw_facts:
        if bid_indicators.search(f):
            analysis.bidding_signals.append(f)

    # 8. Extract Hiring / Staffing Signals
    hiring_indicators = re.compile(
        r"\b(?:hiring|job opening|open position|recruiting|seeking|looking for)\s+(?:an?\s+)?(?:estimator|preconstruction|project manager)\b",
        re.I,
    )
    for f in raw_facts:
        if hiring_indicators.search(f):
            analysis.hiring_signals.append(f)

    # 9. Extract Workload & Expansion Signals
    workload_indicators = re.compile(
        r"\b(?:fastest-growing|expanding|new office|growing team|multi-million|million revenue|active work)\b",
        re.I,
    )
    for f in raw_facts:
        if workload_indicators.search(f):
            analysis.workload_signals.append(f)

    # 10. Record Inferences and Missing Information
    if not analysis.verified_projects:
        analysis.missing_info.append("No verified individual project names confirmed.")
    if not analysis.recipient_name:
        analysis.missing_info.append("No verified recipient personal first name (role or team greeting required).")
    if not analysis.trade:
        analysis.missing_info.append("Specific trade division unconfirmed (use general commercial takeoff language).")

    if analysis.company_type == "general_contractor":
        analysis.reasonable_inferences.append("Manages multi-trade bidding packages and preconstruction scopes.")
    elif analysis.company_type == "subcontractor" and analysis.trade:
        analysis.reasonable_inferences.append(f"Focuses heavily on detailed {analysis.trade} material and quantity measurements.")

    # Determine overall evidence strength
    if analysis.verified_projects or analysis.bidding_signals or analysis.hiring_signals:
        analysis.evidence_strength = "strong"
    elif len(analysis.verified_facts) >= 2 or (analysis.trade and analysis.location):
        analysis.evidence_strength = "moderate"
    else:
        analysis.evidence_strength = "weak"

    return analysis


def evaluate_sales_angles(
    dossier: LeadDossier,
    campaign_goal: str = "",
    sender_profile: str = "",
    step: int = 0,
    previous_email: str = "",
    previous_reply: str = "",
) -> AngleEvaluationResult:
    """Evaluate prospect evidence against the 15 angles and pick the primary strategy.

    Ensures that unsupported claims (e.g. fabricated projects, imaginary hiring needs)
    can NEVER be selected, guaranteeing commercial grounding and high reply relevance.
    """
    analysis = analyze_research(dossier)
    scores: dict[SalesAngle, float] = {angle: 0.0 for angle in SalesAngle}
    reasoning_notes: list[str] = []

    # Handle Follow-ups (Step > 0)
    if step > 0:
        reply_lower = (previous_reply or "").lower()
        if "in house" in reply_lower or "in-house" in reply_lower or "have our own" in reply_lower:
            scores[SalesAngle.FOLLOWUP_ANGLE_PIVOT] += 25.0
            scores[SalesAngle.OVERFLOW_CAPACITY] += 20.0
            scores[SalesAngle.INDEPENDENT_REVIEW] += 18.0
            reasoning_notes.append("Prospect indicated in-house estimating; pivoting to overflow capacity or 2nd opinion audit.")
        else:
            scores[SalesAngle.FOLLOWUP_ANGLE_PIVOT] += 15.0
            scores[SalesAngle.BID_DEADLINE_PRESSURE] += 12.0
            scores[SalesAngle.OVERFLOW_CAPACITY] += 10.0
            scores[SalesAngle.WORK_SAMPLE_DEMO] += 8.0
            reasoning_notes.append("Follow-up cadence; introducing fresh angle rather than repeating initial pitch.")

    # Signal 1: Verified Project Evidence
    if analysis.verified_projects:
        scores[SalesAngle.VERIFIED_PROJECT] += 20.0
        scores[SalesAngle.WORKLOAD_RELIEF] += 10.0
        reasoning_notes.append(f"Verified project signal observed ({len(analysis.verified_projects)} project facts).")
    else:
        # STRICT ANTI-HALLUCINATION RULE: If no project verified, project angle score is hard locked to 0
        scores[SalesAngle.VERIFIED_PROJECT] = -100.0

    # Signal 2: Hiring / Preconstruction Job Signals
    if analysis.hiring_signals:
        scores[SalesAngle.ESTIMATOR_HIRING_GAP] += 25.0
        scores[SalesAngle.OVERFLOW_CAPACITY] += 12.0
        reasoning_notes.append("Active estimator/precon hiring signal detected.")
    else:
        scores[SalesAngle.ESTIMATOR_HIRING_GAP] = -100.0

    # Signal 3: Active Bidding / Plan Holder Evidence
    if analysis.bidding_signals:
        scores[SalesAngle.BID_DEADLINE_PRESSURE] += 16.0
        scores[SalesAngle.WORKLOAD_RELIEF] += 14.0
        scores[SalesAngle.OVERFLOW_CAPACITY] += 12.0
        reasoning_notes.append("Bidding or plan holder activity documented.")

    # Signal 4: Specific Trade Identified
    if analysis.trade and analysis.trade != "general contracting":
        scores[SalesAngle.TRADE_SPECIFIC] += 14.0
        scores[SalesAngle.QUANTITY_ACCURACY_RISK] += 8.0
        scores[SalesAngle.WORK_SAMPLE_DEMO] += 6.0
        reasoning_notes.append(f"Specialized trade confirmed: {analysis.trade}.")

    # Signal 5: General Contractor / Commercial Builder
    if analysis.company_type == "general_contractor":
        scores[SalesAngle.OVERFLOW_CAPACITY] += 14.0
        scores[SalesAngle.WORKLOAD_RELIEF] += 12.0
        scores[SalesAngle.INDEPENDENT_REVIEW] += 8.0
        scores[SalesAngle.PARTNERSHIP] += 6.0
        reasoning_notes.append("General Contractor profile: benefits from multi-trade overflow and workload relief.")

    # Signal 6: Workload & Expansion Signals
    if analysis.workload_signals:
        scores[SalesAngle.WORKLOAD_RELIEF] += 12.0
        scores[SalesAngle.OVERFLOW_CAPACITY] += 10.0

    # Signal 7: Recipient Role / Authority
    if analysis.recipient_authority == "estimator_precon":
        # Estimators care about takeoff drudgery, line item measurement, and overflow relief
        scores[SalesAngle.WORKLOAD_RELIEF] += 10.0
        scores[SalesAngle.QUANTITY_ACCURACY_RISK] += 8.0
        scores[SalesAngle.OVERFLOW_CAPACITY] += 8.0
        scores[SalesAngle.INDEPENDENT_REVIEW] += 6.0
    elif analysis.recipient_authority == "owner_exec":
        # Owners care about bidding capacity, cost efficiency, and reliable partnership
        scores[SalesAngle.OVERFLOW_CAPACITY] += 10.0
        scores[SalesAngle.COST_EFFICIENCY] += 8.0
        scores[SalesAngle.PARTNERSHIP] += 6.0
        scores[SalesAngle.DIRECT_SERVICE_OFFER] += 6.0

    # Signal 8: Weak Research Fallbacks
    if analysis.evidence_strength == "weak":
        # When research is weak, DO NOT attempt high-assumption angles. Use soft question or direct service offer.
        scores[SalesAngle.QUESTION_STARTER] += 18.0
        scores[SalesAngle.DIRECT_SERVICE_OFFER] += 15.0
        scores[SalesAngle.CREDIBILITY_CAPABILITIES] += 10.0
        reasoning_notes.append("Sparse research evidence; prioritizing low-assumption question-led or direct service angle.")
    else:
        scores[SalesAngle.QUESTION_STARTER] += 2.0
        scores[SalesAngle.DIRECT_SERVICE_OFFER] += 4.0

    # Pick primary angle
    sorted_angles = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    primary_angle, best_score = sorted_angles[0]

    # Optional secondary complementary angle
    secondary_angle: SalesAngle | None = None
    if len(sorted_angles) > 1 and sorted_angles[1][1] > 5.0 and sorted_angles[1][0] != primary_angle:
        secondary_angle = sorted_angles[1][0]

    primary_def = ANGLE_DEFINITIONS[primary_angle]

    # Assemble allowed verified claims
    allowed_facts = list(analysis.verified_facts)
    if analysis.trade:
        allowed_facts.append(f"Company trade: {analysis.trade}")
    if analysis.location:
        allowed_facts.append(f"Company market: {analysis.location}")

    # Assemble explicit forbidden claims
    forbidden_claims = [
        "Do NOT invent projects, awards, or clients not listed in verified facts.",
        "Do NOT make fixed turnaround guarantees (e.g. 24-48 hours) unless authorized in sender details.",
        "Do NOT claim the prospect's team is struggling or falling behind.",
        "Do NOT use brackets [...] or template placeholders.",
        "Do NOT ask who handles estimating or request referrals to other contacts.",
        "Do NOT start with 'I hope you are doing well', 'I came across your company', or third-person Wikipedia bios.",
    ]
    if not analysis.verified_projects:
        forbidden_claims.append("Do NOT reference any specific past or current project names.")
    if not analysis.hiring_signals:
        forbidden_claims.append("Do NOT claim that the company is currently hiring an estimator.")

    # Tailor CTA direction
    cta_direction = primary_def.cta_direction
    if analysis.trade and "{trade}" in cta_direction:
        cta_direction = cta_direction.format(trade=analysis.trade)

    return AngleEvaluationResult(
        primary_angle=primary_angle,
        secondary_angle=secondary_angle,
        definition=primary_def,
        reasoning="; ".join(reasoning_notes) or "Standard commercial profile match.",
        allowed_facts=allowed_facts,
        forbidden_claims=forbidden_claims,
        value_proposition=primary_def.value_proposition,
        cta_direction=cta_direction,
        evidence_analysis=analysis,
    )
