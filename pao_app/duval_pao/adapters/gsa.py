"""
Generic GSA Corp records-search adapter
=======================================
Host adapter for counties on the GSA (Government Software Assurance,
gsacorp.io) records-search platform. First Florida county: Nassau
(search.ncpafl.com == nassau-search.gsacorp.io).

Protocol (verified live June 2026) — pure HTTP GET, no session/disclaimer:

  UNIFIED SEARCH  GET {base}/search/u?search_str=<anything: PIN, name, address>
      - exactly one match  -> server returns the PARCEL PAGE directly
      - multiple matches   -> results list with hrefs  /parcel/<packed key>
  RECORD          GET {base}/parcel/<packed key>
      (display PINs like 13-1N-23-0000-0004-0000 do NOT work on /parcel/;
       the packed sort key from search hrefs does. The unified search accepts
       display PINs and auto-redirects, so we just always search first.)
"""
from __future__ import annotations

import os
import re
import tempfile
import time as _time
import urllib.parse

from ..models.property import PropertyRecord
from .base import BasePAOAdapter
from .gsa_parser import parse_gsa_record

MAX_SEARCH_RESULTS = 12

_PARCEL_HREF_RE = re.compile(r'href="(/parcel/[^"]+)"')


class GSAAdapter(BasePAOAdapter):
    """
    One adapter class, configured per county by the registry:

        GSAAdapter(base_url="https://search.ncpafl.com")
    """

    def __init__(self, base_url: str = "", timeout: int = 25, headless: bool = True):
        super().__init__(timeout=timeout, headless=headless)
        self.base_url = base_url.rstrip("/")

    # ── Logging ───────────────────────────────────────────────────────── #

    def _log(self, msg: str):
        try:
            path = os.path.join(
                tempfile.gettempdir(), f"aap_{self.county_code or 'gsa'}_debug.log"
            )
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    # ── HTTP ──────────────────────────────────────────────────────────── #

    def _search_url(self, q: str) -> str:
        return f"{self.base_url}/search/u?search_str={urllib.parse.quote(q)}"

    def _parcel_url(self, href_or_key: str) -> str:
        if href_or_key.startswith("/"):
            path = href_or_key
        else:
            path = "/parcel/" + href_or_key
        # packed keys contain spaces — quote the path, keep slashes
        return self.base_url + urllib.parse.quote(path, safe="/")

    @staticmethod
    def _is_parcel_page(html: str) -> bool:
        return bool(re.search(r"<h1[^>]*>\s*Parcel\s", html))

    def _result_hrefs(self, html: str) -> list[str]:
        seen: list[str] = []
        for h in _PARCEL_HREF_RE.findall(html):
            h = h.replace("&amp;", "&")
            if h not in seen and "/print" not in h:
                seen.append(h)
        return seen[:MAX_SEARCH_RESULTS]

    # ── Core flows ────────────────────────────────────────────────────── #

    def _search(self, query: str) -> tuple[str, list[str]]:
        """Run the unified search. Returns (direct_record_html_or_'', hrefs)."""
        url = self._search_url(query.strip())
        self._log(f"search GET {url}")
        html = self._http_get(url)
        if self._is_parcel_page(html):
            self._log("search -> direct parcel page")
            return html, []
        hrefs = self._result_hrefs(html)
        self._log(f"search -> {len(hrefs)} result hrefs")
        return "", hrefs

    def _fetch_parcel(self, href_or_key: str) -> str:
        url = self._parcel_url(href_or_key)
        self._log(f"parcel GET {url}")
        return self._http_get(url)

    # ── BasePAOAdapter API ────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        if not self.base_url:
            raise RuntimeError(
                f"{self.display_name or self.county_code}: base_url not configured"
            )
        direct, hrefs = self._search(parcel_id)
        if direct:
            html = direct
        elif hrefs:
            html = self._fetch_parcel(hrefs[0])
        else:
            # last resort: maybe the caller passed a packed key
            html = self._fetch_parcel(parcel_id.strip())
        rec = parse_gsa_record(html, source_url=self._search_url(parcel_id.strip()))
        self._log(
            f"record parsed: pin={rec.re_number!r} owner={rec.owner_name!r} "
            f"bldgs={rec.num_buildings} sales={len(rec.sales_history)}"
        )
        return rec

    def _search_to_records(self, query: str) -> list[PropertyRecord]:
        direct, hrefs = self._search(query)
        if direct:
            return [parse_gsa_record(direct, source_url=self._search_url(query))]
        out: list[PropertyRecord] = []
        for h in hrefs:
            html = self._fetch_parcel(h)
            out.append(parse_gsa_record(html, source_url=self._parcel_url(h)))
        return out

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if not name:
            return []
        return self._search_to_records(name)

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
        return self._search_to_records(q)
