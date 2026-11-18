"""Bounded, restart-safe imports from mechanically verified official sources.

Each source has its own lease, cursor and retry. Collection does not depend
on AI discovery, and every insert goes through the phone pool's suppression
and allocation protections. The committed catalogue describes real schemas;
unknown classifications remain raw stock rather than being guessed from names.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from app.discovery.tradefold import CANONICAL_TRADES
from app.phones.store import normalize_phone
from app.source_scout.bulk_fetch import fetch_bytes
from app.source_scout.tabular import read_rows

CATALOGUE = Path(__file__).parent / "seeds" / "official_phone_sources.json"
PAGE_SIZE = 1000
PAGES_PER_PASS = 5


def catalogue() -> list[dict[str, Any]]:
    sources = json.loads(CATALOGUE.read_text(encoding="utf-8"))
    ids: set[str] = set()
    for spec in sources:
        assert spec["source_id"] not in ids, "duplicate official source"
        ids.add(spec["source_id"])
        assert spec["url"].startswith(("https://", "http://search.msboc.us/"))
        assert spec["format"] in {"soda", "csv", "csv_stream", "xlsx", "zip/csv", "zip/txt", "msboc", "nv_listing", "wvclboard", "iowa"}
        assert spec["fields"].get("company") and spec["fields"].get("phone")
        assert all(t in CANONICAL_TRADES for t in spec.get("trade_mapping", {}).values())
    return sources


def source_coverage(slug: str = "", state: str = "") -> list[str]:
    return sorted(s["source_id"] for s in catalogue()
                  if (not state or s["state"] == state.upper())
                  and (not slug or slug in s.get("trade_mapping", {}).values()))


def _date(value: Any) -> date | None:
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y%m%d", "%m-%d-%Y"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    return None


def _tokens(value: Any, separator: str = "") -> list[str]:
    text = str(value or "").strip()
    return [v.strip() for v in text.split(separator) if v.strip()] if separator else [text]


def records_for(raw: dict[str, Any], spec: dict[str, Any], today: date) -> list[dict[str, Any]]:
    fields = spec["fields"]
    def val(key: str) -> str:
        cols = fields.get(key, [])
        if isinstance(cols, str):
            cols = [cols]
        return next((str(raw.get(c) or "").strip() for c in cols if str(raw.get(c) or "").strip()), "")

    if not val("company") or not normalize_phone(val("phone")):
        return []
    # Exact, case-insensitive allowed values; never fuzzy 'active' matching.
    for rule in spec.get("filters", []):
        tokens = _tokens(raw.get(rule["column"]), rule.get("separator", ""))
        if not {v.casefold() for v in tokens} & {v.casefold() for v in rule["allowed"]}:
            return []
    expiry = _date(val("expires"))
    if fields.get("expires") and (expiry is None or expiry < today):
        return []
    if spec.get("mail_state_only") and val("mail_state").upper() != spec["state"]:
        return []
    city = val("city")
    if val("city_state_zip"):
        from app.engines.verification.location_verifier import _US_STATES
        parts = val("city_state_zip").replace(",", " ").split()
        split = next((i for i in range(len(parts)-1, -1, -1) if parts[i].upper() in _US_STATES), None)
        if split is None or parts[split].upper() != spec["state"]:
            return []
        city = " ".join(parts[:split])
    source_trades = _tokens(val("trade"), spec.get("trade_separator", ""))
    for char in spec.get("trade_normalization", {}).get("remove_characters", []):
        source_trades = [t.replace(char, "") for t in source_trades]
    mapping = {k.casefold(): v for k, v in spec.get("trade_mapping", {}).items()}
    slugs = list(dict.fromkeys(mapping[t.casefold()] for t in source_trades if t.casefold() in mapping))
    # Registration proves identity, not a specific trade. Explicit raw
    # collection lets the existing fact-enrichment lane verify it later.
    if not slugs and not spec.get("keep_unclassified", False):
        return []
    primary = "gc" if "gc" in slugs else (slugs[0] if slugs else "")
    return [{
        "phone": val("phone"), "business_name": val("company"),
        "person_name": val("person"), "trade_category": primary,
        "state_only": not bool(primary), "state": spec["state"],
        "city": city, "source": spec["source_id"],
        "source_url": spec["url"], "license_status": val("status") or "REGISTERED",
        "confirmed_trades": slugs, "license_ref": val("license"),
        "source_classification": val("trade"),
    }]


def _stock_records(store: Any, phones: Any, records: list[dict[str, Any]], stamp: str) -> dict[str, int]:
    """Keep all source evidence while emitting one row per normalized phone.

    The existing phone pool models one primary trade per business/phone.
    Preserve every confirmed trade separately; never duplicate a phone just
    to fan it out into trade buckets or spelling variants of a business.
    """
    con = store._conn()
    try:
        con.execute("CREATE TABLE IF NOT EXISTS official_phone_facts (source_id TEXT NOT NULL, "
                    "phone TEXT NOT NULL, business_name TEXT NOT NULL, license_ref TEXT NOT NULL DEFAULT '', "
                    "trades TEXT NOT NULL, source_url TEXT NOT NULL, checked_at TEXT NOT NULL, "
                    "classification TEXT NOT NULL DEFAULT '', "
                    "PRIMARY KEY(source_id,phone,business_name,license_ref,classification))")
        for rec in records:
            con.execute("INSERT INTO official_phone_facts VALUES (?,?,?,?,?,?,?,?) ON CONFLICT "
                        "DO UPDATE SET trades=excluded.trades,source_url=excluded.source_url,checked_at=excluded.checked_at",
                        (rec["source"], normalize_phone(rec["phone"]), rec["business_name"], rec["license_ref"],
                         json.dumps(rec["confirmed_trades"]), rec["source_url"], stamp, rec["source_classification"]))
        con.commit()
    finally:
        con.close()
    unique: dict[str, dict[str, Any]] = {}
    for rec in records:
        key = normalize_phone(rec["phone"])
        if key not in unique or (not unique[key]["trade_category"] and rec["trade_category"]):
            unique[key] = rec
    existing: dict[str, list[tuple]] = {}
    con = phones._conn()
    try:
        keys = list(unique)
        for start in range(0, len(keys), 500):
            batch = keys[start:start + 500]
            marks = ",".join("?" for _ in batch)
            for row in con.execute(f"SELECT phone,id,business_name,trade,state FROM phone_leads WHERE phone IN ({marks})", batch):
                existing.setdefault(row[0], []).append(row[1:])
    finally:
        con.close()
    # A exact company/state/phone match can upgrade raw stock from a verified
    # classification. Existing qualified rows and user allocations survive.
    verified = 0
    for phone, rows in existing.items():
        rec = unique[phone]
        if not rec["trade_category"]:
            continue
        for lead_id, name, trade, state in rows:
            if not trade and name == rec["business_name"] and state == rec["state"]:
                verified += bool(phones.set_trade_resolution(
                    lead_id, trade=rec["trade_category"], evidence_url=rec["source_url"],
                    evidence_kind="official_license", evidence_ref=rec["license_ref"]))
    result = phones.add([rec for phone, rec in unique.items() if phone not in existing])
    result["duplicate"] += len(records) - len(unique) + len(existing)
    result["verified"] = verified
    return result


def _fetch_soda(spec: dict[str, Any], offset: int) -> tuple[list[str], list[dict[str, Any]]]:
    import httpx
    params = {"$limit": PAGE_SIZE, "$offset": offset, "$order": spec.get("order", ":id")}
    if spec.get("where"):
        params["$where"] = spec["where"].replace("{recent_cutoff}", (date.today() - timedelta(days=365)).isoformat()).replace("{today}", date.today().isoformat())
    response = httpx.get(spec["url"], params=params, timeout=40, follow_redirects=True)
    response.raise_for_status()
    rows = response.json()
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        raise ValueError("official endpoint did not return rows")
    return sorted({k for row in rows for k in row}), rows


def _fetch_csv_page(spec: dict[str, Any], offset: int) -> tuple[list[str], list[dict[str, Any]]]:
    """Read a bounded CSV window without downloading a statewide file whole."""
    import csv
    import itertools
    import time
    import httpx
    started = time.monotonic()
    with httpx.stream("GET", spec["url"], timeout=40, follow_redirects=True) as response:
        response.raise_for_status()
        def lines():
            total = 0
            for line in response.iter_lines():
                total += len(line)
                if total > 200_000_000 or time.monotonic() - started > 120:
                    raise ValueError("official CSV window exceeded bounded transfer")
                yield line.lstrip("\ufeff") + "\n"
        reader = csv.DictReader(lines())
        columns = list(reader.fieldnames or [])
        if set(spec["required_columns"]) - set(columns):
            raise ValueError("official CSV header changed or endpoint returned HTML")
        prefix = list(itertools.islice(reader, 100))
        # CSLB exposes neither range support nor a reliable HTTP version.
        # Detect changed headers/prefix and periodically rewind even when a
        # change occurs beyond that prefix. A resweep repairs shifted rows;
        # normalized phone identity makes the repeated windows harmless.
        rewind_days = max(1, int(spec.get("rewind_days", 7)))
        period = date.today().toordinal() // rewind_days
        identity = hashlib.sha256(json.dumps({"columns": columns, "prefix": prefix,
            "etag": response.headers.get("etag", ""), "modified": response.headers.get("last-modified", ""),
            "period": period}, sort_keys=True).encode()).hexdigest()
        if identity != spec.get("_snapshot_version", ""):
            offset = 0
        spec["_window_cursor"] = offset
        spec["_window_version"] = identity
        rows = []
        for idx, row in enumerate(itertools.chain(prefix, reader)):
            if idx < offset:
                continue
            rows.append(row)
            if len(rows) >= PAGE_SIZE * PAGES_PER_PASS:
                break
    return columns, rows


def parse_msboc(data: bytes, spec: dict[str, Any]) -> tuple[list[str], list[dict[str, str]]]:
    """Mississippi's official XLS export is a malformed eight-column HTML table."""
    import re
    from bs4 import BeautifulSoup
    table = BeautifulSoup(data, "html.parser").find("table")
    if table is None:
        raise ValueError("MSBOC export has no contractor table")
    columns = ["type", "company", "license", "address", "city", "mail_state", "zip", "phone", "status", "trade"]
    rows = []
    for tr in table.find_all("tr", recursive=False):
        cells = [td.get_text(" ", strip=True) for td in tr.find_all("td", recursive=False)]
        if not cells or cells[0] == "Type":
            continue
        if len(cells) != 8:
            raise ValueError("MSBOC export row is not eight columns")
        match = re.fullmatch(r"([0-9]+(?:-[A-Z]+)?)\s+(Licensed)", cells[2], flags=re.I)
        row = dict(zip(columns[:8], cells))
        row["license"] = match.group(1) if match else cells[2]
        row["status"] = "Licensed" if match else "INVALID"
        row["trade"] = spec["board_trade"]
        rows.append(row)
    if not rows:
        raise ValueError("MSBOC export contains no contractor rows")
    return columns, rows


def _fetch_msboc(spec: dict[str, Any]) -> bytes:
    import httpx
    response = httpx.get(spec["url"], timeout=60, follow_redirects=True,
                         headers={"User-Agent": "LeadHunterPro/1.0 (public official source verification)"})
    response.raise_for_status()
    if len(response.content) > 10_000_000:
        raise ValueError("MSBOC export exceeds bounded download")
    return response.content


def _fetch_wv(spec: dict[str, Any], offset: int) -> tuple[list[str], list[dict[str, Any]]]:
    from app.source_scout.wv_official import fetch
    return fetch(spec, offset, 100)


def _fetch_nv(spec: dict[str, Any]) -> tuple[list[dict[str, Any]], bytes]:
    from app.source_scout.nv_official import fetch
    rows, _, data = fetch()
    return rows, data


def _fetch_iowa(spec: dict[str, Any]) -> tuple[list[dict[str, Any]], bytes]:
    from app.phones.iowa import _cached_rows
    rows = _cached_rows()
    return rows, json.dumps(rows, sort_keys=True).encode()


def _progress(store: Any, source_id: str) -> int:
    con = store._conn()
    try:
        con.execute("CREATE TABLE IF NOT EXISTS official_phone_progress (source_id TEXT PRIMARY KEY, "
                    "cursor INTEGER NOT NULL DEFAULT 0, rows_seen INTEGER NOT NULL DEFAULT 0, "
                    "inserted INTEGER NOT NULL DEFAULT 0, duplicate INTEGER NOT NULL DEFAULT 0, "
                    "last_checked_at TEXT NOT NULL DEFAULT '', last_error TEXT NOT NULL DEFAULT '')")
        if "version" not in {r[1] for r in con.execute("PRAGMA table_info(official_phone_progress)")}:
            con.execute("ALTER TABLE official_phone_progress ADD COLUMN version TEXT NOT NULL DEFAULT ''")
        con.execute("INSERT OR IGNORE INTO official_phone_progress(source_id) VALUES (?)", (source_id,))
        con.commit()
        return int(con.execute("SELECT cursor FROM official_phone_progress WHERE source_id=?", (source_id,)).fetchone()[0])
    finally:
        con.close()


def _ack(store: Any, sid: str, cursor: int, seen: int, inserted: int, duplicate: int, stamp: str, error: str = "", version: str | None = None) -> None:
    con = store._conn()
    try:
        con.execute("UPDATE official_phone_progress SET cursor=?, rows_seen=rows_seen+?, "
                    "inserted=inserted+?, duplicate=duplicate+?, last_checked_at=?, last_error=?, version=COALESCE(?,version) WHERE source_id=?",
                    (cursor, seen, inserted, duplicate, stamp, error[:500], version, sid))
        con.commit()
    finally:
        con.close()


def sync_official(store: Any, phones: Any, *, sources: list[dict[str, Any]] | None = None,
                  fetch_soda: Callable = _fetch_soda, fetch_bulk: Callable = fetch_bytes,
                  fetch_msboc: Callable = _fetch_msboc,
                  fetch_csv_page: Callable = _fetch_csv_page,
                  fetch_wv: Callable = _fetch_wv, fetch_nv: Callable = _fetch_nv,
                  fetch_iowa: Callable = _fetch_iowa,
                  now: Callable = lambda: datetime.now(timezone.utc)) -> dict[str, Any]:
    summary: dict[str, Any] = {"checked": [], "skipped": [], "sources": {}, "inserted": 0, "errors": {}}
    for spec in (sources if sources is not None else catalogue()):
        sid = spec["source_id"]
        instant = now().astimezone(timezone.utc)
        stamp = instant.isoformat(timespec="seconds")
        job = "official_phone:" + sid
        # No mutation of the scout's proposed/promoted lifecycle: a verified
        # hand connector is explicitly identified in seed metadata instead.
        store.seed_upsert(sid, seed_domain="phones", state=spec["state"], kind="official_connector",
                          name=spec.get("name", sid), endpoint=spec["url"], base_url=spec["url"],
                          seed_meta={"collector": "official_sync", "verified_at": spec.get("verified_at", ""),
                                     "scope": spec.get("scope", "state_license"), "schema": spec["required_columns"]})
        if not store.claim_scheduled_pass(job, stamp, (instant + timedelta(minutes=30)).isoformat(timespec="seconds")):
            summary["skipped"].append(sid)
            continue
        cursor = _progress(store, sid)
        con = store._conn()
        try:
            version = con.execute("SELECT version FROM official_phone_progress WHERE source_id=?", (sid,)).fetchone()[0]
        finally:
            con.close()
        seen = inserted = duplicate = rejected = raw_stock = 0
        complete = False
        try:
            checksum = ""
            paged = spec["format"] in {"soda", "csv_stream", "wvclboard"}
            page_limit = (PAGE_SIZE * PAGES_PER_PASS if spec["format"] == "csv_stream" else
                          100 if spec["format"] == "wvclboard" else PAGE_SIZE)
            if paged:
                pages = 1 if spec["format"] == "csv_stream" else PAGES_PER_PASS
            else:
                if spec["format"] in {"nv_listing", "iowa"}:
                    native_rows, data = fetch_nv(spec) if spec["format"] == "nv_listing" else fetch_iowa(spec)
                else:
                    data = fetch_msboc(spec) if spec["format"] == "msboc" else fetch_bulk({"method": "GET", "url": spec["url"], "format": spec["format"],
                                   "file_shape": spec.get("file_shape", {})})
                checksum = hashlib.sha256(data).hexdigest()
                if store.snapshot_checksum(sid) == checksum:
                    pages = 0
                    complete = True
                else:
                    if spec["format"] in {"nv_listing", "iowa"}:
                        columns, bulk_rows = sorted({key for row in native_rows for key in row}), native_rows
                    else:
                        columns, bulk_rows = parse_msboc(data, spec) if spec["format"] == "msboc" else read_rows(data, fmt=spec["format"], file_shape=spec.get("file_shape", {}), max_rows=0)
                    pages = 1
            for _ in range(pages):
                if spec["format"] == "soda":
                    columns, rows = fetch_soda(spec, cursor)
                elif spec["format"] == "csv_stream":
                    window_spec = dict(spec, _snapshot_version=version)
                    columns, rows = fetch_csv_page(window_spec, cursor)
                    cursor = int(window_spec.get("_window_cursor", cursor))
                    version = str(window_spec.get("_window_version", version))
                elif spec["format"] == "wvclboard":
                    columns, rows = fetch_wv(spec, cursor)
                else:
                    columns, rows = columns, bulk_rows
                missing = set(spec["required_columns"]) - set(columns)
                if missing and rows:
                    raise ValueError("official schema missing: " + ",".join(sorted(missing)))
                if missing and not paged:
                    raise ValueError("empty or changed official bulk schema")
                records = []
                for row in rows:
                    built = records_for(row, spec, instant.date())
                    rejected += not bool(built)
                    raw_stock += sum(bool(r["state_only"]) for r in built)
                    records.extend(built)
                counts = {"inserted": 0, "duplicate": 0}
                for start in range(0, len(records), PAGE_SIZE):
                    result = _stock_records(store, phones, records[start:start + PAGE_SIZE], stamp)
                    for key in counts:
                        counts[key] += result[key]
                seen += len(rows)
                inserted += counts["inserted"]
                duplicate += counts["duplicate"]
                complete = not paged or len(rows) < page_limit
                cursor = 0 if complete else cursor + len(rows)
                # Acknowledge after pool commit. A crash repeats only the
                # unfinished page, which the normalized-phone index dedups.
                _ack(store, sid, cursor, len(rows), counts["inserted"], counts["duplicate"], stamp, version=version)
                if complete:
                    break
            if checksum and pages:
                store.record_snapshot(sid, checksum, rows_seen=seen, inserted=inserted)
            delay = timedelta(days=1) if complete else timedelta(hours=1)
            result = {"rows": seen, "inserted": inserted, "duplicate": duplicate, "rejected": rejected,
                      "raw_candidates": raw_stock, "cursor": cursor, "complete": complete}
            summary["checked"].append(sid)
            summary["sources"][sid] = result
            summary["inserted"] += inserted
            store.finish_scheduled_pass(job, now=stamp, next_due_at=(instant + delay).isoformat(timespec="seconds"),
                                        outcome="success" if complete else "continuing", detail=json.dumps(result))
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"[:500]
            summary["errors"][sid] = detail
            # Completed page acknowledgments survive a later page error.
            _ack(store, sid, cursor, 0, 0, 0, stamp, detail)
            summary["inserted"] += inserted
            store.finish_scheduled_pass(job, now=stamp, next_due_at=(instant + timedelta(hours=1)).isoformat(timespec="seconds"),
                                        outcome="retry", detail=detail)
    return summary
