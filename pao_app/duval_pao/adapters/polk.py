"""
Polk County adapter (polkflpa.gov) — plain HTTP, no Playwright.

NOTE: the PAO domain MOVED from polkpa.org to **polkflpa.gov** (the old domain
serves a "domain changed" stub).

Protocol (verified live June 2026)
----------------------------------
Detail : GET {ROOT}/CamaDisplay.aspx?OutputMode=Display&SearchType=RealEstate&
         ParcelID={id}  — **stateless** (no cookies/session needed); ~116 KB HTML.
Search : classic ASP.NET WebForms, replayable.
         1. GET {ROOT}/CamaSearch.aspx → session cookies + __VIEWSTATE /
            __VIEWSTATEGENERATOR / __EVENTVALIDATION.
         2. POST {ROOT}/CamaSearch.aspx?cookie_test=true echoing ALL hidden
            fields (the search silently no-ops if any are missing) plus
            ctl00$mainCopy$rblRealTangible=Real, ctl00$mainCopy$searchRE_name
            (owner) / ctl00$mainCopy$searchRE_address (address) /
            ctl00$mainCopy$searchRE_id (parcel), and the submit button.
         Results render inline; rows link CamaDisplay.aspx?...ParcelID=N.

ids: the parcel strap (e.g. 25-28-01-306000-000060) — dashes stripped to the
bare numeric ParcelID the detail page needs.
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

from bs4 import BeautifulSoup

from ..models.property import PropertyRecord
from .base import BasePAOAdapter
from .polk_parser import extract_result_parcels, parse_polk_record

ROOT = "https://www.polkflpa.gov"
SEARCH_PAGE = f"{ROOT}/CamaSearch.aspx"
SEARCH_POST = f"{ROOT}/CamaSearch.aspx?cookie_test=true"
MAX_SEARCH_RESULTS = 12


class PolkAdapter(BasePAOAdapter):

    def __init__(self, timeout: int = 30, headless: bool = True):
        super().__init__(timeout=timeout, headless=headless)
        self._opener = None

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_polk_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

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
             extra: dict | None = None) -> str:
        headers = dict(self._default_headers())
        headers["Referer"] = SEARCH_PAGE
        if extra:
            headers.update(extra)
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        opener = self._opener or urllib.request.build_opener()
        with opener.open(req, timeout=self.timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")

    # ── detail ─────────────────────────────────────────────────────────── #

    @staticmethod
    def _normalize(parcel_id: str) -> str:
        return re.sub(r"[^0-9A-Za-z]", "", parcel_id or "")

    def _record(self, parcel: str) -> PropertyRecord:
        url = (f"{ROOT}/CamaDisplay.aspx?OutputMode=Display&SearchType=RealEstate"
               f"&ParcelID={urllib.parse.quote(parcel)}")
        html = self._raw("GET", url)
        rec = parse_polk_record(html, parcel_id=parcel, source_url=url)
        self._log(f"parsed parcel={parcel}: owner={rec.owner_name!r} "
                  f"bldgs={rec.num_buildings} sales={len(rec.sales_history)}")
        return rec

    # ── search ─────────────────────────────────────────────────────────── #

    def _search(self, field: str, value: str) -> list[PropertyRecord]:
        self._get_opener()
        try:
            page = self._raw("GET", SEARCH_PAGE)
        except Exception as e:
            self._log(f"search page load failed: {e}")
            return []
        soup = BeautifulSoup(page, "html.parser")
        fields: dict[str, str] = {}
        for inp in soup.find_all("input"):
            name = inp.get("name")
            if name:
                fields[name] = inp.get("value", "")
        # keep only the hidden/state fields + set the search inputs
        keep = {k: v for k, v in fields.items()
                if k.startswith("__") or k.startswith("ctl00$mainCopy$")}
        keep["ctl00$mainCopy$rblRealTangible"] = "Real"
        keep["ctl00$mainCopy$searchRE_name"] = ""
        keep["ctl00$mainCopy$searchRE_address"] = ""
        keep["ctl00$mainCopy$searchRE_id"] = ""
        keep[field] = value
        keep["ctl00$mainCopy$submitSearch"] = "Search for Property"
        body = urllib.parse.urlencode(keep).encode()
        self._log(f"search {field}={value!r}")
        try:
            html = self._raw("POST", SEARCH_POST, body,
                             {"Content-Type": "application/x-www-form-urlencoded"})
        except Exception as e:
            self._log(f"search error: {e}")
            return []
        # a single exact match may redirect straight to the detail page
        if "CamaDisplay" in html and "Building Characteristics" in html:
            rec = parse_polk_record(html)
            if rec.owner_name:
                return [rec]
        parcels = extract_result_parcels(html, cap=MAX_SEARCH_RESULTS)
        self._log(f"search -> {len(parcels)} result parcels")
        return [self._record(p) for p in parcels]

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        parcel = self._normalize(parcel_id)
        if not parcel:
            raise ValueError("Polk: empty parcel id")
        rec = self._record(parcel)
        if rec.owner_name or rec.buildings:
            return rec
        recs = self._search("ctl00$mainCopy$searchRE_id", parcel)
        if not recs:
            raise ValueError(f"Polk: no match for parcel {parcel_id!r}")
        return recs[0]

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if len(name) < 2:
            return []
        return self._search("ctl00$mainCopy$searchRE_name", name)

    def search_by_address(
        self,
        street_number: str = "",
        street_name: str = "",
        street_type: str = "",
        city: str = "",
        unit: str = "",
        zip_code: str = "",
    ) -> list[PropertyRecord]:
        addr = " ".join(x for x in (street_number, street_name, street_type) if x).strip()
        if not addr:
            return []
        return self._search("ctl00$mainCopy$searchRE_address", addr)
