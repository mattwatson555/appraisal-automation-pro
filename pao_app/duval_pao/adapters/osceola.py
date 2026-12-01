"""
Osceola County adapter (property-appraiser.org) — plain-HTTP OData JSON.

Protocol (verified live June 2026)
----------------------------------
Open OData v4 JSON API. No auth/cookie/token/ViewState; reCAPTCHA guards only
the feedback form, not search.

  BASE: https://search.property-appraiser.org/api/v1/

Search : GET ParcelMarket?$filter=indexof(Owners,'{NAME}') gt -1    (owner)
         GET ParcelMarket?$filter=startswith(Situs,'{ADDR}')        (address)
         GET ParcelMarket?$filter=strap eq '{strap}'                (parcel)
         → {"value":[{strap, dsp_strap, Owners, Situs, ...}]}.
Detail : fan out by trimmed strap — ParcelMarket / Bld / struct_el / sales /
         xfob / Lnd_c (each $filter=strap eq '{strap}'; Bld/struct_el use the
         capitalised field 'Strap').

ids: strap (18-char alnum, e.g. 0125285099000I0200); display form is dashed
(01-25-28-5099-000I-0200).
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
from .osceola_parser import parse_osceola_record

BASE = "https://search.property-appraiser.org/api/v1/"
MAX_SEARCH_RESULTS = 8


class OsceolaAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_osceola_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    def _odata(self, entity: str, flt: str, extra: str = "") -> list:
        url = f"{BASE}{entity}?$filter={urllib.parse.quote(flt)}{extra}"
        headers = dict(self._default_headers())
        headers["Accept"] = "application/json"
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as r:
                data = json.loads(r.read().decode("utf-8", errors="replace"))
        except Exception as e:
            self._log(f"odata {entity} {flt!r} error: {e}")
            return []
        if isinstance(data, dict):
            return data.get("value", [])
        return data if isinstance(data, list) else []

    @staticmethod
    def _esc(s: str) -> str:
        return (s or "").replace("'", "''")

    def _record(self, strap: str) -> PropertyRecord | None:
        st = self._esc(strap)
        data = {
            "ParcelMarket": self._odata("ParcelMarket", f"strap eq '{st}'"),
            "Bld": self._odata("Bld", f"Strap eq '{st}'"),
            "struct_el": self._odata("struct_el", f"strap eq '{st}'"),
            "sales": self._odata("sales", f"strap eq '{st}'", "&$orderby=dos desc"),
            "xfob": self._odata("xfob", f"strap eq '{st}'"),
            "Lnd_c": self._odata("Lnd_c", f"strap eq '{st}'"),
        }
        if not data["ParcelMarket"]:
            return None
        rec = parse_osceola_record(
            data, source_url=f"https://www.property-appraiser.org/Search/ParcelInfo?strap={strap}")
        self._log(f"parsed strap={strap}: owner={rec.owner_name!r} "
                  f"bldgs={rec.num_buildings} sales={len(rec.sales_history)}")
        return rec

    def _records_from_market(self, rows: list) -> list[PropertyRecord]:
        out: list[PropertyRecord] = []
        seen: set = set()
        for r in rows:
            strap = (r.get("strap") or "").strip()
            if not strap or strap in seen:
                continue
            seen.add(strap)
            rec = self._record(strap)
            if rec is not None:
                out.append(rec)
            if len(out) >= MAX_SEARCH_RESULTS:
                break
        return out

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        strap = re.sub(r"[^0-9A-Za-z]", "", parcel_id or "")
        if not strap:
            raise ValueError("Osceola: empty parcel id")
        rec = self._record(strap)
        if rec is None:
            raise ValueError(f"Osceola: no match for parcel {parcel_id!r}")
        return rec

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip().upper()
        if len(name) < 2:
            return []
        rows = self._odata("ParcelMarket",
                           f"indexof(Owners,'{self._esc(name)}') gt -1",
                           f"&$select=strap&$top={MAX_SEARCH_RESULTS}")
        return self._records_from_market(rows)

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
        rows = self._odata("ParcelMarket",
                           f"startswith(Situs,'{self._esc(addr)}')",
                           f"&$select=strap&$top={MAX_SEARCH_RESULTS}")
        return self._records_from_market(rows)
