"""
Escambia County adapter (escpa.org/CAMA) — plain HTTP, no Playwright.

Protocol (verified live June 2026)
----------------------------------
IIS / ASP.NET WebForms. No bot gate / JS. The detail page needs no cookies, but
the search POST 302-redirects to a server-session-keyed results page, so the GET
+ POST + redirect MUST share an ``ASP.NET_SessionId`` cookie (a cookie jar).

Search : GET  {ROOT}/Search.aspx  for a fresh
           __VIEWSTATE / __VIEWSTATEGENERATOR / __EVENTVALIDATION, then POST the
           same URL with those plus
             ctl00$MasterPlaceHolder$txtValue = <owner | parcel>
             ctl00$MasterPlaceHolder$btnSubmit = Search
             ctl00$hfMode = REAL ESTATE SEARCH
         → 302 to SearchResultList.aspx?s=prq (followed automatically when the
           session cookie rides along); rows live in table id
           ctl00_MasterPlaceHolder_grdv (header row uses <th>, data rows <td>):
           cell 3 = Parcel ID, 4 = Name, 5 = Site Address, 7 = Bldgs. The Parcel
           ID in col 3 is the detail key (NOT the __doPostBack 'View Card').
Detail : GET {ROOT}/Detail_a.aspx?s=<16-char parcel>  (NO cookies).
           'Detail.aspx' 404s — it MUST be Detail_a.aspx.

Parcel ids: 16-char alphanumeric strap (e.g. 021S291004000000); strip any dashes
before use.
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
from .escambia_parser import extract_result_parcels, parse_escambia_record

ROOT = "https://www.escpa.org/CAMA"
SEARCH_PAGE = f"{ROOT}/Search.aspx"
MAX_SEARCH_RESULTS = 12

_HIDDEN_RE = re.compile(
    r'<input[^>]*name="(__[A-Z]+)"[^>]*value="([^"]*)"', re.I)


class EscambiaAdapter(BasePAOAdapter):

    county_code = "escambia"
    county_name = "Escambia"
    state = "FL"
    display_name = "Escambia"

    def __init__(self, timeout: int = 30, headless: bool = True):
        super().__init__(timeout=timeout, headless=headless)
        self._opener = None

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_escambia_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    # ── transport (cookie-aware: search 302s to a session-keyed page) ────── #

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
        return self._opener

    def _raw(self, method: str, url: str, body: bytes | None = None,
             extra: dict | None = None) -> tuple[str, str]:
        headers = dict(self._default_headers())
        headers["Referer"] = SEARCH_PAGE
        if extra:
            headers.update(extra)
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        with self._get_opener().open(req, timeout=self.timeout) as r:
            return r.read().decode("utf-8", errors="replace"), r.url

    @staticmethod
    def _hidden(html: str) -> dict:
        return {m.group(1): m.group(2) for m in _HIDDEN_RE.finditer(html)}

    # ── detail ─────────────────────────────────────────────────────────── #

    def _record(self, parcel: str) -> PropertyRecord:
        url = f"{ROOT}/Detail_a.aspx?s={urllib.parse.quote(parcel)}"
        html, _ = self._raw("GET", url)
        rec = parse_escambia_record(html, parcel_id=parcel, source_url=url)
        self._log(f"parsed {parcel}: owner={rec.owner_name!r} bldgs={rec.num_buildings} "
                  f"sales={len(rec.sales_history)}")
        return rec

    def _records(self, parcels: list[str]) -> list[PropertyRecord]:
        out: list[PropertyRecord] = []
        for p in parcels:
            try:
                out.append(self._record(p))
            except Exception as e:
                self._log(f"record {p} failed: {e}")
        return out

    # ── search ─────────────────────────────────────────────────────────── #

    def _search(self, value: str) -> list[str]:
        try:
            page, _ = self._raw("GET", SEARCH_PAGE)
        except Exception as e:
            self._log(f"search page load failed: {e}")
            return []
        fields = self._hidden(page)
        fields["ctl00$MasterPlaceHolder$txtValue"] = value
        fields["ctl00$MasterPlaceHolder$btnSubmit"] = "Search"
        fields["ctl00$hfMode"] = "REAL ESTATE SEARCH"
        self._log(f"search {value!r}")
        try:
            # 302s to SearchResultList.aspx?s=prq; the cookie jar carries the
            # session so the redirect target renders the results grid.
            html, final_url = self._raw(
                "POST", SEARCH_PAGE, urllib.parse.urlencode(fields).encode(),
                {"Content-Type": "application/x-www-form-urlencoded"})
        except Exception as e:
            self._log(f"search error: {e}")
            return []
        # An exact-parcel search may land straight on the detail page.
        if "Detail_a.aspx" in (final_url or ""):
            m = re.search(r"[?&]s=([0-9A-Za-z]{14,18})", final_url)
            if m:
                return [m.group(1).upper()]
        parcels = extract_result_parcels(html, cap=MAX_SEARCH_RESULTS)
        self._log(f"search -> {len(parcels)} parcels")
        return parcels

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        pid = (parcel_id or "").strip()
        if not pid:
            raise ValueError("Escambia: empty parcel id")
        dense = re.sub(r"[^0-9A-Za-z]", "", pid).upper()
        # 16-char strap → fetch the detail page directly (no cookies needed)
        if 14 <= len(dense) <= 18:
            try:
                rec = self._record(dense)
                if rec.owner_name or rec.site_address:
                    return rec
            except Exception as e:
                self._log(f"direct detail {dense} failed: {e}")
        parcels = self._search(pid)
        if not parcels:
            raise ValueError(f"Escambia: no match for parcel {parcel_id!r}")
        return self._record(parcels[0])

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if len(name) < 2:
            return []
        return self._records(self._search(name))

    def search_by_address(
        self,
        street_number: str = "",
        street_name: str = "",
        street_type: str = "",
        city: str = "",
        unit: str = "",
        zip_code: str = "",
    ) -> list[PropertyRecord]:
        street = " ".join(x for x in (street_number, street_name, street_type) if x).strip()
        if not street:
            return []
        return self._records(self._search(street))
