"""Request coverage from cited company facts; canonical dossiers stay untouched.

Coverage counts eligible company domains, not people or legally distinct firms.
No network, AI, database write, or search-query-as-evidence is used here.
"""
from __future__ import annotations

import re
import threading
from typing import Any
from urllib.parse import urlparse

from app.discovery.tradefold import matching_trades
from app.engines.verification.location_verifier import LocationVerifier, _parse_target

COVERAGE_VERSION = 1
_GENERAL = frozenset(('info', 'admin', 'contact', 'sales', 'office', 'mail',
                     'webmaster', 'postmaster', 'hello', 'support', 'enquiries', 'inquiries'))
_RELEVANT = frozenset(('estimating', 'estimates', 'estimate', 'estimator', 'bids',
                      'bid', 'bidding', 'procurement', 'purchasing', 'projects', 'commercial'))
_IRRELEVANT = frozenset(('hr', 'hiring', 'careers', 'career', 'jobs', 'recruiting',
                       'recruitment', 'pr', 'press', 'media', 'news', 'marketing',
                       'schedule', 'scheduling', 'appointments', 'webmaster', 'postmaster'))
_IRRELEVANT_ROLE = re.compile(r'\b(?:human resources|recruit(?:er|ing|ment)|hiring|'
                              r'public relations|press|scheduling|appointment)\b', re.IGNORECASE)
_LOCATION_CLAIM = re.compile(r'\b(?:address|headquarters?|headquartered|located|location|'
                             r'based|offices?|city|state)\b', re.IGNORECASE)
_PUBLIC_MAIL = frozenset(('gmail.com', 'googlemail.com', 'yahoo.com', 'outlook.com',
                         'hotmail.com', 'live.com', 'aol.com', 'icloud.com', 'msn.com',
                         'proton.me', 'protonmail.com', 'mail.com'))
_SHARED_HOSTS = ('github.io', 'wordpress.com', 'wixsite.com', 'blogspot.com', 'weebly.com')
_COMPOUND_SUFFIXES = frozenset(('co.uk', 'org.uk', 'com.au', 'net.au', 'co.nz',
                               'co.za', 'com.br', 'com.mx', 'co.in', 'com.pk'))
_EMAIL = re.compile(r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,}$", re.IGNORECASE)


def mailbox_kind(email: str) -> str:
    address = (email or '').strip().lower()
    if not _EMAIL.fullmatch(address) or '..' in address:
        return 'invalid'
    local = address.split('@', 1)[0].split('+', 1)[0]
    prefix = re.split(r'[._-]', local, maxsplit=1)[0]
    if local in _IRRELEVANT or prefix in _IRRELEVANT:
        return 'irrelevant_department'
    if local in _RELEVANT or prefix in _RELEVANT:
        return 'relevant_department'
    if local in _GENERAL:
        return 'general_contact'
    # A mailbox spelling is never evidence of a person's name or authority.
    return 'unclassified_contact'


def mailbox_priority(email: str) -> int:
    return {'relevant_department': 0, 'unclassified_contact': 1,
            'general_contact': 2, 'irrelevant_department': 3, 'invalid': 4}[mailbox_kind(email)]


def company_domain_key(raw: str) -> str:
    """A conservative company-domain grouping, not a universal public suffix list.

    Common business suffixes collapse subdomains. Unknown/private shared suffixes
    remain conservative; public mailbox/hosting domains cannot prove a company.
    """
    value = (raw or '').strip().lower()
    try:
        host = (urlparse(value if '://' in value else 'https://' + value).hostname or '').rstrip('.')
    except ValueError:
        return ''
    if host in _PUBLIC_MAIL or any(host == s or host.endswith('.' + s) for s in _SHARED_HOSTS):
        return ''
    labels = host.split('.')
    if len(labels) < 2 or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]*[a-z0-9])?', s) for s in labels):
        return ''
    tail = '.'.join(labels[-2:])
    if tail in _COMPOUND_SUFFIXES:
        return '.'.join(labels[-3:]) if len(labels) >= 3 else ''
    if labels[-1] in ('com', 'net', 'org', 'biz', 'info', 'us', 'ca', 'de', 'fr', 'io', 'online', 'pro'):
        return tail
    return host.removeprefix('www.')


def _get(obj: Any, name: str, default: Any = '') -> Any:
    return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)


def _target(location: str) -> str:
    text = ' '.join((location or '').strip().split()).title()
    # Query parsing is comparison only. Normalize lower-case city/state inputs.
    return re.sub(r'\b([A-Za-z]{2})$', lambda m: m.group(1).upper(), text)


def query_signature(trade: str, location: str) -> tuple[str, str]:
    return (' '.join((trade or '').lower().split()), ' '.join((location or '').lower().split()))


def query_fit(dossier: Any, *, trade: str, location: str, visible: bool = True,
              recommendation: str | None = None) -> dict[str, Any]:
    company = _get(dossier, 'company', {})
    email = _get(dossier, 'email')
    domain = company_domain_key(_get(dossier, 'domain'))
    kind = mailbox_kind(email)
    role = _get(_get(dossier, 'person', {}), 'role')
    role_text = role if isinstance(role, str) else ''
    facts = []
    for fact in _get(company, 'facts', []) or []:
        url, quote = _get(fact, 'source_url'), _get(fact, 'source_quote')
        if (_get(fact, 'confidence') == 'verified' and _get(fact, 'verification_method') == 'source_text'
                and isinstance(quote, str) and quote.strip()
                and isinstance(url, str) and urlparse(url).scheme in ('http', 'https')
                and urlparse(url).hostname):
            facts.append({'claim': str(_get(fact, 'claim')), 'source_url': url, 'source_quote': quote.strip()})
    quotes = [f['source_quote'] for f in facts]
    # Only cited source quotes can establish geography or corroborate a trade.
    geography_quotes = []
    for fact in facts:
        explicit = LocationVerifier().verify(evidence_texts=[fact['source_quote']])
        if (_LOCATION_CLAIM.search(fact['claim']) or any(e.field == 'city' for e in explicit.evidence)):
            geography_quotes.append(fact['source_quote'])
    # A state in a company name or trade fact is not physical-location proof.
    verification = LocationVerifier().verify(evidence_texts=geography_quotes, query=_target(location))
    want_city, want_state = _parse_target(_target(location))
    if not want_city and not want_state and re.fullmatch(r"[A-Za-z][A-Za-z .'-]{2,60}", (location or '').strip()):
        want_city = ' '.join(location.strip().lower().split())
    location_match = bool((want_city or want_state)
        and (not want_city or (verification.city or '').lower() == want_city.lower())
        and (not want_state or verification.state == want_state)
        and (verification.city or verification.state))
    want_trades = matching_trades(trade)
    have_trades = matching_trades(_get(company, 'industry'))
    sourced_trades = matching_trades(' '.join(quotes))
    trade_match = bool(want_trades and want_trades & have_trades & sourced_trades)
    reasons = []
    if not visible:
        reasons.append('not_visible')
    if not domain:
        reasons.append('unknown_company_domain')
    if kind == 'invalid':
        reasons.append('invalid_recipient')
    elif kind == 'irrelevant_department' or _IRRELEVANT_ROLE.search(role_text):
        reasons.append('irrelevant_recipient')
    if not want_trades:
        reasons.append('unrecognized_requested_trade')
    elif not trade_match:
        reasons.append('trade_not_source_confirmed')
    if not want_city and not want_state:
        reasons.append('unrecognized_requested_location')
    elif not location_match:
        reasons.append('location_not_source_confirmed_or_mismatched')
    signature = query_signature(trade, location)
    return {'version': COVERAGE_VERSION, 'trade': signature[0], 'location': signature[1],
            'eligible': not reasons, 'reasons': reasons, 'company_domain': domain,
            'contact_ready': (recommendation if recommendation is not None
                              else _get(dossier, 'recommendation')) == 'contact_now',
            'recipient_kind': kind, 'city': verification.city, 'state': verification.state,
            'location_match': location_match, 'trade_match': trade_match,
            'source_facts': facts}


class QueryCoverage:
    """One locked eligible-domain set shared by every path of a request."""
    def __init__(self, trade: str, location: str, prior_results: list[dict] | None = None):
        self.trade, self.location = trade, location
        self._domains: set[str] = set()
        self._fit_domains: set[str] = set()
        self._lock = threading.Lock()
        signature = query_signature(trade, location)
        for entry in prior_results or []:
            fit = entry.get('query_fit') if isinstance(entry, dict) else None
            if (isinstance(fit, dict) and fit.get('version') == COVERAGE_VERSION
                    and (fit.get('trade'), fit.get('location')) == signature
                    and fit.get('eligible') is True):
                domain = company_domain_key(fit.get('company_domain', ''))
                if domain and entry.get('query_coverage') is True:
                    self._fit_domains.add(domain)
                if domain and entry.get('working') is True and fit.get('contact_ready') is True:
                    self._domains.add(domain)

    @property
    def count(self) -> int:
        with self._lock:
            return len(self._domains)

    @property
    def query_count(self) -> int:
        with self._lock:
            return len(self._fit_domains)

    def accepts(self, dossier: Any, *, recommendation: str | None = None) -> bool:
        fit = query_fit(dossier, trade=self.trade, location=self.location, recommendation=recommendation)
        with self._lock:
            return fit['eligible'] and fit['contact_ready'] and fit['company_domain'] not in self._domains

    def result_fields(self, dossier: Any, *, visible: bool = True, new: bool = True,
                      recommendation: str | None = None) -> dict:
        fit = query_fit(dossier, trade=self.trade, location=self.location, visible=visible,
                        recommendation=recommendation)
        reason = 'accepted' if fit['eligible'] else ','.join(fit['reasons'])
        working = False
        query_coverage = False
        with self._lock:
            if fit['eligible'] and new:
                if fit['company_domain'] not in self._fit_domains:
                    self._fit_domains.add(fit['company_domain'])
                    query_coverage = True
                if not fit['contact_ready']:
                    reason = 'not_contact_now'
                elif fit['company_domain'] in self._domains:
                    reason = 'duplicate_company_domain'
                else:
                    self._domains.add(fit['company_domain'])
                    working = True
            elif not new:
                reason = 'already_researched'
        return {'working': working, 'visible': visible, 'query_fit': fit,
                'query_coverage': query_coverage,
                'coverage_unit': 'company_domain',
                'coverage_reason': reason}


def count_query_coverage(results: list[dict], *, trade: str, location: str) -> int:
    """Contact-ready source-fit company domains: the request's working target."""
    return QueryCoverage(trade, location, results).count


def query_fit_domain_count(results: list[dict], *, trade: str, location: str) -> int:
    """Source-fit company domains, including Nurture; separate from working."""
    return QueryCoverage(trade, location, results).query_count


def researched_contact_count(results: list[dict]) -> int:
    """Successful dossier contacts, distinct from failures and domain coverage."""
    return len({r['email'].strip().lower() for r in results if isinstance(r, dict)
                and isinstance(r.get('email'), str) and r['email'].strip()
                and not r.get('error') and 'company' in r and 'score' in r})
