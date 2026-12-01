"""
Hernando County adapter (services2.arcgis.com) — plain-HTTP ArcGIS JSON.

Protocol (verified live June 2026)
----------------------------------
The county publishes its CAMA roll through a public AGOL org
(``x5zvhhxfUuRDntRe`` on services2.arcgis.com). No token, no browser, no bot
gate. Do NOT scrape the Blazor HTML site. Query with ``f=json``.

  ESRI_PropSearch/FeatureServer/6   Parcels — owner/situs/mailing + STRUCT1_*
      (year/living) + CER_STRU_SQFT (gross) + value fields
      (CER_JUST_VALUE / CER_LAND_VALUE / CER_BLDG_VALUE / CER_FEAT_VALUE /
      CER_ASSESSED_CNTY / CER_TAXABLE_CNTY).  LAND + BLDG + FEAT = JUST.
  ESRI_PropSearch/FeatureServer/31  BLDG_CHARACTERISTICS  ALT_KEY=<key>
  ESRI_PropSearch/FeatureServer/11  SALES_POST_2002   } union by PARCEL_KEY
  ESRI_PropSearch/FeatureServer/10  SALES_1965_2002   }
  ESRI_PropSearch/FeatureServer/32  FEATURE_POST_1997 ALT_KEY=<key>

Search : {layer 6}/query?where=<sql>&outFields=*&returnGeometry=false&f=json
         owner   → where OWNER_NAME LIKE 'SMITH%'
         address → where SITUS_ADDRESS LIKE '%6385 SPRING HILL%'
         parcel  → where PARCEL_NUMBER='R32 ...'  OR  PARCEL_KEY=<int>

ids: ``PARCEL_KEY`` (int) is the join key; ``PARCEL_NUMBER`` is the dashed/spaced
strap.  get_by_parcel accepts either.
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
from .hernando_parser import parse_hernando_record

ORG = "https://services2.arcgis.com/x5zvhhxfUuRDntRe/arcgis/rest/services"
ESRI = ORG + "/ESRI_PropSearch/FeatureServer"
PARCELS = ESRI + "/6/query"          # owner/situs/mailing + values
BLDG = ESRI + "/31/query"            # BLDG_CHARACTERISTICS
SALES_NEW = ESRI + "/11/query"       # SALES_POST_2002
SALES_OLD = ESRI + "/10/query"       # SALES_1965_2002
FEATURES = ESRI + "/32/query"        # FEATURE_POST_1997
MAX_SEARCH_RESULTS = 12


class HernandoAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_hernando_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    def _query(self, layer: str, where: str, out: str = "*") -> list[dict]:
        params = {"where": where, "outFields": out,
                  "returnGeometry": "false", "f": "json"}
        url = layer + "?" + urllib.parse.urlencode(params)
        try:
            data = json.loads(self._http_get(url))
        except Exception as e:
            self._log(f"query {where!r} error: {e}")
            return []
        if isinstance(data, dict) and data.get("error"):
            self._log(f"query {where!r} arcgis-error: {data['error']}")
            return []
        return [f.get("attributes", {})
                for f in (data.get("features") or [])]

    @staticmethod
    def _esc(s: str) -> str:
        return (s or "").replace("'", "''")

    # ── per-record assembly ────────────────────────────────────────────── #

    def _record_by_key(self, parcel_key: str) -> PropertyRecord | None:
        rows = self._query(PARCELS, f"PARCEL_KEY={self._esc(parcel_key)}")
        if not rows:
            return None
        parcel = rows[0]
        key = str(parcel.get("PARCEL_KEY") or parcel_key).strip()

        bldg_rows = self._query(BLDG, f"ALT_KEY={self._esc(key)}")
        bldg = bldg_rows[0] if bldg_rows else {}

        sales = (self._query(SALES_NEW, f"PARCEL_KEY={self._esc(key)}")
                 + self._query(SALES_OLD, f"PARCEL_KEY={self._esc(key)}"))
        feats = self._query(FEATURES, f"ALT_KEY={self._esc(key)}")

        rec = parse_hernando_record(
            parcel, bldg, sales, feats,
            source_url=PARCELS + f"?where=PARCEL_KEY={key}")
        self._log(
            f"parsed key={key}: owner={rec.owner_name!r} "
            f"use={rec.property_use_desc!r} just={rec.values.just_value_certified} "
            f"beds={rec.buildings[0].bedrooms if rec.buildings else '-'} "
            f"sales={len(rec.sales_history)}")
        return rec

    def _records(self, keys: list[str]) -> list[PropertyRecord]:
        out: list[PropertyRecord] = []
        seen: set = set()
        for key in keys:
            if not key or key in seen:
                continue
            seen.add(key)
            rec = self._record_by_key(key)
            if rec is not None:
                out.append(rec)
            if len(out) >= MAX_SEARCH_RESULTS:
                break
        return out

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        pid = (parcel_id or "").strip()
        if not pid:
            raise ValueError("Hernando: empty parcel id")

        # A bare integer (no spaces/letters) is a PARCEL_KEY; otherwise the
        # dashed/spaced PARCEL_NUMBER strap.
        if re.fullmatch(r"\d+", pid):
            rec = self._record_by_key(pid)
        else:
            rows = self._query(PARCELS,
                               f"PARCEL_NUMBER='{self._esc(pid.upper())}'",
                               out="PARCEL_KEY")
            key = str(rows[0].get("PARCEL_KEY")).strip() if rows else ""
            rec = self._record_by_key(key) if key else None

        if rec is None:
            raise ValueError(f"Hernando: no match for parcel {parcel_id!r}")
        return rec

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if len(name) < 2:
            return []
        rows = self._query(PARCELS,
                           f"OWNER_NAME LIKE '{self._esc(name.upper())}%'",
                           out="PARCEL_KEY")
        keys = [str(r.get("PARCEL_KEY")).strip()
                for r in rows if r.get("PARCEL_KEY") is not None]
        return self._records(keys)

    def search_by_address(
        self,
        street_number: str = "",
        street_name: str = "",
        street_type: str = "",
        city: str = "",
        unit: str = "",
        zip_code: str = "",
    ) -> list[PropertyRecord]:
        term = " ".join(x for x in (street_number, street_name, street_type) if x).strip()
        if not term:
            return []
        rows = self._query(PARCELS,
                           f"SITUS_ADDRESS LIKE '%{self._esc(term.upper())}%'",
                           out="PARCEL_KEY")
        keys = [str(r.get("PARCEL_KEY")).strip()
                for r in rows if r.get("PARCEL_KEY") is not None]
        return self._records(keys)
