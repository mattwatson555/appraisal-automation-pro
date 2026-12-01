"""
Pinellas County adapter (pcpao.gov) — plain HTTP, no Playwright.

Protocol (verified live June 2026)
----------------------------------
Drupal site with a DataTables JSON quick-search; Cloudflare is passive (cold
``requests`` works). Pinellas does NOT publish bed/bath counts.

Search : POST {ROOT}/dal/quicksearch/searchProperty  (urlencoded; header
         X-Requested-With: XMLHttpRequest). Body MUST include both
         search_option AND searchsort = address|owner|parcel_number (else
         recordsTotal=0), plus input={q}, url={ROOT}, draw/start/length, and
         DataTables columns[0..2] scaffolding. Response JSON {data:[row,...]};
         each row's cells embed the detail link property-details?s={STRAP}.
Detail : GET {ROOT}/property-details?s={STRAP}  (17/18-digit STRAP) → HTML.

ids: STRAP is the pcpao key (reordered parcel digits). A dashed parcel number is
resolved to its STRAP via a parcel_number search.
"""
from __future__ import annotations

import json
import os
import re
import ssl
import tempfile
import time as _time
import urllib.parse
import urllib.request

from ..models.property import PropertyRecord
from .base import BasePAOAdapter
from .pinellas_parser import extract_result_straps, parse_pinellas_record

ROOT = "https://www.pcpao.gov"
SEARCH_URL = f"{ROOT}/dal/quicksearch/searchProperty"
MAX_SEARCH_RESULTS = 12


class PinellasAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_pinellas_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    def _ctx(self):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

    def _post_search(self, mode: str, query: str) -> list[str]:
        body = {
            "input": query, "search_option": mode, "searchsort": mode,
            "url": ROOT, "draw": "1", "start": "0", "length": str(MAX_SEARCH_RESULTS),
            "search[value]": "", "search[regex]": "false",
            "order[0][column]": "0", "order[0][dir]": "asc",
        }
        for i in range(3):
            body[f"columns[{i}][data]"] = ""
            body[f"columns[{i}][searchable]"] = "true"
            body[f"columns[{i}][orderable]"] = "true"
            body[f"columns[{i}][search][value]"] = ""
            body[f"columns[{i}][search][regex]"] = "false"
        data = urllib.parse.urlencode(body).encode()
        headers = dict(self._default_headers())
        headers.update({
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "X-Requested-With": "XMLHttpRequest", "Origin": ROOT, "Referer": ROOT,
            "Accept": "application/json, text/javascript, */*; q=0.01"})
        req = urllib.request.Request(SEARCH_URL, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx()) as r:
                payload = json.loads(r.read().decode("utf-8", errors="replace"))
        except Exception as e:
            self._log(f"search {mode}={query!r} error: {e}")
            return []
        rows = payload.get("data") or []
        straps = extract_result_straps(rows, cap=MAX_SEARCH_RESULTS)
        self._log(f"search {mode}={query!r} -> {len(straps)} straps")
        return straps

    def _fetch_detail(self, strap: str) -> str:
        url = f"{ROOT}/property-details?s={urllib.parse.quote(strap)}"
        headers = dict(self._default_headers())
        headers["Referer"] = ROOT
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx()) as r:
            return r.read().decode("utf-8", errors="replace")

    def _record(self, strap: str) -> PropertyRecord:
        html = self._fetch_detail(strap)
        url = f"{ROOT}/property-details?s={strap}"
        rec = parse_pinellas_record(html, strap=strap, source_url=url)
        self._log(f"parsed strap={strap}: parcel={rec.re_number!r} "
                  f"owner={rec.owner_name!r} bldgs={rec.num_buildings} "
                  f"sales={len(rec.sales_history)}")
        return rec

    def _records(self, straps: list[str]) -> list[PropertyRecord]:
        return [self._record(s) for s in straps]

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        pid = (parcel_id or "").strip()
        digits = re.sub(r"\D", "", pid)
        # a bare 17/18-digit STRAP (no dashes) → fetch the detail directly
        if pid == digits and 16 <= len(digits) <= 18:
            rec = self._record(digits)
            if rec.re_number or rec.site_address:
                return rec
        straps = self._post_search("parcel_number", pid)
        if not straps:
            raise ValueError(f"Pinellas: no match for parcel {parcel_id!r}")
        return self._record(straps[0])

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if len(name) < 2:
            return []
        return self._records(self._post_search("owner", name))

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
        return self._records(self._post_search("address", addr))
