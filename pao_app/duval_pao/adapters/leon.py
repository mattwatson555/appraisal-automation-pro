"""
Leon County adapter (search.leonpa.gov) — plain HTTP, no Playwright.

Protocol (verified live June 2026)
----------------------------------
ASP.NET Core, terms-cookie gate + antiforgery token + DataTables JSON search.

Session : GET {ROOT}/Terms?requestedAction=Property → __RequestVerificationToken;
          POST {ROOT}/Terms/Agree {redirectTarget:Property, token} → sets the
          lcpa-public-terms cookie.
Search  : GET {ROOT}/Search/Property → a FRESH token; POST
          {ROOT}/Search/ExecutePropertySearch (X-Requested-With:XMLHttpRequest)
          with the DataTables scaffolding + token + ONLY the populated search
          field (OwnerName / Address). **CRITICAL: do NOT send empty search
          fields — that silently breaks model binding and returns 0 rows.**
          → JSON {data:[{ParcelId, Owners, Address, PropertyUse, Acreage}]}.
Detail  : GET {ROOT}/Property/Details/{ParcelId}  (URL-encode the internal
          spaces; ParcelId e.g. '111730  D0080') → ~2.5 MB HTML.
"""
from __future__ import annotations

import http.cookiejar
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
from .leon_parser import parse_leon_record

ROOT = "https://search.leonpa.gov"
MAX_SEARCH_RESULTS = 10
_TOKEN_RE = re.compile(r'name="__RequestVerificationToken"[^>]*value="([^"]+)"')
_COLS = ["ParcelId", "Owners", "Address", "PropertyUse", "Acreage", "View"]


class LeonAdapter(BasePAOAdapter):

    def __init__(self, timeout: int = 45, headless: bool = True):
        super().__init__(timeout=timeout, headless=headless)
        self._opener = None
        self._ready = False

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_leon_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    def _get_opener(self):
        if self._opener is None:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            self._jar = http.cookiejar.CookieJar()
            self._opener = urllib.request.build_opener(
                urllib.request.HTTPSHandler(context=ctx),
                urllib.request.HTTPCookieProcessor(self._jar))
        return self._opener

    def _raw(self, method, url, body=None, extra=None) -> str:
        headers = dict(self._default_headers())
        headers["Referer"] = ROOT + "/Search/Property"
        if extra:
            headers.update(extra)
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        with self._get_opener().open(req, timeout=self.timeout) as r:
            return r.read().decode("utf-8", errors="replace")

    def _accept_terms(self):
        if self._ready:
            return
        self._get_opener()
        try:
            page = self._raw("GET", ROOT + "/Terms?requestedAction=Property")
            m = _TOKEN_RE.search(page)
            if m:
                body = urllib.parse.urlencode({
                    "redirectTarget": "Property",
                    "__RequestVerificationToken": m.group(1)}).encode()
                self._raw("POST", ROOT + "/Terms/Agree", body,
                          {"Content-Type": "application/x-www-form-urlencoded"})
            self._ready = True
        except Exception as e:
            self._log(f"terms failed: {e}")

    def _record(self, parcel: str) -> PropertyRecord:
        self._accept_terms()
        url = ROOT + "/Property/Details/" + urllib.parse.quote(parcel)
        html = self._raw("GET", url)
        rec = parse_leon_record(html, parcel_id=parcel, source_url=url)
        self._log(f"parsed {parcel!r}: owner={rec.owner_name!r} bldgs={rec.num_buildings} "
                  f"sales={len(rec.sales_history)}")
        return rec

    def _search(self, field: str, value: str) -> list[PropertyRecord]:
        self._accept_terms()
        try:
            page = self._raw("GET", ROOT + "/Search/Property")
        except Exception as e:
            self._log(f"search page failed: {e}")
            return []
        m = _TOKEN_RE.search(page)
        body = {"draw": "1", "start": "0", "length": str(MAX_SEARCH_RESULTS),
                "order[0][column]": "0", "order[0][dir]": "asc",
                "search[value]": "", "search[regex]": "false"}
        for i, c in enumerate(_COLS):
            body[f"columns[{i}][data]"] = c
            body[f"columns[{i}][name]"] = ""
            body[f"columns[{i}][searchable]"] = "true"
            body[f"columns[{i}][orderable]"] = "true"
            body[f"columns[{i}][search][value]"] = ""
            body[f"columns[{i}][search][regex]"] = "false"
        body[field] = value                       # ONLY the populated field
        if m:
            body["__RequestVerificationToken"] = m.group(1)
        self._log(f"search {field}={value!r}")
        try:
            raw = self._raw("POST", ROOT + "/Search/ExecutePropertySearch",
                            urllib.parse.urlencode(body).encode(),
                            {"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                             "X-Requested-With": "XMLHttpRequest"})
            data = json.loads(raw)
        except Exception as e:
            self._log(f"search error: {e}")
            return []
        rows = data.get("data") or []
        out: list[PropertyRecord] = []
        seen: set = set()
        for r in rows:
            pid = (r.get("ParcelId") or "").strip()
            if not pid or pid in seen:
                continue
            seen.add(pid)
            try:
                out.append(self._record(pid))
            except Exception as e:
                self._log(f"record {pid!r} failed: {e}")
            if len(out) >= MAX_SEARCH_RESULTS:
                break
        return out

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        pid = (parcel_id or "").strip()
        if not pid:
            raise ValueError("Leon: empty parcel id")
        rec = self._record(pid)
        if rec.owner_name or rec.site_address:
            return rec
        recs = self._search("ParcelId", pid)
        if not recs:
            raise ValueError(f"Leon: no match for parcel {parcel_id!r}")
        return recs[0]

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if len(name) < 2:
            return []
        return self._search("OwnerName", name)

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
        return self._search("Address", addr)
