"""
Highlands County adapter (hcpao.org) — plain HTTP, no Playwright.

Protocol (verified live June 2026)
----------------------------------
ASP.NET MVC, server-rendered HTML. No bot gate / JS / ViewState / cookies.

Search : POST {ROOT}/Search  (urlencoded)
           owner   : SearchMode=RealEstate-OwnerName & RealEstateOwnerName={name}
           address : SearchMode=RealEstate-Address & RealEstateStreetName={street}
                     (& optional RealEstateStreetNumber) & PageIndex=0
           parcel  : SearchMode=RealEstate-ParcelId & RealEstateParcelId={id}
         → HTML results table; rows link /Search/Parcel/{ParcelID}.
Detail : GET {ROOT}/Search/Parcel/{ParcelID} → HTML (~30 KB).

ids: ParcelID = dense 19-char no-dash form WITH a trailing class letter
(e.g. 29343207000300270S). The dashed display (S-32-34-29-070-0030-0270) is NOT
the URL key — resolve a dashed/partial id via a parcel search.
"""
from __future__ import annotations

import os
import re
import ssl
import tempfile
import time as _time
import urllib.parse
import urllib.request

from ..models.property import PropertyRecord
from .base import BasePAOAdapter
from .highlands_parser import extract_result_parcels, parse_highlands_record

ROOT = "https://www.hcpao.org"
MAX_SEARCH_RESULTS = 12


class HighlandsAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_highlands_debug.log")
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
        headers["Referer"] = ROOT + "/Search"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx()) as r:
            return r.read().decode("utf-8", errors="replace")

    def _post_search(self, fields: dict) -> list[str]:
        body = urllib.parse.urlencode({"PageIndex": "0", **fields}).encode()
        headers = dict(self._default_headers())
        headers.update({"Content-Type": "application/x-www-form-urlencoded",
                        "Referer": ROOT + "/Search"})
        req = urllib.request.Request(ROOT + "/Search", data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx()) as r:
                html = r.read().decode("utf-8", errors="replace")
        except Exception as e:
            self._log(f"search {fields} error: {e}")
            return []
        parcels = extract_result_parcels(html, cap=MAX_SEARCH_RESULTS)
        self._log(f"search {fields} -> {len(parcels)} parcels")
        return parcels

    def _record(self, parcel: str) -> PropertyRecord:
        url = f"{ROOT}/Search/Parcel/{urllib.parse.quote(parcel)}"
        html = self._get(url)
        rec = parse_highlands_record(html, parcel_id=parcel, source_url=url)
        self._log(f"parsed {parcel}: owner={rec.owner_name!r} bldgs={rec.num_buildings} "
                  f"sales={len(rec.sales_history)}")
        return rec

    def _records(self, parcels: list[str]) -> list[PropertyRecord]:
        out: list[PropertyRecord] = []
        for p in parcels:
            try:
                out.append(self._record(p))
            except Exception as e:
                self._log(f"record {p} failed: {e}")
        return out

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        pid = (parcel_id or "").strip()
        if not pid:
            raise ValueError("Highlands: empty parcel id")
        dense = re.sub(r"[^0-9A-Za-z]", "", pid)
        # dense 18-19 char form with no dashes in the input → fetch directly
        if "-" not in pid and len(dense) >= 16:
            try:
                rec = self._record(dense)
                if rec.owner_name or rec.site_address:
                    return rec
            except Exception:
                pass
        parcels = self._post_search({"SearchMode": "RealEstate-ParcelId",
                                     "RealEstateParcelId": pid})
        if not parcels:
            raise ValueError(f"Highlands: no match for parcel {parcel_id!r}")
        return self._record(parcels[0])

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if len(name) < 2:
            return []
        return self._records(self._post_search({
            "SearchMode": "RealEstate-OwnerName", "RealEstateOwnerName": name}))

    def search_by_address(
        self,
        street_number: str = "",
        street_name: str = "",
        street_type: str = "",
        city: str = "",
        unit: str = "",
        zip_code: str = "",
    ) -> list[PropertyRecord]:
        street = " ".join(x for x in (street_name, street_type) if x).strip()
        if not street:
            return []
        fields = {"SearchMode": "RealEstate-Address", "RealEstateStreetName": street}
        if street_number:
            fields["RealEstateStreetNumber"] = street_number
        return self._records(self._post_search(fields))
