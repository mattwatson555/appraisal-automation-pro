"""
Martin County adapter (pamartinfl.gov) — plain HTTP, no Playwright.

RICH county. The PAO site is a Joomla front end whose property search lives at
`/app/search/real-property`; the GovernMax host it used to reference is dead and
the data has moved to this `.gov` app.

Protocol (verified live June 2026)
----------------------------------
Search : GET /app/search/real-property?search={q}&searchField=all — the response
         HTML embeds `...,"results":{"records":[ {...full record...} ]}`. No API
         key, no POST, no cookies. searchField=all matches owner/address/parcel/
         subdivision. Each record has AIN (internal id) + PIN (parcel) + the full
         core record.
Detail : GET /app/search/view/{AIN} — server-rendered card; its "Building
         Information" block adds construction detail (year/beds/baths/area/wall/
         roof/stories).

ids: PIN is the public parcel (e.g. 01-38-40-011-000-00040-3); AIN is the
internal account id used by the detail URL.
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
from .martin_parser import build_record, extract_records

ROOT = "https://www.pamartinfl.gov"
SEARCH = f"{ROOT}/app/search/real-property"
VIEW = f"{ROOT}/app/search/view"
MAX_SEARCH_RESULTS = 12


class MartinAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            with open(os.path.join(tempfile.gettempdir(), "aap_martin_debug.log"),
                      "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    def _ctx(self):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

    def _get(self, url: str) -> str:
        req = urllib.request.Request(url, headers=dict(self._default_headers()))
        with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx()) as r:
            return r.read().decode("utf-8", errors="replace")

    def _search_records(self, q: str) -> list[dict]:
        url = f"{SEARCH}?{urllib.parse.urlencode({'search': q, 'searchField': 'all'})}"
        self._log(f"search {q!r}")
        try:
            recs = extract_records(self._get(url))
        except Exception as e:
            self._log(f"search error: {e}")
            return []
        self._log(f"search -> {len(recs)} records")
        return recs

    def _detail_html(self, ain) -> str:
        if not ain:
            return ""
        try:
            return self._get(f"{VIEW}/{urllib.parse.quote(str(ain))}")
        except Exception as e:
            self._log(f"detail {ain} failed: {e}")
            return ""

    def _build(self, rec: dict, enrich: bool = True) -> PropertyRecord:
        ain = rec.get("AIN")
        dh = self._detail_html(ain) if enrich else ""
        return build_record(rec, detail_html=dh, source_url=f"{VIEW}/{ain}")

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        pid = (parcel_id or "").strip()
        if not pid:
            raise ValueError("Martin: empty parcel id")
        recs = self._search_records(pid)
        norm = re.sub(r"[^0-9A-Za-z]", "", pid).lower()
        exact = [r for r in recs
                 if re.sub(r"[^0-9A-Za-z]", "", str(r.get("PIN", ""))).lower() == norm]
        if not exact and not recs:
            raise ValueError(f"Martin: no match for parcel {parcel_id!r}")
        return self._build((exact or recs)[0])

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if len(name) < 2:
            return []
        recs = self._search_records(name)[:MAX_SEARCH_RESULTS]
        return [self._build(r) for r in recs]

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
        recs = self._search_records(addr)[:MAX_SEARCH_RESULTS]
        return [self._build(r) for r in recs]
