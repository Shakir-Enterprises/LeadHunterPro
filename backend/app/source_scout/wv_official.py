"""Read the official WV board's documented public search and pagination.

Each fetch owns an anonymous session because verifyPage uses server-side search
state. No login, CAPTCHA handling, retries around blocks, or credentials.
"""
from __future__ import annotations

import json
from html.parser import HTMLParser
from typing import Any

import requests

BASE = "https://wvclboard.wv.gov"
PAGE_SIZE = 100
COLUMNS = ["license", "company", "dba", "address", "city", "state", "zip",
           "county", "phone", "class", "expires"]


class PublicSourceBlocked(RuntimeError):
    pass


class _SearchForm(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.in_form = False
        self.inputs: dict[str, str] = {}
        self.captcha = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "form" and a.get("id") == "form":
            self.in_form = True
        if "g-recaptcha" in (a.get("class") or "").split():
            self.captcha = True
        if self.in_form and tag == "input" and a.get("name"):
            self.inputs[str(a["name"])] = a.get("value") or ""

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self.in_form = False


def _read(response: requests.Response, max_bytes: int = 2_000_000) -> str:
    if response.status_code in (401, 403, 429):
        raise PublicSourceBlocked(f"WV public source returned HTTP {response.status_code}")
    response.raise_for_status()
    if not response.url.startswith(BASE + "/") or "/errors/" in response.url:
        raise PublicSourceBlocked("WV source redirected away from its public search")
    body = bytearray()
    try:
        for chunk in response.iter_content(65_536):
            body.extend(chunk)
            if len(body) > max_bytes:
                raise RuntimeError("WV response exceeded the bounded public-source size")
    finally:
        response.close()
    return body.decode("utf-8-sig", errors="replace")


def _json(response: requests.Response) -> dict[str, Any]:
    text = _read(response)
    try:
        value = json.loads(text)
    except ValueError as exc:
        raise PublicSourceBlocked("WV public search did not return its documented JSON") from exc
    if not isinstance(value, dict) or not isinstance(value.get("records"), list):
        raise RuntimeError("WV public search schema changed")
    return value


def fetch(spec: dict[str, Any], offset: int, limit: int) -> tuple[list[str], list[dict[str, Any]]]:
    """Return source columns and up to 100 records from a valid public query.

    ``spec['search_params']`` carries a board classification code, company name,
    city or valid partial license number. An unrestricted blank query was
    rejected by the board, so only UI-supported nonempty queries are allowed.
    ``offset`` advances through pages of 100; returned data keeps raw class and
    expiration values for the caller's trade and expiry filtering.
    """
    if offset < 0 or limit < 1:
        return COLUMNS.copy(), []
    fields = {"licNo": "", "busiName": "", "busiClas": "", "busiDba": "", "city": "", "cnty": ""}
    query = spec.get("search_params", {})
    if not isinstance(query, dict) or any(key not in fields for key in query):
        raise ValueError("WV search_params must contain documented public form fields")
    fields.update({key: str(value) for key, value in query.items()})
    if not any(fields.values()):
        raise ValueError("WV public search requires a classification, name, location or license number")
    if fields["licNo"] and (len(fields["licNo"]) < 4 or not fields["licNo"].startswith("WV")):
        raise ValueError("WV partial license search requires at least four characters starting WV")
    timeout = (8, 30)
    with requests.Session() as session:
        session.headers.update({"User-Agent": "LeadHunterPro/1.0 (public official source sync)"})
        page = _read(session.get(BASE + "/verify/", timeout=timeout, stream=True))
        form = _SearchForm()
        form.feed(page)
        if form.captcha:
            raise PublicSourceBlocked("WV public search requires CAPTCHA")
        if form.inputs.get("action") != "verifySearch":
            raise RuntimeError("WV documented search form changed")
        search_data = dict(form.inputs)
        search_data.update(fields)
        search_data["action"] = "verifySearch"
        search = _json(session.post(BASE + "/verify/ajax/", data=search_data,
                                    timeout=timeout, stream=True))
        try:
            total = int(search["records"][0]["count"])
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise RuntimeError("WV public search count schema changed") from exc
        if offset >= total:
            return COLUMNS.copy(), []
        result = _json(session.post(BASE + "/verify/ajax/", data={
            "action": "verifyPage", "pageNo": str(offset // PAGE_SIZE + 1),
            "recsPage": str(PAGE_SIZE),
        }, timeout=timeout, stream=True))
        rows = result["records"]
        if any(not isinstance(row, dict) or not set(COLUMNS).issubset(row) for row in rows):
            raise RuntimeError("WV public contractor row schema changed")
        start = offset % PAGE_SIZE
        return COLUMNS.copy(), rows[start:start + min(limit, PAGE_SIZE - start)]
