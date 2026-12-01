"""
Broward County adapter (web.bcpa.net) — plain-HTTP page-method JSON.

Protocol (verified live June 2026)
----------------------------------
AngularJS front end, but the data is an ASP.NET page-method JSON API on
search.aspx. POST with Content-Type application/json (body is a JSON string);
responses are wrapped in {"d":{...k__BackingField}}. No bot gate/ViewState/cookie.

  BASE: https://web.bcpa.net/BcpaClient/search.aspx

Search : POST {BASE}/GetData  body {value, cities:"", orderBy:"NAME",
         pageNumber:"1", pageCount:"50", arrayOfValues:"", selectedFromList:
         "false", totalCount:"Y"} → d.resultListk__BackingField[{folioNumber,
         ownerName1/2, siteAddress1/2}]. Single-box (owner or address).
Detail : POST {BASE}/getParcelInformation body {folioNumber, taxyear:"2025",
         action:"CURRENT", use:""} → d.parcelInfok__BackingField[0].

ids: folioNumber (12 digits, e.g. 484125211340).
"""
from __future__ import annotations

import json
import os
import re
import ssl
import tempfile
import time as _time
import urllib.request

from ..models.property import PropertyRecord
from .base import BasePAOAdapter
from .broward_parser import parse_broward_record

BASE = "https://web.bcpa.net/BcpaClient/search.aspx"
MAX_SEARCH_RESULTS = 12


class BrowardAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_broward_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    def _post(self, endpoint: str, payload: dict):
        body = json.dumps(payload).encode()
        headers = dict(self._default_headers())
        headers.update({
            "Content-Type": "application/json; charset=UTF-8",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": "https://web.bcpa.net/bcpaclient/"})
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        req = urllib.request.Request(BASE + endpoint, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as r:
            data = json.loads(r.read().decode("utf-8", errors="replace"))
        d = data.get("d", data)
        if isinstance(d, str):
            d = json.loads(d)
        return d

    def _record(self, folio: str) -> PropertyRecord | None:
        try:
            d = self._post("/getParcelInformation",
                           {"folioNumber": folio, "taxyear": "2025",
                            "action": "CURRENT", "use": ""})
        except Exception as e:
            self._log(f"detail {folio} error: {e}")
            return None
        pi = (d.get("parcelInfok__BackingField") or [{}])
        pi = pi[0] if pi else {}
        if not pi.get("folioNumber"):
            return None
        rec = parse_broward_record(pi, source_url=f"https://web.bcpa.net/bcpaclient/#/record-search/{folio}")
        self._log(f"parsed folio={folio}: owner={rec.owner_name!r} bldgs={rec.num_buildings} "
                  f"sales={len(rec.sales_history)}")
        return rec

    def _search(self, value: str) -> list[PropertyRecord]:
        try:
            d = self._post("/GetData", {
                "value": value, "cities": "", "orderBy": "NAME",
                "pageNumber": "1", "pageCount": str(MAX_SEARCH_RESULTS),
                "arrayOfValues": "", "selectedFromList": "false", "totalCount": "Y"})
        except Exception as e:
            self._log(f"search {value!r} error: {e}")
            return []
        rows = d.get("resultListk__BackingField") or []
        out: list[PropertyRecord] = []
        seen: set = set()
        for r in rows:
            folio = (r.get("folioNumber") or "").strip()
            if not folio or folio in seen:
                continue
            seen.add(folio)
            rec = self._record(folio)
            if rec is not None:
                out.append(rec)
            if len(out) >= MAX_SEARCH_RESULTS:
                break
        self._log(f"search {value!r} -> {len(out)} records")
        return out

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        folio = re.sub(r"\D", "", parcel_id or "")
        if not folio:
            raise ValueError("Broward: empty parcel id")
        rec = self._record(folio)
        if rec is None:
            raise ValueError(f"Broward: no match for parcel {parcel_id!r}")
        return rec

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if len(name) < 2:
            return []
        return self._search(name)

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
        return self._search(addr)
