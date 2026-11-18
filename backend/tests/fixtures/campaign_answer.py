"""Source-backed campaign dossiers and realistic offline composer responses."""

import json

from app.lead_research.models import AIEvidence

PROJECT_QUOTE = "Acme Corp broke ground on the Riverside job."
NEWS_QUOTE = "Acme broke ground on the Riverside mixed-use job."
PERSON_QUOTE = "Jane spoke at the Dallas Builders Summit."
SAMPLE_OFFER = "We can prepare a sample estimate for your review."


def grounded_dossier(dossier):
    """Give the legacy shape independently authored fictional source records."""
    if dossier.company.name:
        origin = "https://" + dossier.domain
        project = f"{dossier.company.name} broke ground on the Riverside job."
        service = f"{dossier.company.name} provides commercial construction and renovation services."
        dossier.company.facts = [
            AIEvidence(claim=project.rstrip("."), source_url=origin + "/projects/riverside",
                       source_quote=project, source_type="website", confidence="verified",
                       verification_method="source_text"),
            AIEvidence(claim=service.rstrip("."), source_url=origin + "/services",
                       source_quote=service, source_type="website", confidence="verified",
                       verification_method="source_text"),
        ]
    return dossier


def composer_answer(prompt, *, subject="Project estimates for your team"):
    """Copy the selected fact and approved offer, without fabricating claims.

    The function reads the public structured composer prompt, as an offline
    model would. It does not replace or monkeypatch any QA stage.
    """
    raw = prompt.split("INPUT DATA:\n", 1)[1]
    context, _ = json.JSONDecoder().raw_decode(raw)
    fact = context["verified_fact"]
    offers = context["approved_sender_statements"]
    sender_offers = [sentence for sentence in offers if sentence.lower().startswith("we ")]
    offer = next((sentence for sentence in sender_offers if "sample" in sentence.lower()), sender_offers[0])
    sentence = fact["text"].rstrip(".!?") + "."
    if context["message_number"] > 1:
        paragraphs = [
            "Following up on our earlier note about estimating support.",
            sentence + " " + offer,
            "If an outside review fits your plans, we could discuss drawings, quantities, and the parts of a bid package you would want reviewed, including the review boundaries, before agreeing on a defined scope.",
            "Would it be useful to discuss the review boundaries for a defined bid package before choosing whether a further conversation fits your plans?",
        ]
    else:
        paragraphs = [
            sentence,
            offer + " If useful, we could discuss the package and what you would want reviewed.",
            "If an outside review fits your plans, we could talk through drawings, quantities, scope, and the parts of a bid package that you would choose to discuss in more detail.",
            "Would you be open to discussing a specific package and the review you have in mind when the timing suits your team?",
        ]
    body = "\n\n".join(paragraphs)
    assert 80 <= len(body.split()) <= 90, len(body.split())
    return json.dumps({"fact_id": fact["id"], "subject": subject, "body": body})
