"""
Hillsborough County adapter (gis.hcpafl.org) — plain-HTTP JSON API.

Protocol (verified live June 2026)
----------------------------------
The HCPA property-search SPA is backed by a public JSON web service
(``CommonServices``). No bot gate, no cookies, no ViewState — cold ``requests``
GETs return JSON directly.

Search : GET {BASE}BasicSearch?owner=|address=|folio=|pin=&pagesize=N&page=1
         → JSON array of rows {pin, folio, displayFolio, owner, address,
           landUse, ...}. owner search is the most reliable; ``pin`` is the
           detail key.
Detail : GET {BASE}ParcelData?pin={PIN}  (MUST be the full pin, not the folio)
         → JSON record (owner, siteAddress, mailingAddress, landUse, buildings[]
           with beds/baths/year/SF + constructionInfo[], valueSummary[],
           landLines[], salesHistory[], extraFeatures[]).

BASE = https://gis.hcpafl.org/CommonServices/property/search/
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time as _time
import urllib.parse

from ..models.property import PropertyRecord
from .base import BasePAOAdapter
from .hillsborough_parser import parse_hillsborough_record

BASE = "https://gis.hcpafl.org/CommonServices/property/search/"
MAX_SEARCH_RESULTS = 12


class HillsboroughAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_hillsborough_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    def _get_json(self, endpoint: str, params: dict):
        url = BASE + endpoint + "?" + urllib.parse.urlencode(params)
        raw = self._http_get(url)
        return json.loads(raw)

    def _basic_search(self, params: dict) -> list[dict]:
        q = {"pagesize": str(MAX_SEARCH_RESULTS), "page": "1"}
        q.update(params)
        try:
            data = self._get_json("BasicSearch", q)
        except Exception as e:
            self._log(f"search {params} error: {e}")
            return []
        rows = data if isinstance(data, list) else []
        self._log(f"search {params} -> {len(rows)} rows")
        return rows[:MAX_SEARCH_RESULTS]

    def _record_from_row(self, row: dict) -> PropertyRecord | None:
        pin = (row.get("pin") or "").strip()
        if not pin:
            return None
        try:
            data = self._get_json("ParcelData", {"pin": pin})
        except Exception as e:
            self._log(f"ParcelData pin={pin} error: {e}")
            return None
        folio = (row.get("displayFolio") or row.get("folio") or "").strip()
        rec = parse_hillsborough_record(
            data, folio=folio,
            source_url=BASE + "ParcelData?pin=" + urllib.parse.quote(pin))
        self._log(f"parsed pin={pin} folio={folio!r} owner={rec.owner_name!r} "
                  f"bldgs={rec.num_buildings} sales={len(rec.sales_history)}")
        return rec

    def _records(self, rows: list[dict]) -> list[PropertyRecord]:
        out: list[PropertyRecord] = []
        for r in rows:
            rec = self._record_from_row(r)
            if rec is not None:
                out.append(rec)
        return out

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        pid = (parcel_id or "").strip()
        if not pid:
            raise ValueError("Hillsborough: empty parcel id")
        digits = re.sub(r"\D", "", pid)
        # Resolve to a pin via search: a 10-digit run is a folio; a long token
        # with a trailing letter (or dashes) is a pin/displayPin.
        if pid == digits and len(digits) == 10:
            rows = self._basic_search({"folio": digits})
        elif re.fullmatch(r"[0-9A-Za-z]{18,}", pid):
            rows = self._basic_search({"pin": pid})
        else:
            rows = self._basic_search({"pin": pid.replace("-", "").replace(".", "")})
            if not rows:
                rows = self._basic_search({"folio": digits})
        if not rows:
            raise ValueError(f"Hillsborough: no match for parcel {parcel_id!r}")
        rec = self._record_from_row(rows[0])
        if rec is None:
            raise ValueError(f"Hillsborough: could not load parcel {parcel_id!r}")
        return rec

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if len(name) < 2:
            return []
        return self._records(self._basic_search({"owner": name}))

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
        return self._records(self._basic_search({"address": addr}))
