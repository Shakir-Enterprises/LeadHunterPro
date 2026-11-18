"""Campaign composition with source validation, one retry budget and auditable QA."""

from __future__ import annotations

import copy
import hashlib
import json
import re
import time
from typing import Any, Callable
from urllib.parse import urlsplit

from app.ai.structured import JSONAsk
from app.campaigns.compose_improved import FactSelection, compose_email_improved, local_checks, select_facts, validate_sender_config
from app.campaigns.email_policy import (
    COMPOSER_VERSION, QA_MAX_SCORE, body_text, clean_company_name, has_referral_request, natural_greeting,
    render_email, split_script_signature, with_opt_out,
)
from app.campaigns.independent_qa import run_independent_qa
from app.campaigns.personalize import recipient_name
from app.campaigns.safe_template import approved_template
from app.campaigns.template_engine import (VERSION as TEMPLATE_VERSION, stable_lead_id, service_context, template_data, template_issues, repeated_phrases)
from app.company_profile import get_configured_company_name
from app.core.config import settings
from app.lead_research.grounding import canonical_url, claim_supported, ground_evidence
from app.lead_research.public_fetch import fetch_public_page


def _load_sender_config(campaign: dict, email_account: dict | None = None,
                        *, signature: str = "", require_signature: bool = True) -> dict:
    profile = str(campaign.get("sender_profile") or "").strip()
    identity: dict = {}
    if profile.startswith("{"):
        try:
            identity = json.loads(profile)
        except (ValueError, TypeError) as error:
            raise ValueError("Sender identity JSON is invalid") from error
        if not isinstance(identity, dict):
            raise ValueError("Sender identity must be an object")
    else:
        match = re.fullmatch(r"([^<>\n]+)\s*<([^<>\s]+@[^<>\s]+)>", profile)
        if match:
            identity = {"sender_name": match.group(1).strip(), "sender_email": match.group(2).strip()}
    account = email_account or {}
    email = str(account.get("email") or identity.get("sender_email") or "")
    if account.get("email") and identity.get("sender_email") and email.casefold() != str(identity["sender_email"]).casefold():
        raise ValueError("Configured sender email does not match the connected sending account")
    saved = signature.strip()
    if (require_signature and not saved) or re.search(r"\{\{|\}\}|\[[^\]]+\]", saved):
        raise ValueError("A saved signature without placeholders is required")
    signature_lines = [line.strip() for line in saved.splitlines() if line.strip()]
    name_line = next((line for line in signature_lines if not re.fullmatch(
        r"(?:best regards|kind regards|regards|sincerely|best|thanks),?", line, re.I,
    )), "")
    if not email:
        address = re.search(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", saved, re.I)
        email = address.group(0) if address else ""
    if re.search(r"@|https?://|\b(?:LLC|Inc\.?|Corp\.?|Ltd\.?|Limited)\b", name_line, re.I):
        name_line = ""
    email_name = re.sub(r"[._-]+", " ", email.split("@", 1)[0]).strip().title()
    name = str(identity.get("sender_name") or campaign.get("sender_name") or settings.EMAIL_SENDER_NAME
               or account.get("display_name") or name_line or email_name).strip()
    if not name or len(name) > 100 or re.search(r"[\r\n<>@]|\{\{|\[[^\]]+\]", name):
        raise ValueError("Real sender name is required")
    company = str(identity.get("company_legal_name") or identity.get("company_name")
                  or campaign.get("company_legal_name") or campaign.get("company_name")
                  or settings.EMAIL_SENDER_COMPANY or "").strip()
    if not company and not require_signature:
        company = get_configured_company_name()
    if not company and require_signature:
        company = next((line for line in signature_lines if re.search(
            r"\b(?:LLC|Inc\.?|Corp\.?|Ltd\.?|Limited)\b", line, re.I,
        )), "")
    return validate_sender_config({"sender_name": name, "sender_email": email, "company_name": company,
        "postal_address": str(identity.get("postal_address") or campaign.get("sender_postal_address") or settings.EMAIL_SENDER_POSTAL_ADDRESS)})


def _template_signature(signature: str, sender: dict) -> str:
    """Keep saved signature details while matching the selected sending identity."""
    if not signature.strip():
        return "Best regards,\n{sender_name}\n{company_name}\n{sender_email}".format(**sender)
    lines = signature.strip().splitlines()
    signoff = re.compile(r"(?:best regards|kind regards|regards|sincerely|best|thanks),?", re.I)
    company_pattern = re.compile(r"\b(?:LLC|Inc\.?|Corp\.?|Ltd\.?|Limited)\b", re.I)
    address_pattern = re.compile(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", re.I)
    name_index = next((i for i, line in enumerate(lines) if line.strip() and
                      not signoff.fullmatch(line.strip())), None)
    if name_index is not None and not (company_pattern.search(lines[name_index]) or address_pattern.search(lines[name_index])):
        lines[name_index] = sender["sender_name"]
    else:
        lines.insert(1 if lines and signoff.fullmatch(lines[0].strip()) else 0, sender["sender_name"])
    company_index = next((i for i, line in enumerate(lines) if company_pattern.search(line) and not address_pattern.search(line)), None)
    if company_index is not None:
        lines[company_index] = sender["company_name"]
    elif sender["company_name"] not in lines:
        lines.append(sender["company_name"])
    address_index = next((i for i, line in enumerate(lines) if address_pattern.search(line)), None)
    if address_index is not None:
        lines[address_index] = address_pattern.sub(lambda match: sender["sender_email"], lines[address_index])
    else:
        lines.append(sender["sender_email"])
    if not lines or not signoff.fullmatch(lines[0].strip()):
        lines.insert(0, "Best regards,")
    return "\n".join(lines)


def _template_company_key(dossier: Any) -> str:
    return str(dossier.refined_domain or dossier.domain or dossier.email.rsplit("@", 1)[-1]).strip().casefold().removeprefix("www.")


def _template_source_domain(dossier: Any, fact: Any = None) -> str:
    """A source-verified alternate site does not change campaign company caps."""
    host = (urlsplit(canonical_url(fact.source_url)).hostname or "").casefold().removeprefix("www.") if fact else ""
    known = getattr(dossier.company, "verified_site_domains", [])
    return host if host and host in known else _template_company_key(dossier)


def _source_excludes_supplier_only_fallback(dossier: Any) -> bool:
    """Do not rescue an own-site seller that explicitly rules out installation."""
    company_forms = sorted({dossier.company.name.strip(), clean_company_name(dossier.company.name)},
                           key=len, reverse=True)
    for fact in dossier.company.facts:
        host = (urlsplit(canonical_url(fact.source_url)).hostname or "").casefold().removeprefix("www.")
        if (fact.confidence != "verified" or fact.verification_method != "source_text"
                or host != _template_source_domain(dossier, fact) or not claim_supported(fact.claim, fact.source_quote)):
            continue
        text = fact.claim.strip()
        for name in company_forms:
            if name and re.match(re.escape(name) + r"\s+", text, re.I):
                text = text[len(name):].lstrip()
                break
        seller = re.match(r"^(?:(?:we|our company|our business|the company)\s+)?"
                          r"(?:sells?|suppl(?:y|ies)|distribut(?:e|es))\b", text, re.I)
        goods = re.search(r"\b(?:materials?|products?|equipment|shingles?|supplies)\b", text, re.I)
        no_installation = re.search(r"\b(?:do(?:es)? not|don't|doesn't|never)\s+"
                                   r"(?:provide|offer|perform)\s+(?:any\s+)?"
                                   r"(?:installation|construction|contracting)\b", text, re.I)
        if seller and goods and no_installation:
            return True
    return False


def _template_fact_selection(dossier: Any) -> tuple[list, Any, str]:
    if str(dossier.company.is_our_client).casefold() == "no":
        raise ValueError("The researched company is an excluded business")
    try:
        facts = select_facts(dossier).all_facts
    except ValueError:
        facts = []
    candidates = []
    for fact in facts:
        if fact.text not in {item.claim.strip() for item in dossier.company.facts}:
            continue
        try:
            context = service_context(fact, dossier.company.name, _template_source_domain(dossier, fact))
            candidates.append((fact, context))
        except ValueError:
            continue
    if candidates:
        def usefulness(value):
            fact, context = value
            scopes = len(re.findall(r"\b(?:commercial|residential|industrial|multifamily|"
                                    r"tenant|student|senior|hospitality)\b", context, re.I))
            activities = len(re.findall(r"\b(?:installation|repair|maintenance|renovation|"
                                        r"remodeling|wiring|grading|landscaping|design.build)\b", context, re.I))
            details = len(re.findall(r"\b(?:vehicle charger|panel upgrades?|water heater|backflow|"
                                     r"control house|hardwood|wood stair|refinishing|home modification|"
                                     r"generator|elevator|thermal scanning|sewer|brush clearing)\b", context, re.I))
            return scopes, details, activities, min(len(context.split()), 12), fact.relevance_score
        active, _ = max(candidates, key=usefulness)
        return facts, active, "verified_service_context"
    if _source_excludes_supplier_only_fallback(dossier):
        raise ValueError("The sourced business is an excluded supplier without installation services")
    reason = "no_usable_service_fact" if facts else "no_eligible_source_fact"
    if not settings.EMAIL_GENERAL_TEMPLATE_ENABLED:
        raise ValueError("No verified service context for this recipient" if facts else
                         "No eligible source-backed facts; research must be completed first")
    return facts, None, reason


def _groups(dossier: Any) -> list[list]:
    return [dossier.company.facts, dossier.person.evidence, dossier.intent.evidence, dossier.timing.events]


def prepare_evidence(dossier: Any, *, source_fetcher: Callable | None = None,
                     deadline: float | None = None) -> Any:
    """Re-read a bounded set of legacy citations; never approve an AI quote alone."""
    checked = copy.deepcopy(dossier)
    if not checked.person.bound:
        checked.person.name = ""
    legacy_urls = []
    for group in _groups(checked):
        for fact in group:
            if fact.confidence != "verified":
                continue
            current = fact.verification_method == "source_text" and canonical_url(fact.source_url) and claim_supported(fact.claim, fact.source_quote)
            if not current and canonical_url(fact.source_url) and fact.source_url not in legacy_urls:
                legacy_urls.append(fact.source_url)
    fetch = source_fetcher or fetch_public_page
    sources: dict[str, str] = {}
    fetch_deadline = min(deadline or float("inf"), time.monotonic() + 30)
    for url in legacy_urls[:3]:
        remaining = fetch_deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            if source_fetcher is None:
                page = fetch(url, timeout=min(10, remaining))
            else:
                page = fetch(url)
            text = page if isinstance(page, str) else getattr(page, "html", "") if getattr(page, "ok", False) else ""
            if text:
                sources[url] = text
        except Exception:
            continue
    for group in _groups(checked):
        for index, fact in enumerate(group):
            if fact.confidence != "verified":
                continue
            if fact.verification_method == "source_text" and canonical_url(fact.source_url) and claim_supported(fact.claim, fact.source_quote):
                continue
            # Verification method is only set by the source-reading pipeline.
            group[index] = ground_evidence([fact], sources)[0]
    return checked


def composition_fingerprint(dossier: Any, *, campaign_name: str, angle: str, brief: str,
                            signature: str, sender_profile: str = "", step: int = 0,
                            previous_email: str = "", email_account: dict | None = None,
                            model: str = "", campaign: dict | None = None,
                            lead_id: Any = None, initial_email: str = "") -> str:
    account = email_account or {}
    if settings.EMAIL_TEMPLATE_ONLY:
        model = "template-rules"
    payload = {
        "version": COMPOSER_VERSION, "dossier": dossier.to_dict(),
        "campaign_name": campaign_name, "angle": angle, "brief": brief, "signature": signature,
        "sender_profile": sender_profile, "step": step, "previous_email": previous_email,
        "sender": {key: account.get(key, "") for key in ["email", "display_name"]},
        "model": model or settings.AI_MODEL_EMAIL or settings.AI_MODEL,
        "sender_company": (campaign or {}).get("company_name", ""),
        "safe_template_fallback": settings.EMAIL_SAFE_TEMPLATE_FALLBACK,
        "template_only": settings.EMAIL_TEMPLATE_ONLY,
        "general_template_enabled": settings.EMAIL_GENERAL_TEMPLATE_ENABLED,
        "template_version": TEMPLATE_VERSION if settings.EMAIL_TEMPLATE_ONLY else "",
        "template_lead_id": stable_lead_id(dossier, lead_id) if settings.EMAIL_TEMPLATE_ONLY else "",
        "initial_email": initial_email,
        "sample_takeoff_enabled": settings.EMAIL_SAMPLE_TAKEOFF_ENABLED,
        "checklist_offer_enabled": settings.EMAIL_CHECKLIST_OFFER_ENABLED,
        "subject_pattern_cap": settings.EMAIL_SUBJECT_PATTERN_CAP,
        "sender_postal_address": settings.EMAIL_SENDER_POSTAL_ADDRESS,
        "campaign_postal_address": (campaign or {}).get("sender_postal_address", ""),
        "configured_sender_company": settings.EMAIL_SENDER_COMPANY,
        "configured_sender_name": settings.EMAIL_SENDER_NAME,
        "profile_sender_company": get_configured_company_name() if settings.EMAIL_TEMPLATE_ONLY else "",
        "campaign_sender_name": (campaign or {}).get("sender_name", ""),
        "campaign_company_legal_name": (campaign or {}).get("company_legal_name", ""),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def draft_digest(subject: str, body: str) -> str:
    return hashlib.sha256((subject + "\0" + body).encode()).hexdigest()


def cached_draft_valid(draft: dict, dossier: Any, *, fingerprint: str, signature: str,
                       sender_details: str = "", previous_email: str = "",
                       campaign: dict | None = None, email_account: dict | None = None,
                       lead_id: Any = None, initial_email: str = "") -> bool:
    metadata = draft.get("metadata") or {}
    if metadata.get("composer_version") != COMPOSER_VERSION or metadata.get("input_fingerprint") != fingerprint:
        return False
    method = metadata.get("generation_method")
    if method not in {"ai", "approved_template"} or method == "approved_template" and not settings.EMAIL_SAFE_TEMPLATE_FALLBACK and not settings.EMAIL_TEMPLATE_ONLY:
        return False
    if metadata.get("content_digest") != draft_digest(draft.get("subject", ""), draft.get("body", "")):
        return False
    try:
        created_at = float(metadata.get("created_at", 0))
    except (TypeError, ValueError):
        return False
    if not metadata.get("qa_passed") or not 0 <= time.time() - created_at <= settings.EMAIL_DRAFT_CACHE_MAX_AGE_S:
        return False
    checked = prepare_evidence(dossier, source_fetcher=lambda url: "")
    if settings.EMAIL_TEMPLATE_ONLY:
        if not metadata.get("template_only"):
            return False
        try:
            _, active, reason = _template_fact_selection(checked)
            if metadata.get("fact_id") != (active.id if active else ""):
                return False
            if metadata.get("personalization_mode") != ("verified_service" if active else "general"):
                return False
            if metadata.get("personalization_reason") != reason:
                return False
            sender = _load_sender_config(campaign or {}, email_account, signature=signature, require_signature=False)
            rendered_signature = _template_signature(signature, sender)
            main = body_text(draft["body"], signature=rendered_signature)
            if render_email(main, greeting=natural_greeting(recipient_name(checked), checked.company.name if active else "", checked.email), signature=rendered_signature, postal_address=sender["postal_address"]) != draft["body"]:
                return False
            options = dict(sender=sender, company_name=checked.company.name, lead_id=stable_lead_id(dossier, lead_id), brief=sender_details,
                step=int(metadata.get("step", 0)), previous_email=previous_email, initial_email=initial_email,
                sample_enabled=settings.EMAIL_SAMPLE_TAKEOFF_ENABLED, checklist_enabled=settings.EMAIL_CHECKLIST_OFFER_ENABLED,
                company_domain=_template_source_domain(checked, active), allow_general=settings.EMAIL_GENERAL_TEMPLATE_ENABLED)
            data = {"body": main, "subject": draft["subject"], "fact_id": active.id if active else "",
                    "template_variant_id": metadata.get("template_variant_id"), "subject_pattern_id": metadata.get("subject_pattern_id"),
                    "subject_choices": metadata.get("subject_choices"),
                    "personalization_mode": metadata.get("personalization_mode"),
                    "context_kind": metadata.get("context_kind")}
            sample_in_render = re.search(r"\bsample\s+takeoff\b", draft["body"], re.I)
            checklist_in_render = re.search(r"\bchecklists?\b", draft["body"], re.I)
            return (not template_issues(data, active, **options)
                    and not repeated_phrases(draft["body"] + "\n" + draft["subject"])
                    and metadata.get("company_key") == _template_company_key(checked)
                    and not (sample_in_render and (not settings.EMAIL_SAMPLE_TAKEOFF_ENABLED or options["step"]))
                    and not (checklist_in_render and not settings.EMAIL_CHECKLIST_OFFER_ENABLED))
        except (ValueError, TypeError, KeyError):
            return False
    try:
        selection = select_facts(checked)
    except ValueError:
        return False
    active = next((fact for fact in selection.all_facts if fact.id == metadata.get("fact_id")), None)
    if active is None:
        return False
    main = body_text(draft.get("body", ""), signature=signature)
    if render_email(main, greeting=natural_greeting(recipient_name(checked), checked.company.name, checked.email), signature=signature) != draft.get("body"):
        return False
    qa = run_independent_qa(main, draft.get("subject", ""), [fact.text for fact in selection.all_facts],
                            company_name=checked.company.name, selected_fact=active.text,
                            sender_details=sender_details, previous_email=previous_email)
    return qa.passed and not has_referral_request(main)


def _accept_result(result: dict, active: Any, *, fingerprint: str, model: str, attempts: int,
                   qa: Any, generation_method: str, model_failure_reason: str = "") -> dict:
    metadata = {
        "composer_version": COMPOSER_VERSION, "input_fingerprint": fingerprint,
        "content_digest": draft_digest(result["subject"], result["body"]),
        "created_at": time.time(), "model": model, "attempts": attempts,
        "generation_method": generation_method,
        "fact_id": active.id if active else "", "fact_used": active.text if active else "",
        "source_url": active.source_url if active else "", "source_quote": active.source_quote if active else "", "qa_passed": True,
        "qa_score": qa.overall_score, "qa_max_score": QA_MAX_SCORE,
        "qa_dimensions": qa.dimension_scores, "qa_hard_failures": qa.hard_failures,
        "template_variant_id": result.get("template_variant_id", ""),
        "lead_id": result.get("lead_id", ""), "step": result.get("step", 0),
        "template_only": bool(result.get("template_only")),
        "subject_pattern_id": result.get("subject_pattern_id", ""),
        "subject_choices": result.get("subject_choices", []),
        "company_key": result.get("company_key", ""),
        "checklist_enabled": bool(result.get("checklist_enabled")),
    }
    if result.get("template_only"):
        metadata.update(personalization_mode=result.get("personalization_mode"),
                        personalization_reason=result.get("personalization_reason"),
                        context_kind=result.get("context_kind"),
                        eligible_fact_count=result.get("eligible_fact_count", 0))
    if model_failure_reason:
        metadata["model_failure_reason"] = model_failure_reason
    return {**result, "status": "composed", "attempts": attempts, "metadata": metadata,
            "generation_method": generation_method, "_qa_score": qa.overall_score, "_qa_passed": True,
            "_qa_hard_failures": [], "_qa_dimensions": qa.dimension_scores,
            "_fact_used": active.text if active else "", "_fact_id": active.id if active else "",
            "_fact_relevance": active.relevance_score if active else 0.0}


def compose_email(ask: Any, dossier: Any, *, campaign_name: str, angle: str, brief: str,
                  signature: str, sender_profile: str = "", step: int = 0,
                  previous_email: str = "", evaluation: Any = None,
                  campaign: dict | None = None, email_account: dict | None = None,
                  source_fetcher: Callable | None = None, max_attempts: int | None = None,
                  lead_id: Any = None, initial_email: str = "") -> dict:
    if settings.EMAIL_TEMPLATE_ONLY:
        return _compose_template(dossier, campaign_name=campaign_name, angle=angle, brief=brief,
            signature=signature, sender_profile=sender_profile, step=step, previous_email=previous_email,
            campaign=campaign, email_account=email_account, source_fetcher=source_fetcher,
            lead_id=lead_id, initial_email=initial_email)
    deadline = time.monotonic() + settings.EMAIL_AI_BUDGET_S
    attempts, failures, last_qa, rejected_draft = 0, [], None, None
    transport = ask if ask is not None else JSONAsk(lane="email")
    model = str(getattr(transport, "model_override", None) or getattr(transport, "model", "") or settings.AI_MODEL_EMAIL or settings.AI_MODEL)
    fingerprint = composition_fingerprint(dossier, campaign_name=campaign_name, angle=angle, brief=brief,
        signature=signature, sender_profile=sender_profile, step=step, previous_email=previous_email,
        email_account=email_account, model=model, campaign=campaign)
    try:
        config = dict(campaign or {})
        config["sender_profile"] = sender_profile or config.get("sender_profile", "")
        sender = _load_sender_config(config, email_account, signature=signature)
        checked = prepare_evidence(dossier, source_fetcher=source_fetcher, deadline=deadline)
        selection = select_facts(checked)
        candidates = [selection.primary_fact] + selection.fallback_facts
        failures_by_fact = {fact.id: 0 for fact in candidates}
        candidate_index = 0
        limit = max_attempts if max_attempts is not None else settings.EMAIL_MAX_ATTEMPTS
        if not 1 <= limit <= 5:
            raise ValueError("Email attempts must be between 1 and 5")
        for _ in range(limit):
            if time.monotonic() >= deadline:
                failures = ["overall_deadline_exhausted"]
                break
            active = candidates[candidate_index]
            result = compose_email_improved(checked, campaign_name=campaign_name, sender_config=sender,
                step=step, max_attempts=1, feedback_issues=failures, rejected_draft=rejected_draft, current_fact=active,
                ask=transport, angle=angle, brief=brief, sender_profile=sender_profile, signature=signature,
                previous_email=previous_email, evaluation=evaluation, deadline=deadline)
            attempts += result.get("attempts", 0)
            if result.get("_compose_failed"):
                failures = [result.get("_failure_reason", "Composition failed")]
                rejected_draft = result.get("_rejected_draft")
            else:
                last_qa = run_independent_qa(result["body_text"], result["subject"],
                    [fact.text for fact in selection.all_facts], recipient_email=checked.email,
                    company_name=checked.company.name, selected_fact=active.text,
                    sender_details=brief + "\n" + sender_profile, previous_email=previous_email if step else "")
                rejected_draft = {"fact_id": active.id, "subject": result["subject"], "body": result["body_text"]}
                failures = last_qa.hard_failures + [finding["message"] for finding in last_qa.findings]
                if last_qa.passed:
                    if time.monotonic() >= deadline:
                        failures = ["overall_deadline_exhausted"]
                        break
                    return _accept_result(result, active, fingerprint=fingerprint, model=model,
                                          attempts=attempts, qa=last_qa, generation_method="ai")
            failures_by_fact[active.id] += 1
            if failures_by_fact[active.id] >= 2 and candidate_index + 1 < len(candidates):
                candidate_index += 1
        if settings.EMAIL_SAFE_TEMPLATE_FALLBACK:
            if time.monotonic() >= deadline:
                failures = ["overall_deadline_exhausted"]
            else:
                model_failure_reason = "; ".join(failures) or "Independent QA did not pass"
                active = selection.primary_fact
                data = approved_template(active, brief=brief, sender_profile=sender_profile,
                    company_name=checked.company.name, step=step, previous_email=previous_email)
                if time.monotonic() >= deadline:
                    failures = ["overall_deadline_exhausted"]
                elif data is None:
                    failures = [model_failure_reason, "approved_template_unavailable"]
                else:
                    selected = FactSelection(active, [], selection.reasoning, selection.all_facts)
                    issues = local_checks(data, selected, checked, sender,
                        sender_details=brief + "\n" + sender_profile,
                        previous_email=previous_email if step else "")
                    if issues:
                        failures = ["approved_template_rejected"] + issues
                    else:
                        main = body_text(data["body"])
                        last_qa = run_independent_qa(main, data["subject"],
                            [fact.text for fact in selection.all_facts], recipient_email=checked.email,
                            company_name=checked.company.name, selected_fact=active.text,
                            sender_details=brief + "\n" + sender_profile,
                            previous_email=previous_email if step else "")
                        if time.monotonic() >= deadline:
                            failures = ["overall_deadline_exhausted"]
                        elif not last_qa.passed:
                            failures = last_qa.hard_failures + [finding["message"] for finding in last_qa.findings]
                        else:
                            result = {"subject": data["subject"].strip(),
                                "body": render_email(main, greeting=natural_greeting(
                                    recipient_name(checked), checked.company.name, checked.email), signature=signature),
                                "body_text": main, "fact_id": active.id, "fact_used": active.text,
                                "fact_source_url": active.source_url, "fact_source_quote": active.source_quote,
                                "fact_relevance_score": active.relevance_score}
                            return _accept_result(result, active, fingerprint=fingerprint, model=model,
                                attempts=attempts, qa=last_qa, generation_method="approved_template",
                                model_failure_reason=model_failure_reason)
    except Exception as error:
        failures = [type(error).__name__ + ": " + str(error)]
    return {"status": "compose_failed", "_compose_failed": True,
        "_failure_reason": "; ".join(failures) or "Independent QA did not pass",
        "attempts": attempts, "subject": "", "body": "", "_qa_passed": False,
        "_qa_score": last_qa.overall_score if last_qa else 0,
        "_qa_hard_failures": last_qa.hard_failures if last_qa else failures,
        "_qa_dimensions": last_qa.dimension_scores if last_qa else {}}


def _compose_template(dossier: Any, *, campaign_name: str, angle: str, brief: str,
                      signature: str, sender_profile: str, step: int, previous_email: str,
                      campaign: dict | None, email_account: dict | None, source_fetcher: Callable | None,
                      lead_id: Any, initial_email: str) -> dict:
    """No transport is built or called in this composition mode."""
    try:
        config = dict(campaign or {})
        config["sender_profile"] = sender_profile or config.get("sender_profile", "")
        sender = _load_sender_config(config, email_account, signature=signature, require_signature=False)
        if any(re.search(r"[\r\n<>]|\{\{|\}\}", sender[key]) for key in ["sender_name", "company_name"]):
            raise ValueError("Invalid configured sender identity")
        checked = prepare_evidence(dossier, source_fetcher=source_fetcher)
        facts, active, reason = _template_fact_selection(checked)
        key = stable_lead_id(checked, lead_id)
        options = dict(sender=sender, company_name=checked.company.name, lead_id=key,
            brief=brief, sender_profile=sender_profile, step=step, previous_email=previous_email,
            initial_email=initial_email, sample_enabled=settings.EMAIL_SAMPLE_TAKEOFF_ENABLED,
            checklist_enabled=settings.EMAIL_CHECKLIST_OFFER_ENABLED,
            company_domain=_template_source_domain(checked, active), allow_general=settings.EMAIL_GENERAL_TEMPLATE_ENABLED)
        data = template_data(active, **options)
        issues = template_issues(data, active, **options)
        if issues:
            raise ValueError("; ".join(issues))
        qa = run_independent_qa(data["body"], data["subject"], [fact.text for fact in facts],
            template_context={"data": data, "fact": active, "options": options})
        if not qa.passed:
            raise ValueError("; ".join(qa.hard_failures))
        rendered_signature = _template_signature(signature, sender)
        rendered = render_email(data["body"], greeting=natural_greeting(recipient_name(checked), checked.company.name if active else "", checked.email),
            signature=rendered_signature, postal_address=sender["postal_address"])
        if repeated_phrases(rendered + "\n" + data["subject"]):
            raise ValueError("; ".join(repeated_phrases(rendered + "\n" + data["subject"])))
        if (not settings.EMAIL_SAMPLE_TAKEOFF_ENABLED or step) and re.search(r"\bsample\s+takeoff\b", rendered, re.I):
            raise ValueError("sample_offer_disabled")
        if not settings.EMAIL_CHECKLIST_OFFER_ENABLED and re.search(r"\bchecklists?\b", rendered, re.I):
            raise ValueError("checklist_offer_disabled")
        fingerprint = composition_fingerprint(dossier, campaign_name=campaign_name, angle=angle, brief=brief,
            signature=signature, sender_profile=sender_profile, step=step, previous_email=previous_email,
            email_account=email_account, model="template-rules", campaign=campaign,
            lead_id=key, initial_email=initial_email)
        company_key = _template_company_key(checked)
        result = {**data, "body": rendered, "body_text": data["body"], "template_only": True, "company_key": company_key,
            "fact_used": active.text if active else "", "fact_source_url": active.source_url if active else "",
            "fact_source_quote": active.source_quote if active else "", "fact_relevance_score": active.relevance_score if active else 0.0,
            "personalization_reason": reason, "eligible_fact_count": len(facts)}
        return _accept_result(result, active, fingerprint=fingerprint, model="template-rules", attempts=0,
            qa=qa, generation_method="approved_template")
    except (ValueError, TypeError, KeyError) as error:
        return {"status": "compose_failed", "_compose_failed": True, "_failure_reason": str(error),
            "subject": "", "body": "", "attempts": 0, "_qa_passed": False}


__all__ = ["compose_email", "has_referral_request", "split_script_signature", "with_opt_out"]
