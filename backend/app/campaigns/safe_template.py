"""Build an optional source-controlled draft when model generation fails."""
from __future__ import annotations

import re
from typing import Any

from app.campaigns.email_policy import approved_sender_statements, claim_issues, followup_issues
from app.lead_research.grounding import visible_text


def approved_template(fact: Any, *, brief: str, sender_profile: str = "", company_name: str = "",
                      step: int = 0, previous_email: str = "") -> dict | None:
    if step and not previous_email.strip():
        return None
    details = brief + "\n" + sender_profile
    statements = [visible_text(value) for value in approved_sender_statements(details)
                  if not re.search(r"\b(?:no|not|never|without)\b", value, re.I)]
    offers = [value for value in statements if re.search(r"\b(?:takeoffs?|estimat(?:es?|ing|ion))\b", value, re.I)
              and not re.search(r"\bsample\b", value, re.I)
              and re.match(r"^(?:we\b|our\b|offer\b)", value, re.I)]
    offers = [re.sub(r"^Offer\s+", "We offer ", value, flags=re.I) for value in offers[:3]]
    if not offers:
        return None
    samples = [value for value in statements if re.search(r"\bsample\s+takeoffs?\b", value, re.I)
               and re.match(r"^(?:we\b|our\b|(?:a\s+)?sample\b)", value, re.I)
               and re.search(r"\b(?:available|share|offer|provide)\b", value, re.I)][:2]
    openings = [""] if not step else [
        "Following up on our earlier note about estimating support.",
        "Returning to our earlier note about estimating support.",
        "I wanted to check back about the estimating support in our earlier note.",
    ]
    conditional = [
        "If estimating support is relevant to work you are considering, we can discuss the scope and what you would like reviewed before deciding on a next step.",
        "If estimating support is relevant to work you are considering, we can discuss the scope and what you would like reviewed.",
        "If estimating support is relevant, we can discuss the scope before any next step.",
        "",
    ]
    sample_questions = [
        "Would you be open to reviewing a sample takeoff to decide whether this estimating support would fit future work?",
        "Would a sample takeoff be helpful for deciding whether you want to discuss estimating support for a future bid?",
        "Would you like to review a sample takeoff before deciding whether estimating support is relevant to work you are considering?",
    ]
    other_questions = [
        "Would you be open to a brief discussion about the estimating support described here and whether it would be relevant to future work?",
        "Would a brief discussion about the work described here be useful if estimating support becomes relevant to plans you are considering?",
    ]
    candidates = []
    for offer in offers:
        for sample in samples + [""]:
            for opening in openings:
                for invitation in conditional:
                    for question in sample_questions if sample else other_questions:
                        first = opening or visible_text(fact.text)
                        second = " ".join([visible_text(fact.text), offer]) if opening else offer
                        third = " ".join(part for part in [sample, invitation] if part)
                        body = "\n\n".join(part for part in [first, second, third, question] if part)
                        count = len(body.split())
                        if not 70 <= count <= 100 or followup_issues(body, previous_email if step else ""):
                            continue
                        subject = "Quantity takeoff and estimating support" if not step else "Following up on estimating support"
                        if claim_issues(body, subject, [fact.text], company_name=company_name, sender_details=details):
                            continue
                        candidates.append((not bool(sample), abs(count - 85), body, subject))
    if not candidates:
        return None
    _, _, body, subject = min(candidates, key=lambda item: (item[0], item[1]))
    return {"fact_id": fact.id, "subject": subject, "body": body}
