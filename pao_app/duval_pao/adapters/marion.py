"""
Marion County adapter (pa.marion.fl.us) — plain HTTP, no Playwright.

Despite the DevExpress front end, everything we need is plain-HTTP GET because the
site is ASP.NET WebForms (server-rendered):

Search : GET PropertySearch.aspx?SearchBy={Name|Address}&Parms={query} → a
         server-rendered results grid linking PRC.aspx?key={ALT_KEY}.
Detail : GET PRC.aspx?key={ALT_KEY} → the Property Record Card (see marion_parser).
Parcel : the DevExpress parcel search needs a callback, so get_by_parcel resolves
         the parcel via the county's public ArcGIS Parcels layer
         (…/MCPA_Services/Parcels/MapServer/0, field PARCEL → ALT_KEY), which is
         the same key PRC.aspx uses.

ids: PARCEL is the public number (e.g. 8003-0338321); ALT_KEY / Prime Key is the
internal PRC key.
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
from .marion_parser import extract_prc_keys, parse_marion_prc

ROOT = "https://www.pa.marion.fl.us"
SEARCH = f"{ROOT}/PropertySearch.aspx"
PRC = f"{ROOT}/PRC.aspx"
ARCGIS = (f"{ROOT}/arcgis/rest/services/MCPA_Services/Parcels/MapServer/0/query")
MAX_SEARCH_RESULTS = 10


class MarionAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            with open(os.path.join(tempfile.gettempdir(), "aap_marion_debug.log"),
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

    def _prc(self, key: str, parcel: str = "") -> PropertyRecord:
        url = f"{PRC}?key={urllib.parse.quote(str(key))}"
        rec = parse_marion_prc(self._get(url), parcel=parcel, key=str(key), source_url=url)
        self._log(f"PRC key={key}: owner={rec.owner_name!r} parcel={rec.re_number!r}")
        return rec

    def _search_keys(self, by: str, parm: str) -> list[str]:
        url = f"{SEARCH}?{urllib.parse.urlencode({'SearchBy': by, 'Parms': parm})}"
        self._log(f"search {by}={parm!r}")
        try:
            keys = extract_prc_keys(self._get(url), cap=MAX_SEARCH_RESULTS)
        except Exception as e:
            self._log(f"search error: {e}")
            return []
        self._log(f"search -> {len(keys)} keys")
        return keys

    def _resolve_parcel(self, parcel: str) -> str:
        """parcel -> ALT_KEY via the public ArcGIS Parcels layer."""
        q = {"where": f"PARCEL='{parcel}'", "outFields": "ALT_KEY",
             "returnGeometry": "false", "f": "json", "resultRecordCount": 1}
        try:
            data = json.loads(self._get(f"{ARCGIS}?{urllib.parse.urlencode(q)}"))
            feats = data.get("features") or []
            if feats:
                return str(feats[0]["attributes"].get("ALT_KEY") or "")
        except Exception as e:
            self._log(f"arcgis resolve {parcel!r} failed: {e}")
        return ""

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        pid = (parcel_id or "").strip()
        if not pid:
            raise ValueError("Marion: empty parcel id")
        key = pid if pid.isdigit() else self._resolve_parcel(pid)
        if not key:
            raise ValueError(f"Marion: no match for parcel {parcel_id!r}")
        return self._prc(key, parcel=pid)

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if len(name) < 2:
            return []
        out = []
        for k in self._search_keys("Name", name):
            try:
                out.append(self._prc(k))
            except Exception as e:
                self._log(f"prc {k} failed: {e}")
        return out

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
        out = []
        for k in self._search_keys("Address", addr):
            try:
                out.append(self._prc(k))
            except Exception as e:
                self._log(f"prc {k} failed: {e}")
        return out
