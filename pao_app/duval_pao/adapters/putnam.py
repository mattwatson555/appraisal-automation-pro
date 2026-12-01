"""
Putnam County adapter (apps.putnam-fl.com/pa/property) — plain HTTP.

Protocol (verified live June 2026)
----------------------------------
The site is a server-rendered GrizzlyLogic-style PHP app (``main.php``,
posts to ``./``). No Playwright, no disclaimer gate, but a cookie session is
required because the detail tabs lazy-load and accumulate in the session.

Session : GET {BASE}/                              (sets the PHP session cookie)
Search  : POST {BASE}/  action=Search.parcelSearch
            search_by=Owner|Address|Parcel + the matching field(s);
            results are ``div.result-card[data-parcel-number]`` cards
            carrying data-parcel-pid + data-parcel-number.
Detail  : GET  {BASE}/?type=api&parcel={dashed}    (renders the "Main" tab and
            the always-present "Certified Parcel Details" summary card; carries
            the internal parcel_pid)
          then POST {BASE}/  action=Search.parcelDetails with
            parcel_pid / parcel_number / tab=<Value|Land|Sales|Improvements|
            Features> — each POST returns the FULL page with that tab now
            rendered, and loaded tabs ACCUMULATE in the session, so the final
            response contains every section.  We parse that final response.

Parcel ids are the dashed 2-2-2-4-4-4 form (e.g. 17-10-26-0000-0640-0010);
an 18-digit run with no dashes is re-formatted automatically.
"""
from __future__ import annotations

import http.cookiejar
import os
import re
import ssl
import tempfile
import time as _time
import urllib.parse
import urllib.request

from ..models.property import PropertyRecord
from .base import BasePAOAdapter
from .putnam_parser import extract_result_parcels, parse_putnam_record

BASE_URL = "https://apps.putnam-fl.com/pa/property/"
DETAIL_TABS = ["Value", "Land", "Sales", "Improvements", "Features"]
MAX_SEARCH_RESULTS = 12


class PutnamAdapter(BasePAOAdapter):

    def __init__(self, timeout: int = 30, headless: bool = True):
        super().__init__(timeout=timeout, headless=headless)
        self._opener = None
        self._jar = None

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_putnam_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    # ── session / transport ───────────────────────────────────────────── #

    def _get_opener(self):
        if self._opener is None:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            self._jar = http.cookiejar.CookieJar()
            self._opener = urllib.request.build_opener(
                urllib.request.HTTPSHandler(context=ctx),
                urllib.request.HTTPCookieProcessor(self._jar),
            )
            try:
                self._raw("GET", BASE_URL)          # establish PHP session
            except Exception as e:
                self._log(f"session warmup failed: {e}")
        return self._opener

    def _raw(self, method: str, url: str, body: bytes | None = None,
             extra: dict | None = None) -> str:
        headers = dict(self._default_headers())
        headers["Referer"] = BASE_URL
        if extra:
            headers.update(extra)
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        opener = self._opener or urllib.request.build_opener()
        with opener.open(req, timeout=self.timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")

    def _post(self, fields: dict) -> str:
        body = urllib.parse.urlencode(fields).encode()
        return self._raw("POST", BASE_URL, body,
                         {"Content-Type": "application/x-www-form-urlencoded"})

    # ── parcel helpers ─────────────────────────────────────────────────── #

    @staticmethod
    def _normalize_parcel(parcel_id: str) -> str:
        raw = (parcel_id or "").strip()
        digits = re.sub(r"\D", "", raw)
        if len(digits) == 18:
            return (f"{digits[0:2]}-{digits[2:4]}-{digits[4:6]}-"
                    f"{digits[6:10]}-{digits[10:14]}-{digits[14:18]}")
        return raw

    @staticmethod
    def _extract_pid(html: str) -> str:
        m = re.search(r'name="parcel_pid"[^>]*value="(\d+)"', html)
        if m:
            return m.group(1)
        m = re.search(r'data-parcel-pid="(\d+)"', html)
        return m.group(1) if m else ""

    def _fetch_full(self, parcel: str, pid: str = "") -> str:
        """Deep-link the parcel, then load every detail tab into the session;
        return the final (all-tabs) page HTML."""
        self._get_opener()
        url = f"{BASE_URL}?type=api&parcel={urllib.parse.quote(parcel)}"
        html = self._raw("GET", url)
        if not pid:
            pid = self._extract_pid(html)
        self._log(f"detail parcel={parcel} pid={pid or '?'}")
        if not pid:
            return html                              # not found / no detail
        for tab in DETAIL_TABS:
            try:
                html = self._post({
                    "action": "Search.parcelDetails",
                    "parcel_pid": pid, "parcel_number": parcel, "tab": tab})
            except Exception as e:
                self._log(f"tab {tab} failed: {e}")
        return html

    def _record(self, parcel: str, pid: str = "") -> PropertyRecord:
        html = self._fetch_full(parcel, pid)
        src = f"{BASE_URL}?type=api&parcel={parcel}"
        rec = parse_putnam_record(html, source_url=src)
        self._log(f"parsed parcel={rec.re_number!r} owner={rec.owner_name!r} "
                  f"bldgs={rec.num_buildings} sales={len(rec.sales_history)}")
        return rec

    # ── search ─────────────────────────────────────────────────────────── #

    def _search(self, fields: dict) -> list[PropertyRecord]:
        self._get_opener()
        base = {"action": "Search.parcelSearch", "owner_name": "",
                "search_address": "", "search_name_city": "*",
                "search_address_city": "*", "page": "1",
                "per_page": str(MAX_SEARCH_RESULTS), "search_year": "2026"}
        base.update(fields)
        self._log(f"search {fields}")
        try:
            html = self._post(base)
        except Exception as e:
            self._log(f"search error: {e}")
            return []
        pairs = extract_result_parcels(html, cap=MAX_SEARCH_RESULTS)
        self._log(f"search -> {len(pairs)} result cards")
        return [self._record(parcel, pid) for pid, parcel in pairs]

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        parcel = self._normalize_parcel(parcel_id)
        if not parcel:
            raise ValueError("Putnam: empty parcel id")
        rec = self._record(parcel)
        if rec.re_number or rec.owner_name:
            return rec
        # fall back through parcel search if the deep link rendered nothing
        recs = self._search({"search_by": "Parcel",
                             "parcel_section": parcel[:2],
                             "parcel_township": parcel[3:5],
                             "parcel_range": parcel[6:8]})
        if not recs:
            raise ValueError(f"Putnam: no match for parcel {parcel_id!r}")
        return recs[0]

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if len(name) < 2:
            return []
        return self._search({"search_by": "Owner", "owner_name": name})

    def search_by_address(
        self,
        street_number: str = "",
        street_name: str = "",
        street_type: str = "",
        city: str = "",
        unit: str = "",
        zip_code: str = "",
    ) -> list[PropertyRecord]:
        parts = [p for p in (street_number, street_name, street_type) if p]
        addr = " ".join(parts).strip()
        if not addr:
            return []
        return self._search({"search_by": "Address", "search_address": addr})
