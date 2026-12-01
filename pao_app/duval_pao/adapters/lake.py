"""
Lake County adapter (lakecopropappr.com) — plain HTTP, no Playwright.

Protocol (verified live June 2026)
----------------------------------
Classic ASP.NET WebForms behind a disclaimer cookie gate.

Session : GET  {ROOT}/property-disclaimer.aspx?to=%2fproperty-search.aspx%3f
          then POST it back (its __VIEWSTATE + the image-button .x/.y) — the
          server replies Set-Cookie: TermsOfUse=..., which unlocks the search
          and detail pages.  Without the cookie every page bounces back to the
          disclaimer.
Search  : GET {ROOT}/property-search.aspx for a fresh __VIEWSTATE, then POST it
          with ctl00$cphMain$btnSearch=Search plus the criteria text fields
          (txtOwnerName / txtStreet+txtCity / txtAltKey / txtSection+txtTownship
          +txtRange+txtSubdivisionNum+txtBlock+txtLot).  btnSearch is a real
          <input type=submit> (NOT __doPostBack), so plain HTTP works.
          Results render inline in the cphMain_gvParcels GridView; each row
          links to property-details.aspx?AltKey=N.
Detail  : GET {ROOT}/property-details.aspx?AltKey=N  → rich record HTML.

Parcel ids: the numeric Alternate Key (e.g. 3903065) is the primary key. A full
parcel strap (08-22-26-0301-000-12700) is split into
Section-Township-Range-SubdivisionNum-Block-Lot and searched.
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
from .lake_parser import extract_result_altkeys, parse_lake_record

ROOT = "https://lakecopropappr.com"
DISCLAIMER = f"{ROOT}/property-disclaimer.aspx?to=%2fproperty-search.aspx%3f"
SEARCH_PAGE = f"{ROOT}/property-search.aspx"
MAX_SEARCH_RESULTS = 12

_HIDDEN_RE = re.compile(
    r'<input[^>]*name="(__[A-Z]+)"[^>]*value="([^"]*)"', re.I)
_IMGBTN_RE = re.compile(r'<input[^>]*type="image"[^>]*name="([^"]+)"', re.I)


class LakeAdapter(BasePAOAdapter):

    def __init__(self, timeout: int = 30, headless: bool = True):
        super().__init__(timeout=timeout, headless=headless)
        self._opener = None
        self._ready = False

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_lake_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    # ── transport / session ────────────────────────────────────────────── #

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
        with self._get_opener().open(req, timeout=self.timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")

    @staticmethod
    def _hidden(html: str) -> dict:
        return {m.group(1): m.group(2) for m in _HIDDEN_RE.finditer(html)}

    def _accept_disclaimer(self):
        """Establish the TermsOfUse cookie (idempotent per adapter instance)."""
        if self._ready:
            return
        self._get_opener()
        try:
            page = self._raw("GET", DISCLAIMER)
            fields = self._hidden(page)
            m = _IMGBTN_RE.search(page)
            if m:
                fields[m.group(1) + ".x"] = "10"
                fields[m.group(1) + ".y"] = "10"
            body = urllib.parse.urlencode(fields).encode()
            self._raw("POST", DISCLAIMER, body,
                      {"Content-Type": "application/x-www-form-urlencoded"})
            self._ready = True
        except Exception as e:
            self._log(f"disclaimer failed: {e}")

    # ── detail ─────────────────────────────────────────────────────────── #

    def _record(self, altkey: str) -> PropertyRecord:
        self._accept_disclaimer()
        url = f"{ROOT}/property-details.aspx?AltKey={altkey}"
        html = self._raw("GET", url)
        rec = parse_lake_record(html, source_url=url)
        self._log(f"parsed altkey={altkey}: parcel={rec.re_number!r} "
                  f"owner={rec.owner_name!r} bldgs={rec.num_buildings} "
                  f"sales={len(rec.sales_history)}")
        return rec

    # ── search ─────────────────────────────────────────────────────────── #

    def _search(self, criteria: dict) -> list[str]:
        self._accept_disclaimer()
        try:
            page = self._raw("GET", SEARCH_PAGE)
        except Exception as e:
            self._log(f"search page load failed: {e}")
            return []
        fields = self._hidden(page)
        fields["ctl00$cphMain$btnSearch"] = "Search"
        for k, v in criteria.items():
            fields[f"ctl00$cphMain${k}"] = v
        self._log(f"search {criteria}")
        try:
            html = self._raw("POST", SEARCH_PAGE,
                             urllib.parse.urlencode(fields).encode(),
                             {"Content-Type": "application/x-www-form-urlencoded"})
        except Exception as e:
            self._log(f"search error: {e}")
            return []
        keys = extract_result_altkeys(html, cap=MAX_SEARCH_RESULTS)
        self._log(f"search -> {len(keys)} result rows")
        return keys

    def _records(self, altkeys: list[str]) -> list[PropertyRecord]:
        return [self._record(ak) for ak in altkeys]

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        pid = (parcel_id or "").strip()
        if not pid:
            raise ValueError("Lake: empty parcel id")
        digits = re.sub(r"\D", "", pid)
        # bare Alternate Key (≤ 8 digits, no dashes) → fetch the record directly
        if pid == digits and 0 < len(digits) <= 8:
            rec = self._record(digits)
            if rec.owner_name or rec.re_number:
                return rec
        # otherwise treat as a parcel strap and search by its components
        seg = [s for s in re.split(r"[-\s]+", pid) if s]
        if len(seg) >= 6:
            keys = self._search({
                "txtSection": seg[0], "txtTownship": seg[1], "txtRange": seg[2],
                "txtSubdivisionNum": seg[3], "txtBlock": seg[4], "txtLot": seg[5]})
        else:
            keys = self._search({"txtAltKey": pid})
        if not keys:
            raise ValueError(f"Lake: no match for parcel {parcel_id!r}")
        return self._record(keys[0])

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if len(name) < 2:
            return []
        return self._records(self._search({"txtOwnerName": name}))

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
        crit: dict[str, str] = {}
        if street:
            crit["txtStreet"] = street
        if city:
            crit["txtCity"] = city
        if not crit:
            return []
        return self._records(self._search(crit))
