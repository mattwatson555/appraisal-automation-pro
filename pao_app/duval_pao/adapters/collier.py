"""
Collier County adapter (Naples) — official Collier County public GIS, plain HTTP.

Why GIS and not the appraiser site: collierappraiser.com gates its Real Property
search behind an explicit anti-automation check (Main_Search/Security/blocked.html);
its CAMA data is deliberately not scrapeable and we do not bypass that. The
**Collier County** government GIS, however, publishes a public parcels layer with
owner + site address + acres, which is what this adapter uses. Values, building
characteristics and sales are therefore left empty and come from Zillow — Collier
is the project's thinnest county by design (see collier_parser).

Endpoints (ArcGIS FeatureServer, services2.arcgis.com/SlIq32SqARUHIhSx):
  parcels : Parcel/FeatureServer/2  — ParcelId, Folio, OwnerLine1, SiteCity,
            SiteZipCode, SiteStreetAddress
  acres   : Parcels/FeatureServer/42 — FOLIO -> TOTALACRES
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
from .collier_parser import build_collier_record

ORG = "https://services2.arcgis.com/SlIq32SqARUHIhSx/arcgis/rest/services"
PARCELS = f"{ORG}/Parcel/FeatureServer/2/query"
ACRES = f"{ORG}/Parcels/FeatureServer/42/query"
MAX_SEARCH_RESULTS = 12


def _sql(s: str) -> str:
    return (s or "").replace("'", "''")


class CollierAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            with open(os.path.join(tempfile.gettempdir(), "aap_collier_debug.log"),
                      "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    def _ctx(self):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

    def _query(self, url: str, where: str, fields: str = "*", cnt: int = 1) -> list[dict]:
        params = {"where": where, "outFields": fields, "resultRecordCount": cnt,
                  "returnGeometry": "false", "f": "json"}
        full = f"{url}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(full, headers=dict(self._default_headers()))
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx()) as r:
                data = json.loads(r.read().decode("utf-8", errors="replace"))
            return [f.get("attributes", {}) for f in (data.get("features") or [])]
        except Exception as e:
            self._log(f"query failed ({where!r}): {e}")
            return []

    def _acres(self, folio: str) -> str:
        rows = self._query(ACRES, f"FOLIO='{_sql(folio)}'", "FOLIO,TOTALACRES")
        return _clean_num(rows[0].get("TOTALACRES")) if rows else ""

    def _build(self, attrs: dict) -> PropertyRecord:
        folio = str(attrs.get("Folio") or attrs.get("ParcelId") or "")
        rec = build_collier_record(attrs, acres=self._acres(folio),
                                   source_url=f"{PARCELS}?where=Folio='{folio}'")
        self._log(f"built folio={folio}: owner={rec.owner_name!r}")
        return rec

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        pid = re.sub(r"[^0-9A-Za-z]", "", (parcel_id or "").strip())
        if not pid:
            raise ValueError("Collier: empty parcel id")
        rows = self._query(PARCELS, f"Folio='{_sql(pid)}'")
        if not rows:
            rows = self._query(PARCELS, f"ParcelId={_sql(pid)}") if pid.isdigit() else []
        if not rows:
            raise ValueError(f"Collier: no match for parcel {parcel_id!r}")
        return self._build(rows[0])

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip().upper()
        if len(name) < 2:
            return []
        rows = self._query(PARCELS, f"UPPER(OwnerLine1) LIKE '%{_sql(name)}%'",
                           cnt=MAX_SEARCH_RESULTS)
        return [self._build(a) for a in rows]

    def search_by_address(
        self,
        street_number: str = "",
        street_name: str = "",
        street_type: str = "",
        city: str = "",
        unit: str = "",
        zip_code: str = "",
    ) -> list[PropertyRecord]:
        addr = " ".join(x for x in (street_number, street_name, street_type) if x).strip().upper()
        if not addr:
            return []
        rows = self._query(PARCELS, f"UPPER(SiteStreetAddress) LIKE '%{_sql(addr)}%'",
                           cnt=MAX_SEARCH_RESULTS)
        return [self._build(a) for a in rows]


def _clean_num(v) -> str:
    s = str(v if v is not None else "").strip()
    return s if re.match(r"^[\d.]+$", s) else ""
