"""
Lee County adapter (leepa.org) — plain HTTP, no Playwright.

THIN county: no bedrooms/bathrooms/exterior-wall/roof, sale price without a
reliable date. Parsed from the static NAL field block (see lee_parser).

Protocol (verified live June 2026)
----------------------------------
Search : POST {ROOT}/Search/PropertySearch.aspx (Infragistics WebForms). Scrape
         __VIEWSTATE/__VIEWSTATEGENERATOR + the WebTab clientState, then POST
         with __EVENTTARGET = ...$tmpl0$SubmitPropertySearch (REQUIRED to fire
         the postback), SearchSouceGroup = SiteRadioButton | OwnerRadioButton,
         and AddressTextBox / OwnerNameTextBox. Results grid links
         Display/DisplayParcel.aspx?FolioID=N.
Detail : GET {ROOT}/Display/DisplayParcel.aspx?FolioID=N → HTML with the static
         NAL field block.

ids: FolioID (integer internal key); the public strap is e.g.
19-44-24-C4-00737.0320 → resolve via a strap search.
"""
from __future__ import annotations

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
from .lee_parser import extract_result_folios, parse_lee_record

ROOT = "https://www.leepa.org"
SEARCH_PAGE = f"{ROOT}/Search/PropertySearch.aspx"
_T = "ctl00$BodyContentPlaceHolder$WebTab1$tmpl0$"
MAX_SEARCH_RESULTS = 12


class LeeAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_lee_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    def _ctx(self):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

    def _get(self, url: str) -> str:
        headers = dict(self._default_headers())
        headers["Referer"] = SEARCH_PAGE
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx()) as r:
            return r.read().decode("utf-8", errors="replace")

    def _record(self, folio: str) -> PropertyRecord:
        url = f"{ROOT}/Display/DisplayParcel.aspx?FolioID={urllib.parse.quote(folio)}"
        html = self._get(url)
        rec = parse_lee_record(html, folio=folio, source_url=url)
        self._log(f"parsed folio={folio}: owner={rec.owner_name!r} parcel={rec.re_number!r}")
        return rec

    def _search(self, field: str, value: str, radio: str) -> list[PropertyRecord]:
        try:
            page = self._get(SEARCH_PAGE)
        except Exception as e:
            self._log(f"search page failed: {e}")
            return []
        soup = BeautifulSoup(page, "html.parser")
        f = {}
        for inp in soup.find_all("input"):
            n = inp.get("name")
            if n and (n.startswith("__") or "clientState" in n):
                f[n] = inp.get("value", "")
        f["__EVENTTARGET"] = _T + "SubmitPropertySearch"
        f["__EVENTARGUMENT"] = ""
        f[_T + "SearchSouceGroup"] = radio
        f[_T + field] = value
        body = urllib.parse.urlencode(f).encode()
        headers = dict(self._default_headers())
        headers.update({"Content-Type": "application/x-www-form-urlencoded",
                        "Referer": SEARCH_PAGE})
        req = urllib.request.Request(SEARCH_PAGE, data=body, headers=headers, method="POST")
        self._log(f"search {field}={value!r}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx()) as r:
                html = r.read().decode("utf-8", errors="replace")
        except Exception as e:
            self._log(f"search error: {e}")
            return []
        folios = extract_result_folios(html, cap=MAX_SEARCH_RESULTS)
        self._log(f"search -> {len(folios)} folios")
        out: list[PropertyRecord] = []
        for fo in folios:
            try:
                out.append(self._record(fo))
            except Exception as e:
                self._log(f"record {fo} failed: {e}")
        return out

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        pid = (parcel_id or "").strip()
        if not pid:
            raise ValueError("Lee: empty parcel id")
        if pid.isdigit():                          # FolioID → fetch directly
            return self._record(pid)
        recs = self._search("STRAPTextBox", pid, "STRAPRadioButton")
        if not recs:
            raise ValueError(f"Lee: no match for parcel {parcel_id!r}")
        return recs[0]

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if len(name) < 2:
            return []
        return self._search("OwnerNameTextBox", name, "OwnerRadioButton")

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
        return self._search("AddressTextBox", addr, "SiteRadioButton")
