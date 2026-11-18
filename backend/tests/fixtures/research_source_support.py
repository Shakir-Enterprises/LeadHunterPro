"""Fictional source documents for offline research integration tests.

The source pages are authored separately from the mocked AI response. They
contain the business identity and exact inbox association the tests rely on.
"""

from app.lead_research.models import AIEvidence
from app.person_research.models import AttributionVerdict, ResearchResult
from tests.lead_research.conftest import make_fake_fetch

ACME_BUSINESS = "Acme Construction is a General Contractor in Dallas, TX."
ACME_FOUNDED = "Acme Construction was Founded in 1990."
ACME_NEED = "Acme Construction needs estimating services."
ACME_BID = "Acme Construction has active bid activity on Highway 290."
ACME_RFP = "Acme Construction has an open RFP deadline on Dec 15 2099."
JANE = "Jane Doe is the Project Manager at Acme Construction; her email is jane@acme.com."
JANE_OWNER = "Jane Doe is the Owner at Acme Construction; her email is jane@acme.com."
JANE_VP = "Jane Doe is VP Estimating at Acme Construction; her email is jane@acme.com."
JANE_PM = "Jane Doe is the PM at Acme Construction; her email is jane@acme.com."
JANE_ESTIMATOR = "Jane Doe is an Estimator at Acme Construction; her email is jane@acme.com."
JANE_CONTACT = "Jane Doe is a Manager and contact listed on page; her email is x@acme.com."
NICK = "Nick Sarro is an Estimator at United Construction; his email is nsarro@unitedcr.com."
SOFTWARE = "Acme Software is a Software company and SaaS vendor; it sells software, not construction services."
DALLAS_SOFTWARE = "Dallas Software Group is a Software Development company; it sells estimating platforms."
TEST_BUSINESS = "Test Co is a General Contractor in TX."
BOB = "Bob is the PM at Test Co; his email is bob@acme.com."


def source_fact(quote, source_url, *, source_type="website", source_note=""):
    return {"claim": quote.rstrip("."), "source_url": source_url,
            "source_quote": quote, "source_type": source_type,
            "confidence": "verified", "source_note": source_note}


def stored_fact(quote, source_url, **kwargs):
    return AIEvidence(**source_fact(quote, source_url, **kwargs), verification_method="source_text")


def acme_pages():
    return {
        "https://acme.com": "<html><body>Acme Construction</body></html>",
        "https://acme.com/about": "<html><body>" + " ".join(
            [ACME_BUSINESS, ACME_FOUNDED, ACME_NEED, ACME_BID, ACME_RFP, JANE_OWNER]) + "</body></html>",
        "https://acme.com/team": "<html><body>" + " ".join(
            [JANE, JANE_VP, JANE_PM, JANE_ESTIMATOR]) + "</body></html>",
        "https://acme.com/contact": "<html><body>Acme Construction has Offices in Austin. " + JANE_CONTACT + "</body></html>",
        "https://acme.com/bids": "<html><body>" + ACME_BID + " " + ACME_RFP + "</body></html>",
    }


def acme_fetch():
    return make_fake_fetch(acme_pages())


def software_fetch(name="Acme Software", quote=SOFTWARE):
    return make_fake_fetch({"https://acme.com": f"<html><body>{name}</body></html>",
        "https://acme.com/about": f"<html><body>{quote}</body></html>"})


def no_person(email, domain, **kwargs):
    return ResearchResult(email=email, email_hash="offline-fixture", domain=domain,
                         verdict=AttributionVerdict.unattributed, candidates=[])
