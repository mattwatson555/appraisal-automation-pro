"""
Brevard County (bcpao.us) adapter
=================================
Hybrid JSON-API adapter (verified live June 2026):

  SEARCH  GET https://www.bcpao.us/api/v1/search
              ?owner= | ?address= | ?parcel= | ?account=
              &activeonly=true&size=N&page=1
          -> JSON list of summaries. OPEN to plain HTTP **with a browser
             User-Agent** (default python UAs are 403'd).
          NOTE: unknown params are silently ignored and return the whole
          roll — `owner=` is the owner param (NOT lastname/name).

  DETAIL  GET https://www.bcpao.us/api/v1/account/{account}?activeonly=true
          -> full JSON (values by roll year, sales history, buildings with
             construction elements, sub areas, extra features, land).
          WAF-protected by TLS fingerprint: plain HTTP gets 403 no matter
          the headers — must be fetched through a real Chromium via
          Playwright (page.goto -> <pre> text). Falls back to the search
          summary if Playwright is unavailable.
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
from .brevard_parser import parse_brevard_detail, parse_brevard_summary

BASE = "https://www.bcpao.us"
MAX_SEARCH_RESULTS = 12
MAX_DETAIL_HYDRATIONS = 6  # full Playwright detail fetches per search
PW_TIMEOUT_MS = 12000


class BrevardAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_brevard_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    # ── Search API (plain HTTP) ───────────────────────────────────────── #

    def _api_headers(self) -> dict:
        h = dict(self._default_headers())
        h["Accept"] = "application/json, text/plain, */*"
        h["Referer"] = f"{BASE}/PropertySearch/"
        return h

    def _search_api(self, **params) -> list[dict]:
        params.setdefault("activeonly", "true")
        params.setdefault("size", str(MAX_SEARCH_RESULTS))
        params.setdefault("page", "1")
        url = f"{BASE}/api/v1/search?" + urllib.parse.urlencode(params)
        self._log(f"search GET {url}")
        raw = self._http_get(url, headers=self._api_headers())
        try:
            items = json.loads(raw)
        except json.JSONDecodeError:
            self._log("search: non-JSON response")
            return []
        if not isinstance(items, list):
            return []
        # Unknown/ignored params return the entire roll — treat as no match.
        if items and items[0].get("totalCount", 0) > 250000:
            self._log("search: unfiltered roll returned; treating as no match")
            return []
        return items[:MAX_SEARCH_RESULTS]

    # ── Detail (Playwright through the WAF) ───────────────────────────── #

    def _detail_url(self, account: str) -> str:
        return f"{BASE}/api/v1/account/{urllib.parse.quote(str(account))}?activeonly=true"

    def _fetch_detail_json(self, account: str, page=None) -> dict | None:
        """Fetch detail JSON via an existing Playwright page, or a one-shot one."""
        url = self._detail_url(account)
        self._log(f"detail GET (playwright) {url}")
        try:
            if page is not None:
                page.goto(url, timeout=PW_TIMEOUT_MS, wait_until="domcontentloaded")
                text = page.inner_text("pre")
                return json.loads(text)
            from playwright.sync_api import sync_playwright
            launch_opts = {"headless": self.headless}
            chromium = self._find_chromium()
            if chromium:
                launch_opts["executable_path"] = chromium
            with sync_playwright() as pw:
                browser = pw.chromium.launch(**launch_opts)
                try:
                    ctx = browser.new_context(user_agent=self.UA)
                    p = ctx.new_page()
                    p.set_default_timeout(PW_TIMEOUT_MS)
                    p.goto(url, wait_until="domcontentloaded")
                    text = p.inner_text("pre")
                    return json.loads(text)
                finally:
                    browser.close()
        except Exception as e:
            self._log(f"detail playwright failed: {type(e).__name__}: {e}")
            return None

    @staticmethod
    def _find_chromium():
        # Same lookup the Duval adapter uses (works in frozen builds too).
        from .duval import DuvalPAOAdapter
        return DuvalPAOAdapter._find_chromium()

    # ── Record assembly ───────────────────────────────────────────────── #

    def _record_for(self, item: dict, page=None) -> PropertyRecord:
        account = str(item.get("account") or "")
        detail = self._fetch_detail_json(account, page=page) if account else None
        if detail:
            rec = parse_brevard_detail(detail, source_url=self._detail_url(account))
        else:
            self._log(f"account {account}: using summary fallback")
            rec = parse_brevard_summary(
                item, source_url=f"{BASE}/api/v1/search?account={account}")
        return rec

    def _hydrate_all(self, items: list[dict]) -> list[PropertyRecord]:
        if not items:
            return []
        out: list[PropertyRecord] = []
        # One shared Playwright session for the whole batch.
        try:
            from playwright.sync_api import sync_playwright
            launch_opts = {"headless": self.headless}
            chromium = self._find_chromium()
            if chromium:
                launch_opts["executable_path"] = chromium
            with sync_playwright() as pw:
                browser = pw.chromium.launch(**launch_opts)
                try:
                    ctx = browser.new_context(user_agent=self.UA)
                    page = ctx.new_page()
                    page.set_default_timeout(PW_TIMEOUT_MS)
                    for i, it in enumerate(items):
                        if i < MAX_DETAIL_HYDRATIONS:
                            out.append(self._record_for(it, page=page))
                        else:
                            out.append(parse_brevard_summary(it))
                finally:
                    browser.close()
            return out
        except Exception as e:
            self._log(f"batch playwright unavailable ({type(e).__name__}); summaries only")
            return [parse_brevard_summary(it) for it in items]

    # ── BasePAOAdapter API ────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        q = (parcel_id or "").strip()
        if re.fullmatch(r"\d{6,8}", q):
            items = self._search_api(account=q, size="1")
        else:
            items = self._search_api(parcel=q, size="1")
            if not items:
                items = self._search_api(account=re.sub(r"\D", "", q), size="1")
        if not items:
            raise ValueError(f"Brevard: no match for {parcel_id!r}")
        rec = self._record_for(items[0])
        self._log(f"record: pin={rec.re_number!r} owner={rec.owner_name!r} "
                  f"bldgs={rec.num_buildings} sales={len(rec.sales_history)}")
        return rec

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if not name:
            return []
        return self._hydrate_all(self._search_api(owner=name))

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
        return self._hydrate_all(self._search_api(address=q))
