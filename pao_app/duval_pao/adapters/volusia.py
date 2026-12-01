"""
Volusia County adapter (vcpa.vcgov.org) — plain HTTP, no Playwright.

Protocol (verified live June 2026)
----------------------------------
Session : GET {BASE}/search/real-property-classic  (sets base cookies);
          then inject cookie  acceptedNewDisclaimer=true  — WITHOUT it the
          summary page renders a "Parcel Not Found" / disclaimer stub and
          the data sections never appear.
Search  : POST {BASE}/api/search/real-property-classic
          DataTables server-side body: draw/start/length + the search form
          fields (short_parcel_id, altkey, ownername, streetnum, streetname,
          streetunit, zipcode, section, township, range, sublot, block, lot,
          subdivision, subdivision_search).  The site JS appends "*" to text
          fields for prefix matching; this adapter does the same.
          → JSON {data:[{ALTKEY,PARCEL,OWNER,STREET,CITY,PC}], recordsTotal}
Detail  : GET {BASE}/parcel/summary/?altkey={ALTKEY}  (same session +
          disclaimer cookie + Referer) → server-rendered HTML (≈200 KB).
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import ssl
import tempfile
import time as _time
import urllib.parse
import urllib.request

from ..models.property import PropertyRecord
from .base import BasePAOAdapter
from .volusia_parser import parse_search_results, parse_volusia_record

BASE_URL = "https://vcpa.vcgov.org"
SEARCH_PAGE = f"{BASE_URL}/search/real-property-classic"
SEARCH_API = f"{BASE_URL}/api/search/real-property-classic"
MAX_SEARCH_RESULTS = 10

# form fields the site JS does NOT auto-append "*" to
_NO_WILDCARD = {"streetnum", "streetdir", "luc", "millage_group",
                "streetsuffix", "cityname", "subdivision"}

_BASE_FIELDS = {
    "draw": "1", "start": "0", "length": str(MAX_SEARCH_RESULTS),
    "short_parcel_id": "", "altkey": "", "ownername": "",
    "streetnum": "", "streetdir": "", "streetname": "", "streetsuffix": "",
    "streetunit": "", "cityname": "", "zipcode": "", "section": "",
    "township": "", "range": "", "sublot": "", "block": "", "lot": "",
    "luc": "", "millage_group": "", "subdivision": "", "subdivision_search": "",
}


class VolusiaAdapter(BasePAOAdapter):

    def __init__(self, timeout: int = 30, headless: bool = True):
        super().__init__(timeout=timeout, headless=headless)
        self._opener = None

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_volusia_debug.log")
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
            try:
                self._raw("GET", SEARCH_PAGE)  # establish session cookies
            except Exception as e:
                self._log(f"session warmup failed: {e}")
            # the disclaimer-accept cookie unlocks the data on summary pages
            self._jar.set_cookie(http.cookiejar.Cookie(
                version=0, name="acceptedNewDisclaimer", value="true",
                port=None, port_specified=False, domain="vcpa.vcgov.org",
                domain_specified=True, domain_initial_dot=False, path="/",
                path_specified=True, secure=False, expires=None, discard=False,
                comment=None, comment_url=None, rest={}, rfc2109=False))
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

    # ── search ────────────────────────────────────────────────────────── #

    def _post_search(self, overrides: dict) -> list[dict]:
        self._get_opener()
        fields = dict(_BASE_FIELDS)
        for k, v in overrides.items():
            v = (v or "").strip()
            if not v:
                continue
            if k not in _NO_WILDCARD and not v.endswith(("*", "!")):
                v = v + "*"
            fields[k] = v
        body = urllib.parse.urlencode(fields).encode()
        self._log(f"search {overrides}")
        try:
            raw = self._raw("POST", SEARCH_API, body, {
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "X-Requested-With": "XMLHttpRequest"})
        except Exception as e:
            self._log(f"search error: {e}")
            return []
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            self._log("search: non-JSON response")
            return []
        rows = parse_search_results(data, cap=MAX_SEARCH_RESULTS)
        self._log(f"search -> {len(rows)} rows")
        return rows

    def _fetch_summary(self, altkey: str) -> str:
        self._get_opener()
        return self._raw("GET", f"{BASE_URL}/parcel/summary/?altkey={altkey}")

    def _record_from_altkey(self, altkey: str) -> PropertyRecord:
        html = self._fetch_summary(altkey)
        rec = parse_volusia_record(
            html, source_url=f"{BASE_URL}/parcel/summary/?altkey={altkey}")
        self._log(f"parsed altkey={altkey}: owner={rec.owner_name!r} "
                  f"bldgs={rec.num_buildings} sales={len(rec.sales_history)}")
        return rec

    def _records_from_rows(self, rows: list[dict]) -> list[PropertyRecord]:
        out: list[PropertyRecord] = []
        for r in rows:
            ak = r.get("altkey", "")
            if ak:
                out.append(self._record_from_altkey(ak))
        return out

    # ── BasePAOAdapter API ────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        pid = (parcel_id or "").strip()
        if not pid:
            raise ValueError("Volusia: empty parcel id")
        digits = "".join(ch for ch in pid if ch.isdigit())
        # short altkey (≤ 8 digits) → fetch summary directly
        if digits and len(digits) <= 8 and digits == pid:
            rec = self._record_from_altkey(digits)
            if rec.owner_name or rec.buildings or rec.sales_history:
                return rec
        # otherwise treat as parcel id and search
        rows = self._post_search({"short_parcel_id": pid})
        if not rows:
            rows = self._post_search({"altkey": pid})
        if not rows:
            raise ValueError(f"Volusia: no match for parcel {parcel_id!r}")
        return self._record_from_altkey(rows[0]["altkey"])

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if not name:
            return []
        # Volusia stores owners "LAST FIRST"; accept "Last, First" too
        q = name.replace(",", " ")
        q = " ".join(q.split())
        return self._records_from_rows(self._post_search({"ownername": q}))

    def search_by_address(
        self,
        street_number: str = "",
        street_name: str = "",
        street_type: str = "",
        city: str = "",
        unit: str = "",
        zip_code: str = "",
    ) -> list[PropertyRecord]:
        ov: dict[str, str] = {}
        if street_number:
            ov["streetnum"] = street_number
        if street_name:
            ov["streetname"] = street_name
        if unit:
            ov["streetunit"] = unit
        if zip_code:
            ov["zipcode"] = zip_code
        if not ov:
            return []
        return self._records_from_rows(self._post_search(ov))
