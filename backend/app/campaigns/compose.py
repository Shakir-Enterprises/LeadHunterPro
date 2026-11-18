"""Compatibility entry point for the validated campaign email composer."""

from __future__ import annotations

from typing import Any

from app.campaigns.email_policy import (
    clean_company_name, has_referral_request, natural_greeting, sanitize_ai_body,
    sanitize_sender_input, split_script_signature, with_opt_out,
)


def compose_email(ask: Any, dossier: Any, **kwargs: Any) -> dict:
    from app.campaigns.compose_adapter import compose_email as validated_compose
    return validated_compose(ask, dossier, **kwargs)


def strip_recipient_footer(body: str, *, person: str, company: str) -> str:
    lines = body.rstrip().splitlines()
    identities = {value.casefold().rstrip(".,") for value in (person, company) if value}
    while lines and (not lines[-1].strip() or lines[-1].strip().casefold().rstrip(".,") in identities):
        lines.pop()
    return "\n".join(lines).strip()


__all__ = [
    "compose_email", "clean_company_name", "natural_greeting", "has_referral_request",
    "sanitize_ai_body", "sanitize_sender_input", "split_script_signature", "with_opt_out",
]
