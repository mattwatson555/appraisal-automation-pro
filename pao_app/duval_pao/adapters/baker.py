"""
Baker County (bakerpa.com) adapter
==================================
Protocol (verified live June 2026):

  RECORD  GET  https://www.bakerpa.com/propertydetails.php?parcel={PIN}
          (no session, no disclaimer)
  SEARCH  POST https://www.bakerpa.com/searchresults.php
          form fields: parcel, name, site_add, prop_use, sec, twp
          -> results table, hrefs propertydetails.php?parcel=...

NOTE: small county server — keep searches narrow and result hydration capped.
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
from .baker_parser import parse_baker_record

BASE_URL = "https://www.bakerpa.com"
MAX_SEARCH_RESULTS = 12

_DETAIL_HREF_RE = re.compile(r'propertydetails\.php\?parcel=([0-9A-Za-z]+)')


class BakerAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_baker_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    # ── HTTP ──────────────────────────────────────────────────────────── #

    def _http_post(self, url: str, data: dict) -> str:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        body = urllib.parse.urlencode(data).encode()
        headers = dict(self._default_headers())
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as r:
            return r.read().decode("utf-8", errors="replace")

    @staticmethod
    def _normalize_pin(pin: str) -> str:
        return re.sub(r"[^0-9A-Za-z]", "", pin or "")

    def _record_url(self, pin: str) -> str:
        return f"{BASE_URL}/propertydetails.php?parcel={self._normalize_pin(pin)}"

    # ── BasePAOAdapter API ────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        url = self._record_url(parcel_id)
        self._log(f"record GET {url}")
        html = self._http_get(url)
        rec = parse_baker_record(html, source_url=url)
        self._log(f"record parsed: pin={rec.re_number!r} owner={rec.owner_name!r} "
                  f"bldgs={rec.num_buildings} sales={len(rec.sales_history)}")
        return rec

    def _search(self, **fields) -> list[str]:
        data = {"parcel": "", "name": "", "site_add": "", "prop_use": "", "sec": "", "twp": ""}
        data.update(fields)
        self._log(f"search POST searchresults.php {fields}")
        html = self._http_post(f"{BASE_URL}/searchresults.php", data)
        pins: list[str] = []
        for p in _DETAIL_HREF_RE.findall(html):
            if p not in pins:
                pins.append(p)
        self._log(f"search -> {len(pins)} pins")
        return pins[:MAX_SEARCH_RESULTS]

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if not name:
            return []
        return [self.get_by_parcel(p) for p in self._search(name=name)]

    def search_by_address(
        self,
        street_number: str = "",
        street_name: str = "",
        street_type: str = "",
        city: str = "",
        unit: str = "",
        zip_code: str = "",
    ) -> list[PropertyRecord]:
        q = " ".join(x for x in (street_number, street_name, street_type) if x).strip()
        if not q:
            return []
        return [self.get_by_parcel(p) for p in self._search(site_add=q)]
