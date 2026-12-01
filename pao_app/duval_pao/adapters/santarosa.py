"""
Santa Rosa County adapter (srcpa.gov) — plain-HTTP JSON, no Playwright.

Protocol (verified live June 2026)
----------------------------------
Two Remix apps on nginx; no bot gate, cookies, or ViewState.

Search : POST https://search.srcpa.gov/property/query  (urlencoded) with
         street=<addr> | name=<owner> | parcelId=<strap>  (+ optional
         intersectRadio=intersect). → JSON {results:[{parcelKey, parcelNumber,
         ownerName, situsAddress, homestead, vacantImproved, zoning}]}.
Detail : GET https://parcelview.srcpa.gov/?parcel=<dashed parcelNumber> → HTML
         embedding `window.__remixContext`; parse
         state.loaderData['routes/_index'] for the full structured record.

ids: parcelNumber (dashed strap, e.g. 36-2N-29-0000-00212-0000).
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
from .santarosa_parser import extract_search_rows, parse_santarosa_record

SEARCH_URL = "https://search.srcpa.gov/property/query"
DETAIL_BASE = "https://parcelview.srcpa.gov/"
MAX_SEARCH_RESULTS = 10
_CTX_RE = re.compile(r"window\.__remixContext\s*=\s*(\{.*?\});\s*</script>", re.S)


class SantaRosaAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_santarosa_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    def _ctx(self):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

    def _post(self, url: str, fields: dict) -> str:
        body = urllib.parse.urlencode(fields).encode()
        headers = dict(self._default_headers())
        headers.update({
            "Content-Type": "application/x-www-form-urlencoded",
            "Referer": "https://search.srcpa.gov/"})
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx()) as r:
            return r.read().decode("utf-8", errors="replace")

    def _get(self, url: str) -> str:
        headers = dict(self._default_headers())
        headers["Referer"] = "https://srcpa.gov/"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx()) as r:
            return r.read().decode("utf-8", errors="replace")

    def _search(self, fields: dict) -> list[str]:
        f = {"intersectRadio": "intersect"}
        f.update(fields)
        try:
            payload = json.loads(self._post(SEARCH_URL, f))
        except Exception as e:
            self._log(f"search {fields} error: {e}")
            return []
        rows = extract_search_rows(payload)
        out: list[str] = []
        for r in rows:
            pn = (r.get("parcelNumber") or "").strip()
            if pn and pn not in out:
                out.append(pn)
            if len(out) >= MAX_SEARCH_RESULTS:
                break
        self._log(f"search {fields} -> {len(out)} parcels")
        return out

    def _record(self, parcel: str) -> PropertyRecord:
        url = f"{DETAIL_BASE}?parcel={urllib.parse.quote(parcel)}"
        html = self._get(url)
        m = _CTX_RE.search(html) or re.search(
            r"window\.__remixContext\s*=\s*(\{.*?\});", html, re.S)
        if not m:
            raise ValueError(f"Santa Rosa: no remix context for {parcel!r}")
        ctx = json.loads(m.group(1))
        idx = ctx.get("state", {}).get("loaderData", {}).get("routes/_index", {})
        rec = parse_santarosa_record(idx, source_url=url)
        self._log(f"parsed parcel={parcel}: owner={rec.owner_name!r} "
                  f"bldgs={rec.num_buildings} sales={len(rec.sales_history)}")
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
            raise ValueError("Santa Rosa: empty parcel id")
        if "-" in pid:
            return self._record(pid)
        parcels = self._search({"parcelId": pid})
        if not parcels:
            raise ValueError(f"Santa Rosa: no match for parcel {parcel_id!r}")
        return self._record(parcels[0])

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if len(name) < 2:
            return []
        return self._records(self._search({"name": name}))

    def search_by_address(
        self,
        street_number: str = "",
        street_name: str = "",
        street_type: str = "",
        city: str = "",
        unit: str = "",
        zip_code: str = "",
    ) -> list[PropertyRecord]:
        street = " ".join(x for x in (street_number, street_name, street_type) if x).strip()
        if not street:
            return []
        return self._records(self._search({"street": street}))
