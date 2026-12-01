"""
Generic GrizzlyLogic /gis/ adapter
==================================
Reusable host adapter for Florida counties on the GrizzlyLogic platform
(self-hosted like bradfordappraiser.com or hosted at *.floridapa.com).
Confirmed members: Bradford, Union, Columbia, Suwannee, DeSoto, Okeechobee.

Protocol (verified live against Bradford / Union / Columbia, June 2026):

  SEARCH  GET  {base}/gis/gisSideMenu_2_Search/quickSearch/
               ?search=<q>&searchBy=NAME|STREET|PIN|ALL
          -> HTML rows whose onclick is  pSel('<idx>', '<normalized PIN>')

  RECORD  POST {base}/gis/gisSideMenu_3_Details/showDetails/
               body: tempPIN=<normalized PIN>
          -> full parcel record HTML (parsed by grizzly_parser)

Pure HTTP — no Playwright, no ASP.NET viewstate, no disclaimer gate.
A county is described entirely by its base_url; everything else is shared.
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
from .grizzly_parser import parse_grizzly_record

# Polite cap: search_by_* fetches one record POST per hit, and these are
# small county servers (Baker's origin folded under one greedy query...).
MAX_SEARCH_RESULTS = 12

_PSEL_RE = re.compile(r"pSel\(\s*'(\d+)'\s*,\s*'([^']+)'\s*\)")


class GrizzlyAdapter(BasePAOAdapter):
    """
    One adapter class, configured per county by the registry:

        GrizzlyAdapter(base_url="https://www.bradfordappraiser.com")
    """

    def __init__(self, base_url: str = "", timeout: int = 25, headless: bool = True):
        super().__init__(timeout=timeout, headless=headless)
        self.base_url = base_url.rstrip("/")

    # ── URLs ───────────────────────────────────────────────────────────── #

    def _search_url(self, query: str, search_by: str) -> str:
        return (
            f"{self.base_url}/gis/gisSideMenu_2_Search/quickSearch/"
            f"?search={urllib.parse.quote(query)}&searchBy={search_by}"
        )

    def _details_url(self) -> str:
        return f"{self.base_url}/gis/gisSideMenu_3_Details/showDetails/"

    # ── Logging (mirrors qPublic adapter so Matt's debug flow is uniform) ─ #

    def _log(self, msg: str):
        try:
            path = os.path.join(
                tempfile.gettempdir(), f"aap_{self.county_code or 'grizzly'}_debug.log"
            )
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    # ── HTTP POST helper (base class only ships GET) ──────────────────── #

    def _http_post(self, url: str, data: dict) -> str:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        body = urllib.parse.urlencode(data).encode("ascii")
        headers = self._default_headers()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as r:
            return r.read().decode("utf-8", errors="replace")

    # ── Helpers ───────────────────────────────────────────────────────── #

    @staticmethod
    def normalize_pin(pin: str) -> str:
        """'04391-0-00200' -> '04391000200' (the form the backend expects)."""
        return re.sub(r"[^A-Za-z0-9]", "", pin or "")

    def _quick_search_pins(self, query: str, search_by: str) -> list[str]:
        url = self._search_url(query.strip(), search_by)
        self._log(f"quickSearch GET {url}")
        html = self._http_get(url)
        pins: list[str] = []
        for _idx, pin in _PSEL_RE.findall(html):
            if pin not in pins:
                pins.append(pin)
        self._log(f"quickSearch -> {len(pins)} pins (cap {MAX_SEARCH_RESULTS})")
        return pins[:MAX_SEARCH_RESULTS]

    def _fetch_record(self, norm_pin: str) -> str:
        self._log(f"showDetails POST tempPIN={norm_pin}")
        return self._http_post(self._details_url(), {"tempPIN": norm_pin})

    # ── BasePAOAdapter API ────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        if not self.base_url:
            raise RuntimeError(
                f"{self.display_name or self.county_code}: base_url not configured"
            )
        norm = self.normalize_pin(parcel_id)
        html = self._fetch_record(norm)
        rec = parse_grizzly_record(html, source_url=self._details_url())

        # Unknown / oddly formatted PIN -> empty record. Resolve via a PIN
        # search and retry once with the site's own normalized form.
        if not rec.owner_name and not rec.re_number:
            self._log(f"empty record for {norm!r}; resolving via PIN search")
            pins = self._quick_search_pins(parcel_id.strip(), "PIN") or \
                self._quick_search_pins(norm, "PIN")
            if pins:
                html = self._fetch_record(pins[0])
                rec = parse_grizzly_record(html, source_url=self._details_url())
        self._log(
            f"record parsed: pin={rec.re_number!r} owner={rec.owner_name!r} "
            f"bldgs={rec.num_buildings} sales={len(rec.sales_history)}"
        )
        return rec

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if not name:
            return []
        pins = self._quick_search_pins(name, "NAME")
        return [self.get_by_parcel(p) for p in pins]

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
        pins = self._quick_search_pins(q, "STREET")
        return [self.get_by_parcel(p) for p in pins]
