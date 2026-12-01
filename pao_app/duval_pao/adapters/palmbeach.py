"""
Palm Beach County adapter (pbcpao.gov / PAPA) — plain HTTP, no Playwright.

Protocol (verified live June 2026)
----------------------------------
ASP.NET MVC PAPA site. No bot gate, no ViewState, no cookies.

Search : POST {ROOT}/AutoComplete/SearchAutoComplete  (urlencoded)
         body  propertyType=RE&searchText={term}   (min 3 chars).
         **propertyType MUST be RE** ("REAL" silently returns tangible/TPP junk).
         → JSON [{"text":"<addr/owner>, <city>", "pcn":"P:<17-digit PCN>"}].
         Strip the leading "P:" → 17-digit Parcel Control Number.
Detail : GET {ROOT}/Property/Details?parcelId={17-digit PCN}  → full HTML.

ids: PCN (Parcel Control Number); accepted dashed (08-43-45-29-03-002-0180) or
undashed (the detail param wants the 17 digits).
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
from .palmbeach_parser import extract_pcn, parse_palmbeach_record

ROOT = "https://pbcpao.gov"
SEARCH_URL = f"{ROOT}/AutoComplete/SearchAutoComplete"
MAX_SEARCH_RESULTS = 12


class PalmBeachAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_palmbeach_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    def _ctx(self):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

    def _autocomplete(self, term: str) -> list[tuple[str, str]]:
        body = urllib.parse.urlencode({"propertyType": "RE", "searchText": term}).encode()
        headers = dict(self._default_headers())
        headers.update({
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "X-Requested-With": "XMLHttpRequest", "Referer": ROOT + "/",
            "Accept": "application/json, text/javascript, */*; q=0.01"})
        req = urllib.request.Request(SEARCH_URL, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx()) as r:
                data = json.loads(r.read().decode("utf-8", errors="replace"))
        except Exception as e:
            self._log(f"autocomplete {term!r} error: {e}")
            return []
        pairs = extract_pcn(data)
        self._log(f"autocomplete {term!r} -> {len(pairs)} hits")
        return pairs[:MAX_SEARCH_RESULTS]

    def _record(self, pcn: str) -> PropertyRecord:
        url = f"{ROOT}/Property/Details?parcelId={urllib.parse.quote(pcn)}"
        headers = dict(self._default_headers())
        headers["Referer"] = ROOT + "/"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx()) as r:
            html = r.read().decode("utf-8", errors="replace")
        rec = parse_palmbeach_record(html, pcn=pcn, source_url=url)
        self._log(f"parsed pcn={pcn}: owner={rec.owner_name!r} bldgs={rec.num_buildings} "
                  f"beds={rec.buildings[0].bedrooms if rec.buildings else '-'} "
                  f"sales={len(rec.sales_history)}")
        return rec

    def _records(self, pairs: list[tuple[str, str]]) -> list[PropertyRecord]:
        out: list[PropertyRecord] = []
        seen: set = set()
        for pcn, _ in pairs:
            if pcn in seen:
                continue
            seen.add(pcn)
            try:
                out.append(self._record(pcn))
            except Exception as e:
                self._log(f"record {pcn} failed: {e}")
        return out

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        pcn = re.sub(r"\D", "", parcel_id or "")
        if not pcn:
            raise ValueError("Palm Beach: empty parcel id")
        return self._record(pcn)

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if len(name) < 3:
            return []
        return self._records(self._autocomplete(name))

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
        if len(addr) < 3:
            return []
        return self._records(self._autocomplete(addr))
