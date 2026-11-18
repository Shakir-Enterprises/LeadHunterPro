"""Explicit fictional source evidence for pipeline coverage fixtures."""
from app.lead_research.models import AIEvidence, CompanyProfile

def sourced_company(*, name='Acme', industry='general contractor', location='Texas', **kwargs):
    quote=f'{name} provides {industry} services. Headquarters address: {location}.'
    return CompanyProfile(name=name,industry=industry,location=location,
        facts=[AIEvidence(claim='Company services and headquarters location',source_url='https://fixture.example.test/about',
            source_quote=quote,confidence='verified',verification_method='source_text')],**kwargs)
