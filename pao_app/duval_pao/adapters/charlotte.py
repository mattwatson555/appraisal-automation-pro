"""
Charlotte County adapter (ccappraiser.com) — plain HTTP, no Playwright.

Protocol (verified live June 2026):
  Search : POST {BASE}/RPSearchQuery.asp  (classic ASP)
           fields: ParcelID_number / PropertyAddressNumber +
           PropertyAddressStreetName / owner ("last name first") + the
           section checkboxes gen/tax/bld/lnd/sal/oth/leg = "T".
           CRITICAL: CurrentLandUse must be "Any" — an empty string makes
           the query silently return zero rows.
           Results table rows link to Show_Parcel.asp?acct=NNNN (the site
           emits a trailing space inside the href).
           "Sorry, your selection returned no properties." on no match.
  Record : GET {BASE}/Show_Parcel.asp?acct={acct}&gen=T&tax=T&bld=T&oth=T
           &sal=T&lnd=T&leg=T
"""
from __future__ import annotations

import os
import tempfile
import time as _time
import urllib.parse
import urllib.request

from ..models.property import PropertyRecord
from .base import BasePAOAdapter
from .charlotte_parser import (
    extract_result_accounts,
    no_results,
    parse_charlotte_record,
)

BASE_URL = "https://www.ccappraiser.com"
MAX_SEARCH_RESULTS = 12
_SECTIONS = {"gen": "T", "tax": "T", "bld": "T", "lnd": "T",
             "sal": "T", "oth": "T", "leg": "T"}


class CharlotteAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_charlotte_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    def _http_post(self, url: str, data: dict) -> str:
        import ssl
        body = urllib.parse.urlencode(data).encode()
        headers = dict(self._default_headers())
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        headers["Referer"] = f"{BASE_URL}/RPSearchEnter.asp"
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as resp:
            return resp.read().decode("utf-8", errors="replace")

    def _record_url(self, acct: str) -> str:
        q = urllib.parse.urlencode({"acct": acct, **_SECTIONS})
        return f"{BASE_URL}/Show_Parcel.asp?{q}"

    def _fetch_record(self, acct: str) -> PropertyRecord:
        url = self._record_url(acct)
        self._log(f"record GET {url}")
        html = self._http_get(url)
        rec = parse_charlotte_record(html, source_url=url)
        self._log(f"record parsed: acct={rec.re_number!r} owner={rec.owner_name!r} "
                  f"bldgs={rec.num_buildings} sales={len(rec.sales_history)}")
        return rec

    def _search(self, **criteria: str) -> list[PropertyRecord]:
        data = {
            "ParcelID_number": "", "PropertyAddressNumber": "",
            "PropertyAddressStreetName": "", "owner": "", "ShortLegal": "",
            "CurrentLandUse": "Any", "LandUseCode": "", "BuildingUseCode": "",
            "PADZip": "", "OwnerCountry": "",
            **_SECTIONS,
            "Run Real Property Search": "Run Search",
        }
        data.update(criteria)
        self._log(f"search POST {criteria}")
        html = self._http_post(f"{BASE_URL}/RPSearchQuery.asp", data)
        if no_results(html):
            self._log("no results")
            return []
        accts = extract_result_accounts(html, cap=MAX_SEARCH_RESULTS)
        self._log(f"results -> {len(accts)} accounts")
        return [self._fetch_record(a) for a in accts]

    # ── BasePAOAdapter API ────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        acct = "".join(ch for ch in (parcel_id or "") if ch.isalnum())
        if not acct:
            raise ValueError("Charlotte: empty parcel id")
        rec = self._fetch_record(acct)
        if not rec.re_number and not rec.owner_name:
            # fall back through search in case the id needs normalising
            recs = self._search(ParcelID_number=acct)
            if not recs:
                raise ValueError(f"Charlotte: no match for parcel {parcel_id!r}")
            return recs[0]
        return rec

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if not name:
            return []
        return self._search(owner=name)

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
        if not (street_number or street):
            return []
        crit: dict[str, str] = {}
        if street_number:
            crit["PropertyAddressNumber"] = street_number
        if street:
            crit["PropertyAddressStreetName"] = street
        if zip_code:
            crit["PADZip"] = zip_code
        return self._search(**crit)
