"""
Pasco County adapter (search.pascopa.com) — plain HTTP, no Playwright.

Protocol (verified live June 2026)
----------------------------------
Classic IIS / ASP.NET WebForms, but entirely GET-driven — NO ViewState, no bot
gate, no cookies. UA + verify=False.

Search : GET {ROOT}/default.aspx?key=GWI&...  (append &recs=100 for more rows)
           owner   : pid=nam & nam={SURNAME}            & nams=Submit
           address : pid=add & add1={streetnum?} & add2={STREETNAME} & add=Submit
         → HTML results table; rows link parcel.aspx?parcel={19-char id}.
Detail : GET {ROOT}/parcel.aspx?parcel={19-char id} → HTML (~80 KB tables).

ids: the URL key is a dense 19-char form whose first three 2-digit groups are
REVERSED vs the dashed display id:
    display 11-25-20-0040-00000-0370  ->  URL 2025110040000000370
            SS-TT-RR-XXXX-YYYYY-ZZZZ  ->      RR TT SS XXXX YYYYY ZZZZ
A dash-stripped display id does NOT load the detail page; it must be reordered.
There is no parcel-search mode, so get_by_parcel reorders locally.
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
from .pasco_parser import extract_result_parcels, parse_pasco_record

ROOT = "https://search.pascopa.com"
KEY = "GWI"
MAX_SEARCH_RESULTS = 12


class PascoAdapter(BasePAOAdapter):

    county_code = "pasco"
    county_name = "Pasco"
    state = "FL"
    display_name = "Pasco"

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_pasco_debug.log")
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
        headers["Referer"] = ROOT + "/default.aspx"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx()) as r:
            return r.read().decode("utf-8", errors="replace")

    def _search(self, params: dict) -> list[str]:
        q = {"key": KEY, "recs": "100", **params}
        url = ROOT + "/default.aspx?" + urllib.parse.urlencode(q)
        try:
            html = self._get(url)
        except Exception as e:
            self._log(f"search {params} error: {e}")
            return []
        parcels = extract_result_parcels(html, cap=MAX_SEARCH_RESULTS)
        self._log(f"search {params} -> {len(parcels)} parcels")
        return parcels

    def _record(self, parcel: str) -> PropertyRecord:
        url = f"{ROOT}/parcel.aspx?parcel={urllib.parse.quote(parcel)}"
        html = self._get(url)
        rec = parse_pasco_record(html, parcel_id=parcel, source_url=url)
        self._log(f"parsed {parcel}: owner={rec.owner_name!r} site={rec.site_address!r} "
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

    @staticmethod
    def _url_id(parcel_id: str) -> str:
        """Build the 19-char URL key from a parcel id.

        A dashed display id ``SS-TT-RR-XXXX-YYYYY-ZZZZ`` becomes
        ``RR TT SS XXXX YYYYY ZZZZ`` (first three 2-digit groups reversed).
        An already-dense 19-char id is returned unchanged.
        """
        pid = (parcel_id or "").strip()
        if "-" in pid:
            parts = pid.split("-")
            if len(parts) == 6:
                a, b, c, d, e, f = parts
                return f"{c}{b}{a}{d}{e}{f}"
        dense = re.sub(r"[^0-9A-Za-z]", "", pid)
        return dense

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        pid = (parcel_id or "").strip()
        if not pid:
            raise ValueError("Pasco: empty parcel id")
        url_id = self._url_id(pid)
        if len(url_id) == 19:
            try:
                rec = self._record(url_id)
                if rec.owner_name or rec.site_address:
                    return rec
            except Exception as e:
                self._log(f"get_by_parcel direct {url_id} failed: {e}")
        raise ValueError(f"Pasco: no match for parcel {parcel_id!r}")

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if len(name) < 2:
            return []
        # Pasco's owner search keys on surname; pass the leading token(s).
        return self._records(self._search({"pid": "nam", "nam": name, "nams": "Submit"}))

    def search_by_address(
        self,
        street_number: str = "",
        street_name: str = "",
        street_type: str = "",
        city: str = "",
        unit: str = "",
        zip_code: str = "",
    ) -> list[PropertyRecord]:
        name = (street_name or "").strip()
        if not name:
            return []
        params = {"pid": "add", "add1": (street_number or "").strip(),
                  "add2": name, "add": "Submit"}
        return self._records(self._search(params))
