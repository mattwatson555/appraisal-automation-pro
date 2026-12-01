"""
Miami-Dade County adapter (apps.miamidadepa.gov) — plain-HTTP JSON API.

Protocol (verified live June 2026)
----------------------------------
The PA site moved to apps.miamidadepa.gov; its PaServicesProxy JSON API on that
host has **no NetScaler bot gate** (the old www.miamidade.gov host did), so plain
``requests`` works — no Playwright needed.

  BASE: https://apps.miamidadepa.gov/PApublicServiceProxy/PaServicesProxy.ashx

Search : GET {BASE}?Operation=GetAddress&clientAppName=PropertySearch&
         myAddress={addr}&myUnit=&from=1&to=200 → {MinimumPropertyInfos:[{Strap,
         Owner1, SiteAddress, ...}], Total}. (Operation is **GetAddress**, NOT
         GetPropertySearchByAddress.)
Detail : GET {BASE}?Operation=GetPropertySearchByFolio&clientAppName=PropertySearch&
         folioNumber={13-digit folio} → the full record JSON.

ids: 13-digit folio; the strap display form is NN-NNNN-NNN-NNNN.
Owner search is not exposed via a simple param (GetOwner ignores the name), so
search_by_owner is intentionally left unsupported.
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
from .miamidade_parser import parse_miamidade_record

BASE = "https://apps.miamidadepa.gov/PApublicServiceProxy/PaServicesProxy.ashx"
MAX_SEARCH_RESULTS = 12


class MiamiDadeAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_miamidade_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    def _call(self, operation: str, **params) -> dict:
        q = {"Operation": operation, "clientAppName": "PropertySearch"}
        q.update(params)
        url = BASE + "?" + urllib.parse.urlencode(q)
        headers = dict(self._default_headers())
        headers["Accept"] = "application/json"
        headers["Referer"] = "https://apps.miamidadepa.gov/PropertySearch/"
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as r:
            return json.loads(r.read().decode("utf-8", errors="replace"))

    def _record(self, folio: str) -> PropertyRecord | None:
        try:
            d = self._call("GetPropertySearchByFolio", folioNumber=folio)
        except Exception as e:
            self._log(f"detail {folio} error: {e}")
            return None
        if not (d.get("PropertyInfo") or {}).get("FolioNumber"):
            return None
        rec = parse_miamidade_record(
            d, source_url=f"https://apps.miamidadepa.gov/PropertySearch/#/folio/{folio}")
        self._log(f"parsed folio={folio}: owner={rec.owner_name!r} bldgs={rec.num_buildings} "
                  f"sales={len(rec.sales_history)}")
        return rec

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        folio = re.sub(r"\D", "", parcel_id or "")
        if not folio:
            raise ValueError("Miami-Dade: empty parcel id")
        rec = self._record(folio)
        if rec is None:
            raise ValueError(f"Miami-Dade: no match for parcel {parcel_id!r}")
        return rec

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
        try:
            j = self._call("GetAddress", myAddress=addr, myUnit=unit or "",
                           **{"from": "1", "to": str(MAX_SEARCH_RESULTS)})
        except Exception as e:
            self._log(f"GetAddress {addr!r} error: {e}")
            return []
        rows = j.get("MinimumPropertyInfos") or []
        out: list[PropertyRecord] = []
        seen: set = set()
        for it in rows:
            folio = re.sub(r"\D", "", it.get("Strap") or "")
            if not folio or folio in seen:
                continue
            seen.add(folio)
            rec = self._record(folio)
            if rec is not None:
                out.append(rec)
            if len(out) >= MAX_SEARCH_RESULTS:
                break
        self._log(f"GetAddress {addr!r} -> {len(out)} records")
        return out

    # search_by_owner intentionally not overridden — the public API's GetOwner
    # does not honor an owner-name param, so owner search is unsupported.
