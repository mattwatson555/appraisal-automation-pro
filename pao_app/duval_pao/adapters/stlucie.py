"""
St. Lucie County adapter (paslc.gov) — plain-HTTP JSON API.

Protocol (verified live June 2026)
----------------------------------
Two .NET JSON backends, no browser/ViewState/bot gate.

Search : GET {SEARCH}propertylocation/realsimple/{ADDRESS}?skip=0&take=N   (address)
         GET {SEARCH}propertyownership/realsimple/{OWNER}?skip=0&take=N     (owner)
         GET {SEARCH}propertylookup/real?filter=parcelId~contains~{parcel}  (parcel)
         *** all search calls REQUIRE header  Referer: https://apps.paslc.gov/
             (without it the endpoint returns the literal body "404"). ***
         → {"data":[{propertyId, parcelId, ownerName, formattedLocation,...}], total}
Detail : GET {CARD}{resource}/{propertyId}   for resource in
         baserecordcard|building|assessmentvalue|sale|totalArea|sfyi|exemption
         (NO Referer needed) → JSON list per resource; assembled into one record.

ids: propertyId (internal int, e.g. 25028) is the record key; parcelId is the
public dashed strap (e.g. 2415-703-0130-200-0).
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
from .stlucie_parser import parse_stlucie_record

SEARCH = "https://api.paslc.gov/searchdata/api/"
CARD = "https://api.paslc.gov/recordcarddata/api/re/"
REFERER = "https://apps.paslc.gov/"
CARD_RESOURCES = ["baserecordcard", "building", "assessmentvalue", "sale",
                  "totalArea", "sfyi", "exemption"]
MAX_SEARCH_RESULTS = 10


class StLucieAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_stlucie_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    def _get_json(self, url: str, referer: bool = False):
        extra = {"Referer": REFERER} if referer else None
        headers = dict(self._default_headers())
        headers["Accept"] = "application/json, text/plain, */*"
        if extra:
            headers.update(extra)
        import ssl
        import urllib.request
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as r:
            return json.loads(r.read().decode("utf-8", errors="replace"))

    def _search(self, path: str) -> list[dict]:
        url = SEARCH + path
        try:
            data = self._get_json(url, referer=True)
        except Exception as e:
            self._log(f"search {path} error: {e}")
            return []
        rows = data.get("data") if isinstance(data, dict) else data
        rows = rows if isinstance(rows, list) else []
        # the API returns duplicate rows per propertyId — dedupe, keep order
        seen: set = set()
        deduped = []
        for r in rows:
            pid = r.get("propertyId")
            if pid is not None and pid not in seen:
                seen.add(pid)
                deduped.append(r)
        self._log(f"search {path} -> {len(rows)} rows ({len(deduped)} unique)")
        return deduped[:MAX_SEARCH_RESULTS]

    def _fetch_card(self, property_id) -> dict:
        card: dict[str, list] = {}
        for res in CARD_RESOURCES:
            try:
                d = self._get_json(f"{CARD}{res}/{property_id}")
                card[res] = d if isinstance(d, list) else []
            except Exception as e:
                self._log(f"card {res}/{property_id} error: {e}")
                card[res] = []
        return card

    def _record(self, property_id, parcel_id: str = "") -> PropertyRecord:
        card = self._fetch_card(property_id)
        rec = parse_stlucie_record(
            card, parcel_id=parcel_id,
            source_url=f"https://apps.paslc.gov/rerecordcard/{property_id}")
        self._log(f"parsed pid={property_id}: parcel={rec.re_number!r} "
                  f"owner={rec.owner_name!r} bldgs={rec.num_buildings} "
                  f"sales={len(rec.sales_history)}")
        return rec

    def _records(self, rows: list[dict]) -> list[PropertyRecord]:
        out: list[PropertyRecord] = []
        for r in rows:
            pid = r.get("propertyId")
            if pid is not None:
                out.append(self._record(pid, parcel_id=r.get("parcelId", "")))
        return out

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        pid = (parcel_id or "").strip()
        if not pid:
            raise ValueError("St. Lucie: empty parcel id")
        digits = re.sub(r"\D", "", pid)
        # bare propertyId (short int, no dashes) → fetch directly
        if pid == digits and 0 < len(digits) <= 7:
            return self._record(digits)
        # dashed parcel strap → resolve to propertyId. The Kendo ~contains~
        # filter truncates a value at its first "-", so AND a contains per
        # segment, then exact-match parcelId client-side.
        segs = [s for s in re.split(r"[-\s]+", pid) if s]
        flt = "~and~".join(
            "parcelId~contains~" + urllib.parse.quote(s) for s in segs)
        rows = self._search(f"propertylookup/real?skip=0&take=20&filter={flt}")
        target = pid.replace(" ", "")
        exact = [r for r in rows if (r.get("parcelId") or "").replace(" ", "") == target]
        rows = exact or rows
        if not rows:
            raise ValueError(f"St. Lucie: no match for parcel {parcel_id!r}")
        return self._record(rows[0].get("propertyId"), rows[0].get("parcelId", ""))

    # search_by_owner is intentionally not overridden: St. Lucie's
    # propertyownership API is not publicly queryable (returns 404), so the
    # adapter reports owner search as unsupported instead of silently empty.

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
        rows = self._search(
            "propertylocation/realsimple/" + urllib.parse.quote(term)
            + "?skip=0&take=" + str(MAX_SEARCH_RESULTS))
        return self._records(rows)
