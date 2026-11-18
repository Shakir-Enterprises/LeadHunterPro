"""Deterministic outreach from configured identity and verified service evidence."""
from __future__ import annotations

import hashlib
import re
from typing import Any
from urllib.parse import urlsplit

from app.campaigns.email_policy import approved_sender_statements, clean_company_name, normalized
from app.lead_research.grounding import canonical_url, claim_supported
from app.lead_research.service_facts import SERVICE_WORDS, concise_service_phrase, service_context_details

VERSION = "template-v9"
# The subject pool itself is unchanged. Keep its identity across body revisions
# so updating the composer cannot reset a company's campaign pattern cap.
SUBJECT_POOL_VERSION = "template-v7"
MAX_FOLLOWUPS = 2
OPENERS = (
    "I'm {name} with {company}.",
    "My name is {name}, and I represent {company}.",
    "This is {name} from {company}.",
    "I'm {name}, writing on behalf of {company}.",
    "{name} here from {company}.",
    "I'm {name}, reaching out from {company}.",
)
CONTEXTS = (
    "While looking into {company}, I noticed your work includes {context}.",
    "I took a look at {company} and noticed your focus on {context}.",
    "I noticed your work in {context} while researching {company}.",
    "In looking into {company}, I came across your team's work on {context}.",
)
SOURCE_CONTEXTS = (
    "While researching {company}, I noticed you cover {context}.",
    "I took a look at {company} and noticed your focus on {context}.",
    "I noticed your focus on {context} while looking into {company}.",
    "In researching {company}, your work in {context} caught my attention.",
)
BUSINESS_CONTEXTS = (
    "While researching {company}, I noticed you're {context}.",
    "I took a look at {company} and noticed your team operates as {context}.",
    "While looking into {company}, I learned that you're {context}.",
    "In researching {company}, your work as {context} caught my attention.",
)
GENERAL_CONTEXTS = (
    "I'm writing to offer estimating support for a defined scope when additional capacity would be useful.",
    "I wanted to introduce our estimating services as an option for a future bid scope.",
    "I'm reaching out about outside estimating capacity that can be scoped around specific bid documents.",
    "This note is about estimating support that can begin with a clearly defined drawing set.",
)
CTAS = (
    "Would extra estimating capacity help if several bid deadlines fall together?",
    "If estimating deadlines overlap, would outside support be useful for a defined scope?",
    "When your estimating workload peaks, would help on one bid scope be useful?",
    "Would another estimating resource help when bid work exceeds your internal capacity?",
    "Would backup estimating support be useful when your team's bid schedule fills up?",
    "If a bid needs more estimating capacity, would you consider help on a selected scope?",
)
SUBJECTS = (
    "{trade} estimating support for {company}",
    "Bid scope support for {company}",
    "{city}: {trade} quantity review",
    "{company}: estimating capacity for future bids",
    "Notes on {trade} bid quantities",
    "Estimating support in {city}",
    "{company}: support for a defined bid scope",
    "{trade} quantity takeoffs for {company}",
    "{city}: capacity for overlapping bid deadlines",
    "An additional estimating resource for {company}",
    "{trade} scope review in {city}",
    "{company}: help when estimating schedules fill up",
    "Outside support for {trade} estimates",
    "{city}: a conversation about bid capacity",
    "{company}: quantity review for future work",
    "Room for another {trade} estimate",
    "{company}: a focused estimating review",
    "{trade} bid quantities in {city}",
    "Estimating support around future deadlines",
    "{company}: scope and quantity support",
    "{city}: backup estimating capacity",
    "A defined {trade} estimating scope",
    "{company}: another resource for bid work",
    "Planning estimating support in {city}",
    "{trade} cost estimates for {company}",
    "Support when bid deadlines overlap",
    "{company}: reviewing quantities and scope",
    "{city}: support for a selected bid scope",
    "A focused review of {trade} quantities",
    "{company}: capacity alongside your estimating team",
    "{trade} estimating workload in {city}",
    "Discussing a manageable estimating scope",
)
OFFERS = {
    "electrical": (
        "We offer {services} for electrical bid scopes.",
        "Our electrical estimating support covers {services} for a defined bid scope.",
        "For electrical drawings, we can provide {services} within the agreed scope.",
        "We can prepare {services} for the electrical scope you select.",
    ),
    "plumbing": (
        "We offer {services} for plumbing bid scopes.",
        "Our plumbing estimating support covers {services} for a defined bid scope.",
        "For plumbing drawings, we can provide {services} within the agreed scope.",
        "We can prepare {services} for the plumbing scope you select.",
    ),
    "hvac": (
        "For HVAC bid scopes, we offer {services}.",
        "Our HVAC estimating support covers {services} for a defined bid scope.",
        "For HVAC drawings, we can provide {services} within the agreed scope.",
        "We can prepare {services} for the HVAC scope you select.",
    ),
    "roofing": (
        "We offer {services} for roofing plans and bid scopes.",
        "Our roofing estimating support covers {services} for a defined bid scope.",
        "For roofing drawings, we can provide {services} within the agreed scope.",
        "We can prepare {services} for the roofing scope you select.",
    ),
    "masonry": (
        "For masonry work, we offer {services} for the bid scope.",
        "Our masonry estimating support covers {services} for a defined bid scope.",
        "For masonry drawings, we can provide {services} within the agreed scope.",
        "We can prepare {services} for the masonry scope you select.",
    ),
    "general": (
        "We offer {services} for general construction bid scopes.",
        "Our construction estimating support covers {services} for a defined bid scope.",
        "For construction drawings, we can provide {services} within the agreed scope.",
        "We can prepare {services} for the construction scope you select.",
    ),
}
INDUSTRY_LINES = {
    "electrical": (
        "Electrical estimates often separate fixture and circuit quantities from installation scope.",
        "Lighting, power and distribution quantities often sit in separate sections of an electrical bid.",
        "Fixture schedules and circuit details often form distinct parts of an electrical estimate.",
        "Drawing revisions can change the quantities carried in an electrical bid.",
    ),
    "plumbing": (
        "Plumbing estimates often separate pipe and fixture quantities from installation scope.",
        "Pipe runs, fittings and fixtures often form separate lines in a plumbing estimate.",
        "Plumbing bid scopes commonly distinguish equipment connections from pipe and fixture quantities.",
        "Specification changes can affect material allowances in a plumbing estimate.",
    ),
    "hvac": (
        "HVAC estimates often separate equipment and duct quantities from installation scope.",
        "Equipment schedules and duct layouts often need separate quantity checks in an HVAC estimate.",
        "HVAC bid scopes commonly distinguish equipment, distribution and installation allowances.",
        "Drawing revisions can affect both equipment selections and duct quantities in HVAC bids.",
    ),
    "roofing": (
        "Roofing estimates often separate roof areas, edge details and material quantities.",
        "Roof areas, penetrations and perimeter details often form distinct parts of a roofing estimate.",
        "Roofing bid scopes commonly distinguish covering quantities from edge and flashing details.",
        "Specification changes can affect the material allowances carried in a roofing bid.",
    ),
    "masonry": (
        "Masonry estimates often separate wall areas, unit quantities and mortar allowances.",
        "Wall dimensions and opening sizes often affect the quantities carried in a masonry estimate.",
        "Masonry bid scopes commonly distinguish unit quantities from reinforcement and material allowances.",
        "Drawing revisions can change wall areas and opening deductions in a masonry bid.",
    ),
    "general": (
        "Construction estimates often separate trade quantities, scope exclusions and drawing revisions.",
        "Trade boundaries and drawing versions often need to stay clear in a construction estimate.",
        "Construction bid scopes commonly distinguish measured quantities from allowances and exclusions.",
        "Drawing revisions can affect quantities across several trades in a construction bid.",
    ),
}
BRIDGES = (
    "Scope boundaries and drawing versions help clarify what is included in an estimate.",
    "Clear quantities and documented exclusions give an estimating review a practical starting point.",
    "A focused estimating review can begin with one scope and the corresponding drawing set.",
    "A defined review scope helps keep outside estimating work aligned with the bid documents.",
)
PADDING_LINES = (
    "A clear drawing set helps make the scope of an estimating review easier to define.",
    "A defined starting scope can keep an estimating review focused on the relevant bid documents.",
    "Documented assumptions help keep later estimating questions connected to the quantities being reviewed.",
    "Keeping the drawing version clear helps define a useful starting point for an estimating review.",
)
SAMPLE_LINE = "A sample takeoff is available if you would like an example."
FOLLOWUP_ANGLES = {
    1: (
        "Drawing revisions and scope exclusions are easier to trace when they stay with the quantities being priced. That separation can make outside estimating support easier to scope when bid workloads overlap.",
        "A revision log can help separate quantities carried forward from items that need another check. Keeping those changes visible also makes it easier to define a focused estimating review alongside existing bid work.",
        "Scope exclusions can be easier to review when they are recorded beside the drawing version being priced. This gives an additional estimating resource a clearer starting point for a limited review.",
        "A focused quantity review can begin with the drawing version and the items selected for checking. That keeps the review defined without turning it into a new estimate of the entire bid.",
    ),
    2: (
        "It can be easier to discuss outside estimating support after the drawing set and deadline are clear. That helps define whether a bid needs a focused review or additional capacity for a particular scope.",
        "The timing of an estimating review often depends on the drawing version and the bid deadline. Those details help define a manageable scope for outside support when the next suitable opportunity comes along.",
        "A future bid may be an easier starting point once its documents and scope boundaries are settled. That makes it possible to discuss estimating capacity around a defined deadline rather than an open request.",
        "Estimating support can be planned around a specific scope instead of an ongoing commitment. A clear drawing set and target date help make that later discussion more concrete when additional capacity is useful.",
    ),
}
FOLLOWUP_CTAS = {
    1: (
        "If your estimating workload overlaps, would support with a focused review help?",
        "Would a separate review resource help when your estimators are committed to other bids?",
        "When bid work stretches estimating capacity, would a limited quantity review be useful?",
        "Would support with revision checks help if your estimating schedule fills up?",
    ),
    2: (
        "Would you prefer to revisit this when your estimating schedule needs more room?",
        "Would a later bid deadline be a better time to discuss extra estimating capacity?",
        "Should I leave this with you until your estimating workload calls for extra support?",
        "Would checking back around a future estimating deadline suit your planning better?",
    ),
}
CHECKLIST_ANGLES = (
    "Drawing revisions and scope exclusions are easier to trace when they stay with the quantities being priced. A short bid-review checklist is available to help organize those points ahead of a busy estimating deadline.",
    "A revision log can help separate quantities carried forward from items that need another check. A short checklist is available as a written reference when planning a focused estimating review alongside other bid work.",
    "Scope exclusions can be easier to review when they sit beside the drawing version being priced. A short bid-review checklist is available to help define those checks before arranging additional estimating support.",
    "A focused review can begin with the drawing version and the items selected for checking. A short checklist is available to keep those review points together when the estimating workload needs extra support.",
)
CHECKLIST_CTAS = (
    "Would that checklist help your estimating team plan a focused review?",
    "Would a written reference help when your estimating schedule fills up?",
    "Would the checklist be useful when planning extra estimating review capacity?",
    "Would those written review points help alongside your team's existing bid work?",
)
FOLLOWUP_SUBJECTS = {
    1: (
        "{company}: drawing revisions and estimating capacity",
        "A focused bid review for {company}",
        "{city}: planning capacity for revision checks",
        "Scope exclusions and {trade} review capacity",
    ),
    2: (
        "{company}: timing for a future estimating scope",
        "Future bid deadlines in {city}",
        "{trade} estimating capacity around a later bid",
        "{company}: planning a manageable estimating review",
    ),
}
LIMITED_PHRASES = ("sample takeoff", "relevant to work you are considering", "before deciding")


def stable_lead_id(dossier: Any, supplied: Any = None) -> str:
    value = supplied if supplied is not None else getattr(dossier, "lead_id", None)
    if value is None:
        value = dossier.email.strip().casefold()  # The shipping dossier store's primary key.
    value = str(value).strip()
    if not value:
        raise ValueError("A stable lead_id is required")
    return value


def _service_phrase(value: str) -> str:
    return concise_service_phrase(value)


def service_details(fact: Any, company: str, company_domain: str = "") -> tuple[str, str]:
    """Use a supported predicate or an own-site service phrase without rewriting evidence."""
    if fact is None:
        raise ValueError("A source-backed service fact is required")
    source_host = (urlsplit(canonical_url(fact.source_url)).hostname or "").casefold().removeprefix("www.")
    company_host = company_domain.casefold().strip().removeprefix("www.")
    own_site = bool(source_host and company_host and source_host == company_host)
    context, kind = service_context_details(fact.text, fact.source_quote, company, own_site=own_site)
    # Keep the observation about the service; the cited fact retains its area.
    context = re.sub(r"(\bservices?)\s+to\s+.+$", r"\1", context, flags=re.I)
    context = re.sub(r"\s+([,;:])", r"\1", context)
    acronyms = {"HVAC", "EV", "LED", "LVP", "PVC", "CPVC", "ADA", "BAS", "BMS"}
    brand = re.match(r"^([A-Z][A-Za-z-]+)\s+dealer\b", context, re.I) if kind == "business" else None
    if brand:
        acronyms.add(brand.group(1))
    context = re.sub(r"[A-Za-z]+", lambda match: match.group() if match.group() in acronyms else match.group().lower(), context)
    if kind == "business":
        article = "" if re.search(r"\b(?:contractors|electricians|plumbers|installers|builders)$", context) else "an " if re.match(r"[aeiou]|HVAC\b", context) else "a "
        context = article + context
    return context, kind


def service_context(fact: Any, company: str, company_domain: str = "") -> str:
    return service_details(fact, company, company_domain)[0]


def trade_for(context: str) -> str:
    for trade, pattern in (
        ("hvac", r"\bhvac\b|\bheating\b|\bair conditioning\b"),
        ("electrical", r"\belectrical\b|\belectricians?\b"),
        ("plumbing", r"\bplumbing\b|\bplumbers?\b|\bbackflow\b"),
        ("roofing", r"\broof(?:ing|s)?\b"),
        ("masonry", r"\bmasonry\b|\bbrick\b"),
    ):
        if re.search(pattern, context, re.I):
            return trade
    return "general"


def approved_services(details: str) -> str:
    statements = [value for value in approved_sender_statements(details)
                  if re.match(r"^(?:we|our|offer)\b", value, re.I)
                  and not re.search(r"\bsample\b|\b(?:not|never|without)\b", value, re.I)]
    text = " ".join(statements)
    services = []
    if re.search(r"\btakeoffs?\b", text, re.I):
        services.append("quantity takeoffs")
    if re.search(r"\bestimat(?:es?|ing|ion)\b", text, re.I):
        services.append("cost estimates")
    if not services:
        raise ValueError("An explicit approved estimating offer is required")
    return " and ".join(services)


def sentence_parts(body: str) -> list[str]:
    # Company suffixes such as Inc. are not separate sentences.
    protected = re.sub(r"\b(Inc|Ltd|Co|Corp)\.(?=\s)", lambda match: match.group(1) + "\u2024", body)
    return [part.replace("\u2024", ".").strip() for part in re.split(r"(?<=[.!?])\s+|\n+", protected) if part.strip()]


def repeated_phrases(text: str) -> list[str]:
    issues = ["repeated_phrase:" + phrase for phrase in LIMITED_PHRASES
              if len(re.findall(r"\b" + r"\s+".join(re.escape(word) for word in phrase.split()) + r"\b", text, re.I)) > 1]
    if len(re.findall(r"\bintroduc(?:e[ds]?|ing|tions?)\b", text, re.I)) > 1:
        issues.append("repeated_phrase:introduce/introduction")
    return issues


def coordinates(lead_id: str, step: int) -> tuple[int, int, int, int, int]:
    digest = hashlib.sha256((VERSION + "\0" + lead_id).encode()).digest()
    subjects = SUBJECTS if not step else FOLLOWUP_SUBJECTS[step]
    ctas = CTAS if not step else FOLLOWUP_CTAS[step]
    return digest[0] % len(OPENERS), digest[1] % len(CONTEXTS), digest[2] % len(ctas), (digest[3] + step) % len(subjects), digest[4] % len(BRIDGES)


def variant_id(lead_id: str, trade: str, step: int, *, subject_index: int | None = None,
               sample_enabled: bool = False, checklist_enabled: bool = False,
               general: bool = False) -> str:
    oi, fi, ci, si, ri = coordinates(lead_id, step)
    digest = hashlib.sha256((VERSION + "\0" + lead_id).encode()).digest()
    vi, ii, ai = digest[5] % len(OFFERS[trade]), digest[6] % len(INDUSTRY_LINES[trade]), digest[7] % 4
    si = si if subject_index is None else subject_index
    return (f"{VERSION}.{trade}.o{oi}.f{fi}.v{vi}.i{ii}.b{ri}.a{ai}.c{ci}.s{si}"
            f".t{int(sample_enabled and not step)}.k{int(checklist_enabled and step == 1)}.g{int(general)}.step{step}")


def subject_choices(lead_id: str, trade: str, company_name: str, city: str, step: int = 0,
                    *, sample_enabled: bool = False, checklist_enabled: bool = False,
                    general: bool = False) -> list[dict]:
    """Start at the lead's hash position; reservations may choose the next unused pattern."""
    patterns = SUBJECTS if not step else FOLLOWUP_SUBJECTS[step]
    start = coordinates(lead_id, step)[3]
    choices = []
    for offset in range(len(patterns)):
        index = (start + offset) % len(patterns)
        choices.append({
            "subject": patterns[index].format(
                trade="Construction" if general else trade.upper() if trade == "hvac" else trade.capitalize(),
                company=clean_company_name(company_name) or "your team", city=city),
            "subject_pattern_id": f"{SUBJECT_POOL_VERSION}.step{step}.s{index}",
            "template_variant_id": variant_id(lead_id, trade, step, subject_index=index,
                sample_enabled=sample_enabled, checklist_enabled=checklist_enabled, general=general),
        })
    return choices


def template_data(fact: Any, *, sender: dict, company_name: str, lead_id: str,
                  brief: str, sender_profile: str = "", step: int = 0,
                  previous_email: str = "", initial_email: str = "", sample_enabled: bool = False,
                  checklist_enabled: bool = False, company_domain: str = "",
                  allow_general: bool = False) -> dict:
    if step not in (0, 1, 2):
        raise ValueError("Maximum two follow-ups")
    if step and not previous_email.strip():
        raise ValueError("Follow-up requires the previous sent message")
    if not sender.get("company_name"):
        raise ValueError("Sender company name is required")
    oi, fi, ci, _, bi = coordinates(lead_id, step)
    digest = hashlib.sha256((VERSION + "\0" + lead_id).encode()).digest()
    general = fact is None
    if general and not allow_general:
        raise ValueError("A verified service fact is required when general templates are disabled")
    context, context_kind = ("", "general") if general else service_details(fact, company_name, company_domain)
    trade = trade_for(context)
    if not general and trade == "general":
        trade = trade_for(company_name)
    city_match = re.search(r"\bin\s+([A-Z][A-Za-z .'-]{1,40})$", context)
    city = city_match.group(1).rstrip(".") if city_match else "your area"
    if step:
        angles = CHECKLIST_ANGLES if checklist_enabled and step == 1 else FOLLOWUP_ANGLES[step]
        ctas = CHECKLIST_CTAS if checklist_enabled and step == 1 else FOLLOWUP_CTAS[step]
        # No repeated sender introduction or initial offer in follow-ups.
        paragraphs = [angles[digest[7] % len(angles)], ctas[ci]]
    else:
        intro = OPENERS[oi].format(name=sender["sender_name"], company=sender["company_name"])
        services = approved_services(brief + "\n" + sender_profile)
        contexts = GENERAL_CONTEXTS if general else BUSINESS_CONTEXTS if context_kind == "business" else SOURCE_CONTEXTS if context_kind == "source" else CONTEXTS
        sentences = [intro, contexts[fi].format(context=context, company=clean_company_name(company_name) or "your company"),
            OFFERS[trade][digest[5] % len(OFFERS[trade])].format(services=services),
            INDUSTRY_LINES[trade][digest[6] % len(INDUSTRY_LINES[trade])],
            SAMPLE_LINE if sample_enabled else BRIDGES[bi]]
        if len(" ".join(sentences + [CTAS[ci]]).split()) < 70:
            sentences.append(PADDING_LINES[bi])
        sentences.append(CTAS[ci])
        paragraphs = [" ".join(sentences[:2]), *sentences[2:]]
    choices = subject_choices(lead_id, trade, "" if general else company_name, city, step,
        sample_enabled=sample_enabled, checklist_enabled=checklist_enabled, general=general)
    return {"fact_id": fact.id if fact else "", "body": "\n\n".join(paragraphs), **choices[0],
            "subject_choices": choices, "lead_id": lead_id, "trade": trade, "step": step,
            "personalization_mode": "general" if general else "verified_service",
            "context_kind": context_kind,
            "sample_enabled": bool(sample_enabled and not step),
            "checklist_enabled": bool(checklist_enabled and step == 1)}


def template_issues(data: dict, fact: Any, *, sender: dict, company_name: str, lead_id: str,
                    brief: str, sender_profile: str = "", step: int = 0,
                    previous_email: str = "", initial_email: str = "", sample_enabled: bool = False,
                    checklist_enabled: bool = False, company_domain: str = "",
                    allow_general: bool = False) -> list[str]:
    """Independent slot/shape checks reject text outside the approved rule pools."""
    issues = []
    body = data.get("body", "")
    count = len(body.split())
    minimum, maximum = (40, 70) if step else (70, 100)
    if not minimum <= count <= maximum:
        issues.append(f"body_word_count:{count}; required:{minimum}-{maximum}")
    if data.get("fact_id") != (fact.id if fact else ""):
        issues.append("invalid_fact_id")
    if body.count("?") != 1 or not body.endswith("?"):
        issues.append("one_final_question_required")
    issues.extend(repeated_phrases(body + "\n" + data.get("subject", "")))
    parts = sentence_parts(body)
    if not step:
        if sender["sender_name"] not in " ".join(parts[:2]):
            issues.append("missing_sender_intro")
        if sender["company_name"] not in " ".join(parts[:2]):
            issues.append("missing_sender_company_intro")
    general = fact is None
    if general and not allow_general:
        issues.append("general_template_disabled")
    context, context_kind = ("", "general") if general else service_details(fact, company_name, company_domain)
    trade = trade_for(context)
    if not general and trade == "general":
        trade = trade_for(company_name)
    intros = {pattern.format(name=sender["sender_name"], company=sender["company_name"]) for pattern in OPENERS}
    if step:
        angles = CHECKLIST_ANGLES if checklist_enabled and step == 1 else FOLLOWUP_ANGLES[step]
        ctas = CHECKLIST_CTAS if checklist_enabled and step == 1 else FOLLOWUP_CTAS[step]
        allowed = {part for angle in angles for part in sentence_parts(angle)} | set(ctas)
        if not 2 <= len(parts) <= 3:
            issues.append("followup_sentence_count")
        if any(part in intros for part in parts):
            issues.append("repeated_sender_intro")
        if any(phrase in body.casefold() for phrase in ["sample takeoff", "we offer", "we provide"]):
            issues.append("repeated_initial_pitch")
        if not previous_email.strip():
            issues.append("missing_previous_message")
        prior_questions = {normalized(part) for part in sentence_parts(previous_email + "\n" + initial_email) if part.endswith("?")}
        if parts and normalized(parts[-1]) in prior_questions:
            issues.append("repeated_followup_question")
    else:
        offers = {pattern.format(services=approved_services(brief + "\n" + sender_profile)) for pattern in OFFERS[trade]}
        context_pool = GENERAL_CONTEXTS if general else BUSINESS_CONTEXTS if context_kind == "business" else SOURCE_CONTEXTS if context_kind == "source" else CONTEXTS
        contexts = {pattern.format(context=context, company=clean_company_name(company_name) or "your company") for pattern in context_pool}
        allowed = intros | contexts | offers | set(INDUSTRY_LINES[trade]) | set(BRIDGES) | set(PADDING_LINES) | set(CTAS)
        if sample_enabled:
            allowed.add(SAMPLE_LINE)
        if not any(part in contexts for part in parts):
            issues.append("initial_context_missing" if general else "verified_context_missing")
        if not any(offer in parts for offer in offers):
            issues.append("approved_trade_offer_missing")
        if fact and any(normalized(fact.text) == normalized(part) for part in parts):
            issues.append("standalone_fact_sentence")
    if any(part not in allowed for part in parts):
        issues.append("unapproved_template_sentence")
    if not sample_enabled and "sample takeoff" in body.casefold():
        issues.append("sample_offer_disabled")
    if not checklist_enabled and re.search(r"\bchecklists?\b", body, re.I):
        issues.append("checklist_offer_disabled")
    city_match = re.search(r"\bin\s+([A-Z][A-Za-z .'-]{1,40})$", context)
    city = city_match.group(1).rstrip(".") if city_match else "your area"
    choices = subject_choices(lead_id, trade, "" if general else company_name, city, step,
        sample_enabled=sample_enabled, checklist_enabled=checklist_enabled, general=general)
    selected = next((choice for choice in choices if choice["subject"] == data.get("subject")), None)
    if selected is None:
        issues.append("unexpected_template_subject")
    elif data.get("template_variant_id") != selected["template_variant_id"]:
        issues.append("invalid_template_variant_id")
    if selected and data.get("subject_pattern_id", selected["subject_pattern_id"]) != selected["subject_pattern_id"]:
        issues.append("invalid_subject_pattern_id")
    expected = template_data(fact, sender=sender, company_name=company_name, lead_id=lead_id,
        brief=brief, sender_profile=sender_profile, step=step, previous_email=previous_email,
        initial_email=initial_email, sample_enabled=sample_enabled, checklist_enabled=checklist_enabled,
        company_domain=company_domain, allow_general=allow_general)
    for key in ("personalization_mode", "context_kind"):
        if data.get(key, expected[key]) != expected[key]:
            issues.append("invalid_" + key)
    if body != expected["body"]:
        issues.append("variant_body_mismatch")
    if "subject_choices" in data and data["subject_choices"] != expected["subject_choices"]:
        issues.append("invalid_subject_choices")
    if "\n" in data.get("subject", "") or "\r" in data.get("subject", "") or not data.get("subject"):
        issues.append("invalid_subject")
    if len(parts) >= 2:
        def grams(value):
            words = re.findall(r"\w+", value.casefold())
            return {tuple(words[i:i+5]) for i in range(max(0, len(words)-4))}
        if grams(parts[-1]) & grams(parts[-2]):
            issues.append("cta_repeats_previous_paragraph")
    return list(dict.fromkeys(issues))
