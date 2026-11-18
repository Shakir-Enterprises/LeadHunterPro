"""Identity, evidence and rendering rules shared by all email paths."""

from __future__ import annotations

import re

from app.lead_research.grounding import claim_supported, content_words, normalized, numbers

COMPOSER_VERSION = "grounded-email-v5"
QA_MAX_SCORE = 110
OPT_OUT = "If you don't want further emails, reply Unsubscribe and we'll stop."
_SIGNOFF = re.compile(r"(?im)^\s*(?:best regards|kind regards|regards|sincerely|best|thanks),?\s*$")
_REFERRAL_REQUEST = re.compile(
    r"\b(?:right\s+(?:person|contact|colleague)|point\s+me\s+(?:to|toward|towards)|"
    r"put\s+me\s+in\s+touch|(?:someone|anyone|another\s+colleague)\s+(?:else\s+)?"
    r"(?:on\s+your\s+team\s+)?handles?\s+(?:the\s+)?estimating|"
    r"who\s+handles?\s+(?:the\s+)?estimating|"
    r"forward\s+(?:this|my\s+(?:email|note))\s+to\s+(?:the\s+)?"
    r"(?:right\s+)?(?:person|contact|colleague))\b", re.I,
)
_GRAMMAR_WORDS = content_words(
    "you your they their team company firm business based handle handling work working do does "
    "specializing specialise specializes specialize provide provides perform performs list lists listed "
    "website public information operate operates operating include includes including across "
    "focus focuses focused offer offers deliver delivers located location headquartered headquarters "
    "known for through page site services show shows say says according noticed saw see note notes "
    "can will could would may might should turnaround time within delivered i we my our read found have"
)


def clean_company_name(name: str) -> str:
    cleaned = re.sub(
        r"(?i)\s*,?\s*\b(?:LLC|L\.L\.C\.|Inc\.?|Corp\.?|Corporation|Co\.?|Company|Ltd\.?|Limited|PLLC|PC)\b\.?",
        "", name or "",
    ).strip().rstrip(",")
    return cleaned or (name or "").strip()


def natural_greeting(person: str, company: str, recipient_email: str = "") -> str:
    if person.strip():
        return f"Hi {person.strip().split()[0]},"
    mailbox = recipient_email.lower().split("@", 1)[0]
    if mailbox in {"estimating", "bids", "preconstruction", "quotes", "estimators"}:
        return "Hi Estimating team,"
    company = clean_company_name(company)
    return f"Hi {company} team," if company else "Hi there,"


def body_text(body: str, *, signature: str = "") -> str:
    body = (body or "").strip()
    if body.endswith(OPT_OUT):
        body = body[:-len(OPT_OUT)].rstrip()
    if signature.strip() and body.endswith(signature.strip()):
        body = body[:-len(signature.strip())].rstrip()
    body = re.sub(r"^\s*(?:hi|hello|dear)\b[^\n]{0,120}\n+", "", body, flags=re.I)
    match = _SIGNOFF.search(body)
    if match:
        body = body[:match.start()]
    return body.strip()


def has_referral_request(body: str) -> bool:
    return bool(_REFERRAL_REQUEST.search(body))


def with_opt_out(body: str) -> str:
    # A random word "stop", or an invented unsubscribe link, is not our footer.
    return body.rstrip() if body.rstrip().endswith(OPT_OUT) else body.rstrip() + "\n\n" + OPT_OUT


def split_script_signature(body: str) -> tuple[str, str]:
    match = _SIGNOFF.search(body or "")
    if match is None:
        return (body or "").strip(), ""
    # Preserve the saved sign-off as part of the signature.
    return body[:match.start()].strip(), body[match.start():].strip()


def sanitize_sender_input(value: str) -> str:
    value = (value or "").split("WRITING RULES FOR THE AI", 1)[0]
    return re.sub(r"\[[^\]]*\]", "", value).strip()


def sanitize_ai_body(value: str, *, company: str = "") -> str:
    del company
    if re.search(r"\{\{|\}\}|\[[^\]]+\]", value or ""):
        raise ValueError("AI draft contains an unresolved placeholder")
    if re.search(r"\b(?:fastest.growing|industry.leading|guarantee[sd]?)\b", value or "", re.I):
        raise ValueError("AI draft contains a claim requiring source validation")
    return body_text(value).replace("—", ",").replace("–", ",").strip()


def _sentences(value: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+|\n+", value) if part.strip()]


def _claim_words(value: str, company_name: str) -> set[str]:
    return content_words(value) - _GRAMMAR_WORDS - content_words(company_name)


def fact_referenced(body: str, fact: str, company_name: str = "") -> bool:
    required = _claim_words(fact, company_name)
    if not required:
        return False
    return any(
        required <= _claim_words(sentence, company_name)
        and numbers(fact) <= numbers(sentence)
        for sentence in _sentences(body)
    )


def followup_issues(body: str, previous_email: str) -> list[str]:
    if not previous_email.strip():
        return []
    previous = _sentences(body_text(previous_email))
    current = _sentences(body_text(body))
    if not previous or not current:
        return []
    issues = []
    if len(current[0].split()) >= 5 and normalized(current[0]) == normalized(previous[0]):
        issues.append("repeated_followup_opening")
    earlier_questions = {normalized(sentence) for sentence in previous if sentence.endswith("?")}
    if any(sentence.endswith("?") and normalized(sentence) in earlier_questions for sentence in current):
        issues.append("repeated_followup_question")
    return issues


def _approved_sender_sentences(details: str) -> list[str]:
    return [sentence for sentence in _sentences(details) if not re.search(
        r"\b(?:do not|don't|never|avoid|must not|cannot|not allowed|no promises)\b", sentence, re.I,
    )]


def approved_sender_statements(details: str) -> list[str]:
    return _approved_sender_sentences(details)


def claim_issues(body: str, subject: str, facts: list[str], *,
                 company_name: str = "", sender_details: str = "") -> list[str]:
    """Conservative checks per assertion; one shared keyword never proves a claim."""
    issues = []
    company_forms = [normalized(company_name), normalized(clean_company_name(company_name))]
    company_forms = [name for name in company_forms if name]
    for sentence in _sentences(body) + ([subject.strip()] if subject.strip() else []):
        lower = sentence.casefold()
        norm = normalized(sentence)
        sender = bool(re.match(r"^(?:at [^,]+,\s*)?(?:we|our|i|my)\b", lower))
        recipient = bool(re.match(r"^(?:you|your|they|their)\b", lower)) or any(
            norm.startswith(name + " ") or norm.startswith(name + " s ") for name in company_forms
        )
        nested = re.search(
            r"\b(?:you\s+(?:are|have|handle|provide|speciali[sz]e|need|face|plan|won|were|hired|opened|completed)|"
            r"your\s+(?:(?:team|company|firm|business|operations)\s+(?:is|are|has|have|handles?|focuses?|provides?|needs?)|"
            r"(?:growing|recent|new|upcoming|expanded|busy|backlog|expansion)))", lower,
        )
        claim_sentence = sentence
        if nested and nested.start() > 0:
            recipient, sender = True, False
            claim_sentence = sentence[nested.start():]
        if re.match(r"^(?:i|we)\s+(?:saw|noticed|read|found)\b", lower):
            recipient, sender = True, False
        achievement = bool(re.search(
            r"\b(?:won|awarded|founded|hired|expanded|opened|completed|certified|licensed|"
            r"guarantee[sd]?|upcoming expansion|years of experience|trusted by)\b", lower,
        ))
        hypothetical = bool(re.match(r"^(?:if|whether|could|would|may|might)\b", lower)) and not achievement
        fact_candidates = facts if not sender else _approved_sender_sentences(sender_details)
        invitation = bool(re.match(r"^(?:we|i)\s+(?:can|could|would|may|might)\s+"
                                   r"(?:discuss|talk|review|consider|explore|be glad|be happy)\b", lower))
        followup_note = bool(re.match(r"^(?:i(?:['’]m)?|we(?:['’]re)?)\s+(?:am\s+|are\s+|wanted to\s+)?"
                                      r"(?:follow(?:ing)? up|check(?:ing)? back)\b", lower))
        if sender and not hypothetical and not invitation and not followup_note and not sentence.endswith("?"):
            # A neutral explanation after 'so' does not approve a new offered service;
            # performance language in that explanation is checked separately below.
            assertion = re.split(r"\s+so\s+", sentence, maxsplit=1, flags=re.I)[0]
            words = _claim_words(assertion, company_name)
            if not words or not any(words <= _claim_words(approved, company_name)
                                    and numbers(assertion) <= numbers(approved)
                                    for approved in _approved_sender_sentences(sender_details)):
                issues.append("unsupported_sender_claim")
        if numbers(sentence):
            # Check numbers with their predicate/units in a single evidence item.
            wanted = _claim_words(sentence, company_name)
            numeric_supported = any(
                numbers(sentence) <= numbers(fact)
                and wanted <= (_claim_words(fact, company_name) | content_words("support request next available"))
                for fact in fact_candidates
            )
            if not numeric_supported:
                issues.append("unsupported_numeric_claim")
        if (recipient and not hypothetical and not sentence.endswith("?")) or achievement:
            words = _claim_words(claim_sentence, company_name)
            supported = bool(words) and any(
                words <= _claim_words(fact, company_name)
                and numbers(sentence) <= numbers(fact)
                and (bool(re.search(r"\b(?:not|never|no|without)\b", lower))
                     == bool(re.search(r"\b(?:not|never|no|without)\b", fact, re.I)))
                for fact in fact_candidates
            )
            if not supported:
                issues.append("unsupported_sender_claim" if sender else "unsupported_recipient_claim")
        sensitive_offer = bool(re.search(
            r"\b(?:free|complimentary|unlimited|discount(?:ed)?|at no cost|no charge|no commitment|no obligation)\b",
            lower,
        ))
        if sensitive_offer and not any(claim_supported(sentence, approved)
                                       for approved in _approved_sender_sentences(sender_details)):
            issues.append("unsupported_sender_offer")
        contact_pattern = r"https?://[^\s<>]+|\bwww\.[^\s<>]+|\b[\w.+-]+@[\w.-]+\.[a-z]{2,}"
        allowed_contacts = {value.rstrip(".,;:!?()").casefold() for approved in
                            _approved_sender_sentences(sender_details) + facts
                            for value in re.findall(contact_pattern, approved, re.I)}
        for contact in re.findall(contact_pattern, sentence, re.I):
            if contact.rstrip(".,;:!?()").casefold() not in allowed_contacts:
                issues.append("unsupported_contact_link")
        if re.search(r"\b(?:guarantee[sd]?|zero overruns|fastest.growing|industry.leading|"
                     r"ensur(?:e|es|ing)\s+(?:\w+\s+){0,3}(?:accuracy|efficiency|savings|success)|"
                     r"(?:guaranteed|error.free)\s+(?:accuracy|estimates|results))\b", lower):
            if not any(claim_supported(sentence, fact) for fact in fact_candidates):
                issues.append("unsupported_guarantee")
        if re.search(r"\b(?:accurate|accuracy|precise|precision|efficient|efficiency|savings|"
                     r"competitive|confidence|error.free)\b", lower):
            if not any(claim_supported(sentence, approved) for approved in
                       _approved_sender_sentences(sender_details) + facts):
                issues.append("unsupported_performance_claim")
        if re.search(r"\b(?:thanks for (?:your|the) (?:reply|interest)|as discussed|"
                     r"you (?:opened|read|responded)|following your interest)\b", lower):
            issues.append("unsupported_recipient_engagement")
    return list(dict.fromkeys(issues))


def render_email(main_body: str, *, greeting: str, signature: str, postal_address: str = "") -> str:
    return "\n\n".join(part for part in [greeting.strip(), main_body.strip(), signature.strip(), postal_address.strip(), OPT_OUT] if part)
