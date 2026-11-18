"""Check company identity and client fit using the supplied, verified sources."""

from __future__ import annotations

import re
from dataclasses import replace

from app.company_profile import get_profile
from app.engines.verification.industry_verifier import IndustryVerifier
from app.engines.verification.models import VerificationStatus
from app.lead_research.grounding import (
    canonical_url, claim_supported, identity_supported, numbers, visible_text,
)
from app.lead_research.models import AIEvidence
from app.lead_research.service_facts import company_identity_supported, service_context_details, verified_site_domains


def _attributed_statement(name: str, claim: str, quote: str) -> bool:
    """A neighbouring company's event cannot supply this company's predicate."""
    statements = re.split(r"(?<=[.!?])\s+", visible_text(quote))
    return any(company_identity_supported(name, {"statement": statement})
               and claim_supported(claim, statement) for statement in statements)


def _company_business_text(name: str, facts: list[AIEvidence], sources: dict[str, str],
                           own_domains: list[str]) -> str:
    """A customer's school or a linked review site is not this firm's business."""
    from urllib.parse import urlsplit
    from app.campaigns.email_policy import clean_company_name
    from app.lead_research.service_facts import _statement_excerpt
    forms = sorted({name.strip(), clean_company_name(name)}, key=len, reverse=True)
    pattern = re.compile(r"\b(?:" + "|".join(re.escape(form) for form in forms if form) +
        r")\s+(?:is|are|provides?|offers?|performs?|speciali[sz]es?|sells?|supplies?|"
        r"manufactures?|does? not (?:provide|perform))\b[^.!?\n]{0,500}", re.I)
    pieces = []
    for text in sources.values():
        for match in pattern.finditer(visible_text(text)):
            statement = match.group(0)
            # "Serving government clients" describes a contractor's customers,
            # not a government agency. Classify the attributed business/service
            # predicate, while retaining complete quotes on the evidence.
            pieces.append(_statement_excerpt(statement, name) or statement)
    for fact in facts:
        host = (urlsplit(canonical_url(fact.source_url)).hostname or "").casefold().removeprefix("www.")
        try:
            context, _ = service_context_details(fact.claim, fact.source_quote, name, own_site=host in own_domains)
            pieces.append(context)
        except ValueError:
            if company_identity_supported(name, {fact.source_url: fact.source_quote}):
                pieces.append(fact.source_quote)
            elif host in own_domains and re.match(r"^(?:(?:we|our company|the company)\s+)?"
                    r"(?:sells?|supplies?|manufactures?|does? not provide)\b", fact.claim, re.I):
                pieces.append(fact.claim)
    return " ".join(dict.fromkeys(pieces))


def verified_company_result(data: dict, facts: list[AIEvidence], sources: dict[str, str],
                            domain: str, email: str = "") -> tuple[dict, list[AIEvidence]]:
    result = dict(data)
    name = str(result.get("company_name", "")).strip()
    verified = [fact for fact in facts if fact.confidence == "verified"
                and fact.verification_method == "source_text"]
    if not name or not verified or not company_identity_supported(name, sources):
        result.update(company_name="", industry="", location="", is_our_client="unsure",
                      client_reason="The supplied evidence does not identify a company and its business.")
        result["website"] = f"https://{domain}"
        return result, facts

    scoped = []
    for fact in facts:
        sensitive = bool(numbers(fact.claim) or re.search(
            r"\b(?:won|awarded|founded|hired|expanded|opened|completed|certified|licensed)\b",
            fact.claim, re.I,
        ))
        if fact.confidence == "verified" and sensitive and not _attributed_statement(
                name, fact.claim, fact.source_quote):
            fact = replace(fact, confidence="unverified", verification_method="",
                           source_note="Source statement does not attribute this event to the researched company")
        scoped.append(fact)
    own_domains = verified_site_domains(name, sources, domain, email)
    def attributable(fact):
        if _attributed_statement(name, fact.claim, fact.source_quote):
            return True
        from urllib.parse import urlsplit
        url = canonical_url(fact.source_url)
        source = sources.get(url, "")
        host = (urlsplit(url).hostname or "").casefold().removeprefix("www.")
        if host not in own_domains or not company_identity_supported(name, {url: source}):
            return False
        try:
            service_context_details(fact.claim, fact.source_quote, name, own_site=True)
            return True
        except ValueError:
            # A short negative seller predicate on this identified company
            # page still supports exclusion; it is not an email service fact.
            return bool(re.match(r"^(?:(?:we|our company|the company)\s+)?"
                                 r"(?:sells?|supplies?|manufactures?|does? not provide)\b", fact.claim, re.I)
                        and claim_supported(fact.claim, fact.source_quote))
    scoped = [replace(fact, confidence="unverified", verification_method="",
                      source_note="Source statement is not attributable to the researched company")
              if fact.confidence == "verified" and not attributable(fact) else fact for fact in scoped]
    verified = [fact for fact in scoped if fact.confidence == "verified"]
    if not verified:
        result.update(company_name="", industry="", location="", is_our_client="unsure",
                      client_reason="The supplied evidence does not establish this company's business.")
        result["website"] = f"https://{domain}"
        return result, scoped

    company_sources = {url: text for url, text in sources.items()
                       if company_identity_supported(name, {url: text})}
    quote_text = _company_business_text(name, verified, company_sources, own_domains)
    industry = str(result.get("industry", "")).strip()
    location = str(result.get("location", "")).strip()
    if industry and not identity_supported(industry, {"business": quote_text}):
        # A matching directory snippet may state the business category beside
        # a cited company fact, rather than inside that fact's sentence.
        supported_listing = any(fact.source_type == "search_result"
            and company_identity_supported(name, {fact.source_url: fact.source_quote})
            and identity_supported(industry, {fact.source_url: sources.get(canonical_url(fact.source_url), "")})
            for fact in verified)
        if not supported_listing:
            industry = ""
    if location and not identity_supported(location, company_sources):
        location = ""
    classifier = IndustryVerifier()
    # Classification is checked against the actual supplied business pages, even
    # when the model selected a different useful fact (for example a founding date).
    decision = classifier.verify(company_name=name, title=industry, description=quote_text,
        website=f"https://{domain}", source="supplied_text", source_url=verified[0].source_url)
    profile = get_profile()
    excluded = bool(industry and (profile.is_non_client(industry) or profile.is_off_vertical(industry)))
    if decision.verification_status is VerificationStatus.verified and decision.business_type == "contractor":
        verdict = "unsure" if excluded else "yes"
        industry = industry or "Construction contractor"
    elif decision.verification_status is VerificationStatus.rejected or excluded:
        verdict = "no"
        if not industry and decision.business_type != "unknown":
            industry = decision.business_type.capitalize()
    else:
        verdict = "unsure"

    # Explain the result with evidence, rather than preserving a guessed buying need.
    business_fact = next((fact for fact in verified if classifier.verify(
        company_name=name, description=fact.source_quote,
    ).verification_status == decision.verification_status), verified[0])
    reason = ("Source evidence: " + business_fact.claim) if verdict in {"yes", "no"} else (
        "The supplied evidence does not establish whether this business is a buyer in the building trades."
    )
    website = str(result.get("website", ""))
    observed = {canonical_url(url) for url in sources if canonical_url(url)}
    if canonical_url(website) not in observed:
        website = f"https://{domain}"
    result.update(company_name=name, industry=industry, location=location,
                  website=website, is_our_client=verdict, client_reason=reason)
    result["verified_site_domains"] = own_domains
    return result, scoped
