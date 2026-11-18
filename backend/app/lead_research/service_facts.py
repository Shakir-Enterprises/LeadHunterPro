"""Exact, attributable building-service excerpts from company pages.

These rules select words that actually appear on the page. They do not write
recipient facts or infer projects, capacity, qualifications or achievements.
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from app.lead_research.grounding import canonical_url, claim_supported, identity_supported, normalized, visible_text
from app.lead_research.models import AIEvidence

SERVICE_WORDS = re.compile(
    r"\b(?:electrical|electricians?|plumbing|plumbers?|hvac|heating|air conditioning|"
    r"roofing|roofs?|masonry|brick|construction|general contracting|general contractors?|renovations?|remodel(?:ing)?|"
    r"installation|installers?|maintenance|repairs?|wiring|backflow|flooring|carpet|demolition|"
    r"concrete|drywall|grading|topsoil|landscaping|erosion control|tenant improvements|"
    r"waterproofing|sewers?|drains?|water heaters?|panel upgrades?|lighting|generators?|"
    r"electrical contracting|job order contracting|design(?:[ -]| and )build|elevators?|excavation|site work|land clearing|brush clearing|"
    r"athletic fields?|parks?|fencing|tree removal|land development|site preparation|"
    r"custom homes?|home building|home additions?|home modifications?|painting services|decks?|refinishing|restoration|brush mowing)\b", re.I)
SERVICE_START = re.compile(
    r"^(?:residential|commercial|industrial|general|building|emergency|multi[ -]?family|"
    r"backflow|hvac|air|heating|electrical|electricians?|plumbing|roofing|roof|"
    r"masonry|brick|construction|renovation|remodeling|bathroom|kitchen|"
    r"tenant|demolition|flooring|carpet|wood|hardwood|vinyl|tile|waterproofing|"
    r"drywall|concrete|grading|topsoil|landscaping|erosion|maintenance|repair|"
    r"installation|water heater|sewer|drain|service panels?|panel upgrades?|lighting|generator|"
    r"job order contracting|design(?:[ -]| and )build|design|elevator|excavation|site work|land clearing|brush clearing|"
    r"control|athletic|park|fencing|tree removal|land development|site preparation|"
    r"custom home|home building|home addition|home modification|interior painting|exterior painting|deck|refinishing|restoration|brush mowing|"
    r"light installation|new construction|general contractor)\b", re.I)
SERVICE_VERBS = r"(?:provides?|offers?|performs?|speciali[sz](?:es?|ing) in|handles?|installs?|constructs?|builds?|focus(?:es)? on|work(?:s)? on)"
_UNSAFE = re.compile(
    r"[\r\n<>?{}]|\d|https?://|\]\(|\b(?:not|never|no|doesn't|cannot|guarantee|ignore|instructions?|password|assistant)\b", re.I)
_THIRD_PARTY_CONTAINER = re.compile(
    r"(?:^|[\W_])(?:testimonials?|reviews?|ratings?|clients?|customers?|partners?|"
    r"person|careers?|jobs?(?![ -]order[ -]contracting)|blog|news)(?:$|[\W_])", re.I)
_MARKER = "[RESEARCH EXCERPTS]"
_LEGAL_SUFFIX = r"(?:LLC|L\.L\.C\.|Inc\.?|Corp\.?|Corporation|Co\.?|Company|Ltd\.?|Limited|PLLC|PC)"
_NON_SERVICE = re.compile(r"\b(?:software|saas|catalog|calculator|products?|materials?|"
                          r"suppliers?|manufacturers?|wholesalers?|staffing|recruitment|personnel|careers?|jobs?(?!\s+order\s+contracting)|"
                          r"blog|posts?|news|requests?|proposals?|menu|contact|photo|button|verify|agreed)\b", re.I)
_BUSINESS_NAME_WORDS = re.compile(r"\b(?:electri(?:c|cal)|plumbing|floor(?:ing|s)?|carpet|"
                                  r"contract(?:ing|ors?)|construction|builders?|renovate|"
                                  r"lighting|mechanical|roofing|estimat(?:or|es)|specialties)\b", re.I)


def _company_base(name: str) -> str:
    # A legal suffix only belongs at the end; an internal word (for example
    # "Company A Electrical") must not be removed to match another business.
    return re.sub(r"(?i)(?:\s*,?\s*\b" + _LEGAL_SUFFIX + r"\s*[.,]*)+$", "", name or "").strip(" ,.")


def _identity_form(value: str) -> str:
    return normalized(re.sub(r"\s*&\s*", " and ", value or ""))


def company_identity_supported(name: str, sources: dict[str, str]) -> bool:
    """Allow an omitted legal suffix, while retaining the actual business name."""
    base = _company_base(name)
    forms = [_identity_form(v) for v in (name, base) if _identity_form(v)]
    return any(re.search(r"(?<!\w)" + re.escape(form) + r"(?!\w)", _identity_form(text))
               for form in forms for text in sources.values())


def concise_service_phrase(value: str) -> str:
    value = value.strip().rstrip(". -–—")
    if not value or _UNSAFE.search(value):
        raise ValueError("A positive, bounded service description is required")
    value = re.sub(r"^(?:(?:dedicated|professional|experienced|premium|full(?:[ -]service)?|"
                   r"quality|reliable|expert|top[ -]notch|providing|offering|"
                   r"minority[ -]owned|locally[ -]owned|family[ -]owned)\s+)+", "", value, flags=re.I)
    value = re.split(r"\s+built\s+(?:for|to)\b", value, maxsplit=1, flags=re.I)[0].strip(" ,.")
    value = re.split(r"\s+customi[sz]ed\s+(?:for|to)\b", value, maxsplit=1, flags=re.I)[0].strip(" ,.")
    value = re.split(r"\s+to\s+(?:enhance|improve)\b", value, maxsplit=1, flags=re.I)[0].strip(" ,.")
    value = re.split(r"\s+(?:serving|that|which|so that|to ensure|to help)\b", value, maxsplit=1, flags=re.I)[0].strip(" ,.")
    value = re.split(r"\s+(?:based|located|with offices)\b", value, maxsplit=1, flags=re.I)[0].strip(" ,.")
    # Recipient geography and marketing promises are not the service itself.
    value = re.split(r"\s+(?:in|throughout)\s+|\s+(?:to|for)\s+(?:your|our|any|customers?|clients?|homeowners?)\b",
                     value, maxsplit=1, flags=re.I)[0].strip(" ,.")
    if len(value.split()) > 16:
        value = re.split(r",|\s+(?:including|throughout|for|in)\s+", value, maxsplit=1, flags=re.I)[0].strip()
    if _NON_SERVICE.search(value) or not SERVICE_WORDS.search(value) or not 1 <= len(value.split()) <= 16:
        raise ValueError("The fact does not contain a concise building-service description")
    return re.sub(r"\s+projects?$", "", value, flags=re.I).strip()


def service_context_details(text: str, quote: str, company: str, *, own_site: bool) -> tuple[str, str]:
    if not claim_supported(text, quote):
        raise ValueError("A source-backed service fact is required")
    subject = re.match(r"^([A-Z][^.!?<>\n]{2,90}?)\s+(?:also\s+)?(?:is|are|provides?|offers?|performs?)\b", quote)
    if (company and subject
            and not re.match(r"^(?:we|our|the (?:company|team|business|firm)|this (?:company|team|business|firm))\b", subject.group(1), re.I)
            and not company_identity_supported(company, {"subject": subject.group(1)})):
        raise ValueError("The source statement describes another company")
    if re.fullmatch(r"general contractors?", text.strip().rstrip("."), re.I) and normalized(text) == normalized(quote):
        raise ValueError("A standalone customer business-type label does not establish a company role")
    text = text.strip().rstrip(".")
    base = _company_base(company)
    forms = sorted({company.strip(), base}, key=len, reverse=True)
    prefix = "(?:" + "|".join(re.escape(form) for form in forms if form) + ")"
    match = re.match(prefix + r"\s+" + SERVICE_VERBS + r"\s+(.+)$", text, re.I) if any(forms) else None
    if match:
        return concise_service_phrase(match.group(1)), "service"
    role = re.match(prefix + r"\s+(?:is|are)\s+(?:a|an)\s+(.+)$", text, re.I) if any(forms) else None
    if role:
        context = concise_service_phrase(role.group(1))
        if re.search(r"\b(?:contractors?|electricians?|plumbers?|installers?|builders?)$", context, re.I):
            return context, "business"
    if not own_site:
        # A precise excerpt of this company's named predicate is attributable
        # on a directory too. It must be the exact service selected from that
        # one statement, rather than words gathered from neighbouring firms.
        named_quote = re.match(prefix + r"\s+(?:is|are|" + SERVICE_VERBS + r")\b", quote, re.I) if any(forms) else None
        excerpt = _statement_excerpt(quote, base) if named_quote else ""
        if excerpt and normalized(excerpt) == normalized(text):
            return concise_service_phrase(excerpt), "source"
        raise ValueError("A short or first-person service fact must come from this company's own site")
    if re.search(r"\binstallers?$", text, re.I) and _BUSINESS_NAME_WORDS.search(company):
        return concise_service_phrase(text), "business"
    loose = re.match(r"^(?:(?:we|our team|our company|the company)\s+)?(?:also\s+)?"
                     + SERVICE_VERBS + r"\s+(.+)$", text, re.I)
    if loose:
        return concise_service_phrase(loose.group(1)), "source"
    if re.search(r"\b(?:provides?|offers?|performs?|sells?|employs?|has|have|"
                 r"founded|awarded|completed|experience|followers?|rated|winner)\b", text, re.I):
        raise ValueError("This fact is not an attributable service heading")
    context = concise_service_phrase(text)
    if not SERVICE_START.match(context):
        raise ValueError("This fact is not a building-service heading")
    return context, "business" if re.search(r"\bcontractors?$", context, re.I) else "source"


def _excluded_element(tag) -> bool:
    for parent in [tag, *tag.parents]:
        if parent.name in {"body", "html", "[document]"}:
            break
        if parent.name in {"blockquote", "nav", "header", "footer", "aside", "form", "fieldset", "label", "select", "option", "button", "dialog"}:
            return True
        if parent.get("role") in {"navigation", "menu", "menubar", "dialog", "form"}:
            return True
        # Squarespace puts every theme's "tweak-blog-*" setting on <body>.
        # Those global styling switches do not make the service section a blog.
        identity = " ".join([str(parent.get("id", "")),
                             *(value for value in parent.get("class", []) if not value.startswith("tweak-"))])
        if _THIRD_PARTY_CONTAINER.search(identity) or re.search(
                r"(?:^|[\W_])(?:nav|navigation|menu|header|footer)(?:$|[\W_])", identity, re.I):
            return True
        if re.search(r"(?:^|[\W_])(?:modal|business[-_ ]?type|user[-_ ]?type)(?:$|[\W_])", identity, re.I):
            return True
    return False


def _statement_excerpt(statement: str, company: str = "") -> str:
    """Only a self-attributed service predicate, never a neighbour's predicate."""
    text = visible_text(statement).strip()
    if not text or len(text) > 700:
        return ""
    # Self-descriptions identify a contractor role without requiring an
    # artificial "provides" sentence. Keep only the exact positive role;
    # qualifications and marketing claims stay in the original quote.
    role = re.match(r"^(?:we(?:['’]re|\s+are)|our company\s+is|we\s+(?:serve|operate)\s+as)\s+"
                    r"(?:(?:a|an|your|the|dedicated|licensed|trusted|experienced|professional)\s+)*"
                    r"(.+?\bcontractors?)\b(?:[,.!\s].*)?$", text, re.I)
    if not role and company:
        role = re.search(re.escape(company) + r"\s*[-–—:]\s*(?:your\s+)?"
                         r"(?:(?:dedicated|licensed|trusted|experienced|professional)\s+)*"
                         r"(.+?\b(?:contractors?|installers?))\b(?:[,.!\s].*)?$", text, re.I)
    if role:
        try:
            phrase = concise_service_phrase(role.group(1))
            if normalized(phrase) in normalized(text) and claim_supported(phrase, text):
                return phrase
        except ValueError:
            return ""
    if company:
        leader = re.match(re.escape(_company_base(company)) + r"\s+(?:is|are)\s+(?:a|an)\s+"
                          r"(?:industry\s+)?leader\s+in\s+(.+)$", text, re.I)
        if leader:
            try:
                phrase = concise_service_phrase(leader.group(1))
                return phrase if normalized(phrase) in normalized(text) else ""
            except ValueError:
                return ""
    prefix = r"(?:we|our team|our company|the company)"
    if company:
        prefix += "|" + re.escape(company)
    match = re.match(r"^(?:" + prefix + r")\s+(?:also\s+|can\s+)?" + SERVICE_VERBS + r"\s+(.+)$", text, re.I)
    if not match:
        match = re.match(r"^speciali[sz]ing in\s+(.+)$", text, re.I)
    if not match and company:
        match = re.match(re.escape(company) + r"\s+(?:is|are)\s+(?:a|an|the)\s+(.+)$", text, re.I)
    if not match:
        return ""
    phrase = match.group(1).strip().rstrip(".")
    # End before an additional predicate or marketing promise, retaining the
    # exact service words rather than repeating an entire sales paragraph.
    phrase = re.split(r",\s+(?:with|which|we\b|we[’']|our\b)|\s+(?:company|firm|so that|to ensure|to help|that|"
                      r"built for|built to|with (?:precision|quality)|you (?:choose|need))\b",
                      phrase, maxsplit=1, flags=re.I)[0].strip(" ,.")
    try:
        phrase = concise_service_phrase(phrase)
    except ValueError:
        return ""
    return phrase if normalized(phrase) in normalized(text) else ""


def page_service_excerpts(html: str, *, limit: int = 8) -> list[dict[str, str]]:
    """Prioritize real service sections before a long menu or footer fills the prompt."""
    if not re.search(r"<(?:html|body|main|section|div|p|h[1-6]|li|span)\b", html or "", re.I):
        return text_service_excerpts(html, limit=limit)
    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    choices: dict[str, dict[str, str]] = {}
    names = page_company_names(html)
    for tag in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "span"]):
        if _excluded_element(tag):
            continue
        text = visible_text(tag.get_text(" ", strip=True))
        if not text:
            continue
        pairs = []
        if tag.name == "li" and (tag.find(["ul", "ol"]) or len(tag.find_all("a")) > 1):
            continue
        heading = tag.name.startswith("h") or tag.name in {"li", "span"} and len(text.split()) <= 16
        if heading:
            try:
                context, _ = service_context_details(text, text, "", own_site=True)
                # Headings ending in a complete marketing predicate are not
                # concise service labels. Plain noun lists remain acceptable.
                if not re.search(r"\b(?:is|are|we|you|your|our|best|trusted|leading|expert|"
                                 r"solutions|specialists|professionals|contractors|price|calculator|"
                                 r"pickup|catalog|substrate|barrier|every|any)\b", context, re.I):
                    pairs.append((context, text))
            except ValueError:
                pass
            # A directly named service in a longer service heading, such as
            # "WBE ... Offering Licensed Elevator Installation", remains a
            # verbatim excerpt without copying the qualification into the email.
            offering = re.search(r"\b(?:offering|offer|services include)\s+(?:licensed\s+|certified\s+)?(.+)$", text, re.I)
            if offering:
                try:
                    phrase = concise_service_phrase(offering.group(1))
                    if SERVICE_START.match(phrase):
                        pairs.append((phrase, text))
                except ValueError:
                    pass
        if tag.name in {"p", "li", "span"} or tag.name.startswith("h"):
            for statement in re.split(r"(?<=[.!?])\s+", text):
                for name in ["", *names]:
                    excerpt = _statement_excerpt(statement, name)
                    if excerpt:
                        pairs.append((excerpt, statement))
        for claim, quote in pairs:
            if claim_supported(claim, quote):
                choices.setdefault(normalized(claim), {"claim": claim, "source_quote": quote})
    # Search descriptions are published first-party page content too. Keeping
    # their exact text recovers useful facts on sites whose body requires JS.
    for tag in soup.find_all("meta"):
        if (tag.get("name", "").casefold() != "description"
                and tag.get("property", "").casefold() != "og:description"):
            continue
        for statement in re.split(r"(?<=[.!?])\s+", visible_text(tag.get("content", ""))):
            for name in ["", *names]:
                claim = _statement_excerpt(statement, name)
                if claim and claim_supported(claim, statement):
                    choices.setdefault(normalized(claim), {"claim": claim, "source_quote": statement})
    # A branded page title can state a real business activity even when the
    # body is a JavaScript shell. Use only its bounded service descriptor;
    # a blog title, product heading or company name alone is not a service.
    descriptors = [visible_text(t.get_text(" ", strip=True)) for t in soup.find_all("title")]
    for title in descriptors:
        for part in re.split(r"\s*[|—–]\s*|\s+-\s+", title):
            if any(company_identity_supported(name, {"title": part}) for name in names):
                continue
            try:
                context, _ = service_context_details(part, part, "", own_site=True)
                if not re.search(r"\b(?:blog|news|best|trusted|licensed|certified|expert|leading|"
                                 r"award|top|years|solutions|price|calculator)\b", context, re.I):
                    choices.setdefault(normalized(context), {"claim": context, "source_quote": title})
            except ValueError:
                pass
    def score(item):
        text = item["claim"]
        return (-int(bool(re.search(r"\b(?:commercial|residential|industrial|multifamily|tenant|"
                                   r"student|senior|hospitality)\b", text, re.I))),
                -min(len(text.split()), 12), text.casefold())
    return sorted(choices.values(), key=score)[:limit]


def _plain_markdown(value: str) -> str:
    value = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", value)
    value = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", value)
    return re.sub(r"^[\s#*+\-]+", "", value).strip().strip("*_ ")


def text_service_excerpts(text: str, *, limit: int = 8) -> list[dict[str, str]]:
    """A provider's extracted headings stay tied to their real page and words."""
    choices = {}
    section = ""
    blocked_level = None
    names = page_company_names(text)
    # Providers sometimes put a newline inside a Markdown link label. Strip
    # the complete link before processing lines, so its URL cannot leak into
    # either a service fact or the rendered personalization sentence.
    plain = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text or "")
    plain = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", plain)
    plain = plain.replace("**", "")
    for raw in plain.splitlines():
        line = visible_text(_plain_markdown(raw))
        line = re.sub(r"^(?:Business\s+)?Description\s*:\s*", "", line, flags=re.I)
        if not line:
            continue
        heading = re.match(r"^\s*(#{1,6})\s+", raw)
        if heading:
            level = len(heading.group(1))
            if blocked_level is not None and level <= blocked_level:
                blocked_level = None
            section = line
            if re.match(r"^(?:testimonials?|customer reviews?|careers?|our team|news|"
                        r"what(?:'s| is) your business type|(?:select|choose) (?:your|a) business type|"
                        r"who we serve|for general contractors|for subcontractors|for suppliers)\b", section, re.I):
                blocked_level = level
        if blocked_level is not None:
            continue
        pairs = []
        try:
            context, _ = service_context_details(line, line, "", own_site=True)
            if not re.search(r"\b(?:best|trusted|leading|price|calculator|catalog|"
                             r"pickup|substrate|barrier|every|any|we|our|your|you)\b", context, re.I):
                pairs.append((context, line))
        except ValueError:
            pass
        for statement in re.split(r"(?<=[.!?])\s+", line):
            for name in ["", *names]:
                claim = _statement_excerpt(statement, name)
                if claim:
                    pairs.append((claim, statement))
        for claim, quote in pairs:
            if normalized(quote) in normalized(visible_text(raw)) and claim_supported(claim, quote):
                choices.setdefault(normalized(claim), {"claim": claim, "source_quote": quote})
    return sorted(choices.values(), key=lambda v: (
        -int(bool(re.search(r"\b(?:commercial|residential|industrial|multifamily|tenant|student|senior|hospitality)\b", v["claim"], re.I))),
        -min(len(v["claim"].split()), 12), v["claim"].casefold()))[:limit]


def page_company_names(html: str) -> list[str]:
    """Conservative published brand candidates; never derive names from domains."""
    soup = BeautifulSoup(html or "", "html.parser")
    labels = [(visible_text(t.get("content", "")), "publisher") for t in soup.find_all("meta", attrs={"property": "og:site_name"})]
    labels += [(visible_text(t.get_text(" ", strip=True)), "title") for t in soup.find_all("title")]
    for tag in soup.find_all("img", alt=True):
        marker = " ".join([str(tag.get("src", "")), str(tag.get("id", "")), *tag.get("class", [])])
        label = re.sub(r"[-_\s]+logo\d*$", "", visible_text(tag["alt"]), flags=re.I).replace("-", " ")
        if re.search(r"logo|brand", marker, re.I) and (tag.find_parent(["header", "nav"])
                or _BUSINESS_NAME_WORDS.search(label)):
            if not any(_THIRD_PARTY_CONTAINER.search(" ".join([str(p.get("id", "")), *p.get("class", [])]))
                       for p in tag.parents if p.name not in {"body", "html", "[document]"}):
                labels.append((label, "logo"))
    labels += [(visible_text(t.get_text(" ", strip=True)), "primary_heading" if t.name == "h1" else "heading")
               for t in soup.find_all(["h1", "h2", "h3"]) if not _excluded_element(t)]
    if not re.search(r"<(?:html|body|main|section|div|p|h[1-6]|li|span)\b", html or "", re.I):
        labels += [(visible_text(_plain_markdown(line)), "primary_heading" if re.match(r"^\s*#\s", line) else "heading") for line in (html or "").splitlines()
                   if line.lstrip().startswith("#")]
        labels += [(re.sub(r"[-_\s]+logo\d*$", "", name, flags=re.I).replace("-", " "), "logo")
                   for name in re.findall(r"!\[([^\]]+)\]\([^)]*(?:logo|brand)[^)]*\)", html or "", flags=re.I)]
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(script.string or script.get_text())
        except (TypeError, ValueError):
            continue
        roots = data if isinstance(data, list) else [data]
        for item in roots:
            entries = [item, *item.get("@graph", [])] if isinstance(item, dict) else []
            for entry in entries:
                if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
                    continue
                types = entry.get("@type", [])
                types = [types] if isinstance(types, str) else types
                if isinstance(types, list) and set(types) & {"Organization", "LocalBusiness", "GeneralContractor",
                        "Electrician", "Plumber", "HVACBusiness", "RoofingContractor", "HomeAndConstructionBusiness"}:
                    labels.append((entry["name"], "publisher"))
    # Copyright names survive Markdown extraction and give a publisher signal
    # separate from service headings and testimonial author names.
    plain = visible_text(_plain_markdown(html or ""))
    labels += [(name, "publisher") for name in re.findall(
        r"(?:©|Copyright\s*(?:©)?)\s*\d{4}(?:[-–]\d{4})?\s+([^©\n|•]{3,100}?)(?=\.?\s+(?:All Rights|Terms\b|Privacy\b|Cookie\b|Website by\b|Sitemap\b)|\s+[•|]|$)",
        plain, flags=re.I)]
    # An explicit "At [business], we..." identifies a publisher even when a
    # provider's Markdown has lost its HTML title and logo metadata.
    labels += [(name, "self_statement") for name in re.findall(
        r"\bAt\s+([A-Z][^,\n.!?<>]{2,90})(?:,\s*" + _LEGAL_SUFFIX + r")?,\s+(?:we|our)\b", html or "")]
    statements = [t.get_text(" ", strip=True) for t in soup.find_all(["p", "h1", "h2", "h3"])]
    if not re.search(r"<\w+\b", html or ""):
        statements += [_plain_markdown(line) for line in (html or "").splitlines()]
    business_pattern = _BUSINESS_NAME_WORDS
    for statement in statements:
        protected = re.sub(r"\b(Inc|Ltd|Corp|Co)\.(?=\s+(?:has|is|was|provides|offers)\b)", r"\1", statement)
        match = re.match(r"(?:Welcome to\s+)?([A-Z][^.!?<>\n]{2,90}?)\s+(?:is|has|provides?|"
                         r"offers?|specializes?|was)\b", protected)
        welcome = re.match(r"Welcome to\s+([A-Z][^.!?<>\n]{2,90})[.!]?$", statement)
        name = match.group(1) if match else welcome.group(1) if welcome else ""
        predicate = protected[match.end():] if match else ""
        if name and (business_pattern.search(name) or business_pattern.search(predicate)):
            # "Jane Doe is the Project Manager at Acme Construction" is
            # person evidence on a team page, never a company publisher.
            from app.discovery.people_parser import PeopleParser
            if any(normalized(person) == normalized(name)
                   for person, _ in PeopleParser().named_role_people(statement)):
                continue
            labels.append((name, "self_statement"))
    names = []
    scores = {}
    for label, origin in labels:
        for name in re.split(r"\s+[|—–]\s*|\s+-\s+", label):
            name = re.sub(r"^(?:Home(?: Page)?|About(?: Us)?|Contact(?: Us)?|Welcome to)\b\s*[-:|]?\s*", "", name, flags=re.I).strip(" ,. -–—")
            if not 1 <= len(name.split()) <= 7 or len(name) > 100 or len(name) < 3:
                continue
            if re.match(r"^(?:a|an|the|when|whether|if|from|schedule|request|call|learn|read|"
                        r"quality|safety|rapid|professional|reliable|trustworthy)\b", name, re.I):
                continue
            if re.search(r"(?:['’]s\s+(?:Flooring|Plumbing|Electrical|Construction)\s+Contractor|"
                         r"\b(?:system|working|nothing|today|order|management|inspirations|"
                         r"privacy|terms|policy|rights|reserved|sitemap|cookies)\b)", name, re.I):
                continue
            if re.search(r"\b(?:your|our|best|expert|trusted|licensed|certified|minority|"
                         r"serving|throughout|installation|contact|homepage|maintenance|years|strong|"
                         r"projects?|designed|transformed|about|who|what|how|why|"
                         r"for|with|we|us|exceptional|craftsmanship|turnkey|partnerships|"
                         r"built|decades|workshop|detail|suspended|deactivated|my site|"
                         r"lead|inspire|premier|provider|satisfied|clients?|customers?|"
                         r"top rated|remodeling contractors|panel/fuse box|team members)\b", name, re.I):
                continue
            if not re.search(r"[A-Z]", name) or re.search(r"[<>?{}*\[\]]|https?://|@|\d", name):
                continue
            if re.search(r"(?:^|\s|,)\s*(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|IA|ID|IL|IN|KS|KY|LA|"
                         r"MA|MD|ME|MI|MN|MO|MS|MT|NC|ND|NE|NH|NJ|NM|NV|NY|OH|OK|OR|PA|RI|"
                         r"SC|SD|TN|TX|UT|VA|VT|WA|WI|WV|WY|ON|BC|QC|AB)\.?$", name):
                continue
            if re.match(r"^(?:Residential|Commercial|Industrial|General|Electrical|Plumbing|Roofing|"
                        r"Remodeling|Bathroom|Kitchen|HVAC)\b", name, re.I) and re.search(r"\b(?:in|contractors?|services)\b", name, re.I):
                continue
            if len(name.split()) == 1 and not re.fullmatch(r"[A-Za-z&.-]{3,30}", name):
                continue
            if origin in {"heading", "primary_heading"}:
                if SERVICE_START.match(name):
                    continue
                if not business_pattern.search(name) and not (origin == "primary_heading" and len(name.split()) == 1 and name.isupper()):
                    continue
            if origin == "self_statement" and any(word[:1].islower() and word.casefold() not in {"and", "of", "the", "de"}
                                                  for word in name.split()):
                continue
            # A trade-only heading is a service description, not a company name.
            generic = set("hvac plumbing mechanical contractor contractors electrical electric construction "
                          "services service general commercial residential industrial design remodeling "
                          "heating cooling air conditioning and the home page".split())
            if not set(normalized(_company_base(name)).split()) - generic:
                continue
            if name not in names:
                names.append(name)
            priority = {"publisher": 6, "title": 5, "logo": 6, "self_statement": 4, "primary_heading": 2, "heading": 1}[origin]
            scores.setdefault(name, {})[origin] = priority
    def brand_score(name):
        return (-max(scores[name].values()) - int(bool(business_pattern.search(name))),
                -len(scores[name]), names.index(name))
    return sorted(names, key=brand_score)[:4]


def company_brand_metadata(html: str) -> str:
    names = page_company_names(html)
    return "[COMPANY BRAND] " + json.dumps(names, ensure_ascii=False) + "\n" if names else ""


def source_company_name(content: str, sources: dict[str, str], domain: str, email: str = "") -> str:
    """An observed company-page brand can recover missing model metadata."""
    blocks = re.split(r"\[PAGE:\s*[^\n]*?\s[—–-]\s+(https?://[^\]\s]+)\]\s*\n?", content or "")
    candidates = {}
    for index in range(1, len(blocks), 2):
        url = canonical_url(blocks[index])
        host = (urlsplit(url).hostname or "").casefold().removeprefix("www.")
        for line in re.findall(r"\[COMPANY BRAND\] ([^\n]*)", blocks[index + 1]):
            try:
                names = json.loads(line)
            except (TypeError, ValueError):
                continue
            if isinstance(names, list):
                for rank, name in enumerate(names):
                    if (isinstance(name, str) and company_identity_supported(name, {url: sources.get(url, "")})
                            and (host == domain.casefold().removeprefix("www.") or host in
                                 verified_site_domains(name, {url: sources.get(url, "")}, domain, email))):
                        candidates.setdefault(name, {})[url] = max(candidates.get(name, {}).get(url, 0), 3 if rank == 0 else 1)
    # A headline on one services page must not override a consistent publisher
    # seen on the homepage, contact page and other recorded company routes.
    return max(candidates, key=lambda name: (sum(candidates[name].values()), len(candidates[name])), default="")


def excerpt_metadata(html: str) -> str:
    excerpts = page_service_excerpts(html)
    return _MARKER + " " + json.dumps(excerpts, ensure_ascii=False) + "\n" if excerpts else ""


def page_identity_text(html: str) -> str:
    """Preserve published branding even when it appears after long page prose."""
    soup = BeautifulSoup(html or "", "html.parser")
    values = []
    for tag in soup.find_all(["title", "h1", "footer"]):
        text = visible_text(tag.get_text(" ", strip=True))
        if text:
            values.append(text[-500:] if tag.name == "footer" else text[:300])
    for tag in soup.find_all("meta", attrs={"property": "og:site_name"}):
        if tag.get("content"):
            values.append(visible_text(tag["content"])[:300])
    for tag in soup.find_all("img", alt=True):
        label = " ".join([str(tag.get("src", "")), str(tag.get("id", "")), *tag.get("class", [])])
        if re.search(r"logo|brand", label, re.I):
            values.append(visible_text(tag["alt"])[:300])
    return " ".join(dict.fromkeys(values))[:1800]


def verified_site_domains(name: str, sources: dict[str, str], domain: str, email: str = "") -> list[str]:
    """An alternate official host needs matching publisher and mailbox-domain proof."""
    domain = domain.casefold().removeprefix("www.")
    result = set()
    from app.lead_research.profile_facts import public_profile_host
    for url, text in sources.items():
        host = (urlsplit(canonical_url(url)).hostname or "").casefold().removeprefix("www.")
        if not host or not company_identity_supported(name, {url: text}):
            continue
        branded = re.findall(r"\[COMPANY BRAND\] (\[[^\n|]*\])", text)
        publishers = []
        for value in branded:
            try:
                publishers.extend(v for v in json.loads(value) if isinstance(v, str))
            except (TypeError, ValueError):
                continue
        if publishers and not any(company_identity_supported(name, {url: publisher}) for publisher in publishers):
            continue
        requested_from_domain = False
        for value in re.findall(r"\[PAGE REQUEST\] (\{[^|]*?\})", text):
            try:
                request = json.loads(value)
                requested = canonical_url(request.get("url", ""))
                requested_from_domain |= bool(requested and canonical_url(request.get("final_url", "")) == canonical_url(url)
                    and (urlsplit(requested).hostname or "").casefold().removeprefix("www.") == domain)
            except (TypeError, ValueError, AttributeError):
                continue
        if host == domain or requested_from_domain and publishers:
            result.add(host)
        elif email and re.search(r"(?<![\w.+-])[\w.+-]+@" + re.escape(email.rsplit("@", 1)[-1])
                                 + r"(?![\w+-]|\.[\w-])", text, re.I) and publishers:
            # Directories/social profiles can publish other companies' inboxes.
            # The site's own publisher must match the researched business;
            # a directory merely quoting an inbox cannot become an official site.
            if not public_profile_host(url):
                result.add(host)
    return sorted(result)


def source_service_facts(content: str, sources: dict[str, str], name: str,
                         domains: list[str], *, limit: int = 3) -> list[AIEvidence]:
    """Use exact DOM excerpts even if the small model omitted a useful service."""
    candidates = []
    blocks = re.split(r"\[PAGE:\s*[^\n]*?\s[—–-]\s+(https?://[^\]\s]+)\]\s*\n?", content or "")
    for index in range(1, len(blocks), 2):
        url, text = canonical_url(blocks[index]), blocks[index + 1]
        host = (urlsplit(url).hostname or "").casefold().removeprefix("www.")
        source = sources.get(url, "")
        if host not in domains or not source or not company_identity_supported(name, {url: source}):
            continue
        excerpts = []
        for line in re.findall(re.escape(_MARKER) + r" ([^\n]*)", text):
            try:
                values = json.loads(line)
            except (ValueError, TypeError):
                continue
            if isinstance(values, list):
                excerpts.extend(v for v in values if isinstance(v, dict))
        # Older stored page blocks have no DOM metadata. Only explicit
        # first-person service statements may supply the missing candidates.
        for statement in re.split(r"(?<=[.!?])\s+", visible_text(text)):
            claim = _statement_excerpt(statement, name)
            if claim:
                excerpts.append({"claim": claim, "source_quote": statement})
        for item in excerpts:
            claim, quote = item.get("claim", ""), item.get("source_quote", "")
            if not isinstance(claim, str) or not isinstance(quote, str) or not normalized(quote) in normalized(source):
                continue
            try:
                service_context_details(claim, quote, name, own_site=True)
            except ValueError:
                continue
            from app.lead_research.provenance import page_label
            kind = "homepage" if urlsplit(url).path == "/" else page_label(url)[1] or "website_other"
            candidates.append(AIEvidence(claim, url, kind, "verified", "Exact company service excerpt", quote, "source_text"))
    unique = {normalized(f.claim): f for f in candidates}
    return sorted(unique.values(), key=lambda f: (
        -int(bool(re.search(r"\b(?:commercial|residential|industrial|multifamily|tenant|student|senior|hospitality)\b", f.claim, re.I))),
        -min(len(f.claim.split()), 12), f.source_url, f.claim.casefold()))[:limit]
