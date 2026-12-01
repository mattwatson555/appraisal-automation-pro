"""
Seminole County adapter (scpafl.org) — Playwright DOM-scrape.

Seminole's PAO site is a Blazor WASM + SignalR app; its data flows over a
WebSocket and is NOT in the static HTML. But the app renders the full record
into the DOM, so we drive a headless browser (the project's Brevard/Duval
Playwright pattern) and parse the *rendered* page.

Protocol (verified live June 2026)
----------------------------------
1. goto https://www.scpafl.org/
2. Type the query (owner / address / parcel#) into the single "Search for
   Property By Anything" box with REAL keystrokes (a Playwright fill() does not
   fire the typeahead). A dropdown of suggestions appears, each line:
       "<owner> <parcel> <address> <city> <zip> [TD:.., DOR:..]"
3. Click a suggestion → the app navigates to
   https://www.scpafl.org/search/parcels/details/?APPRID={internal key}
4. Read page.content() and hand it to seminole_parser.

get_by_parcel types the exact parcel and opens its single match. Owner/address
searches collect the suggestion list and enrich each match (capped) by opening
its detail. One headless browser per public call; parcels reuse the page.
"""
from __future__ import annotations

import os
import re
import tempfile
import time as _time

from ..models.property import PropertyRecord
from .base import BasePAOAdapter
from .duval import DuvalPAOAdapter
from .seminole_parser import parse_seminole_detail, parse_suggestion

HOME = "https://www.scpafl.org/"
DETAIL_RE = re.compile(r"/search/parcels/details/\?APPRID=\d+")
_PARCEL_RE = re.compile(r"\d{2}-\d{2}-\d{2}-\w{3}-\w{4}-\w{4}")
MAX_SEARCH_RESULTS = 6


class SeminoleAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            with open(os.path.join(tempfile.gettempdir(), "aap_seminole_debug.log"),
                      "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    # ── browser plumbing ───────────────────────────────────────────────── #

    def _launch(self, pw):
        chromium = DuvalPAOAdapter._find_chromium()
        kw = {"headless": True}
        if chromium:
            kw["executable_path"] = chromium
        return pw.chromium.launch(**kw)

    def _input(self, page):
        # prefer the labelled "Search … By Anything" box; fall back to first visible
        for sel in ('input[placeholder*="Anything" i]', 'input[aria-label*="Search" i]',
                    'input[type="search"]'):
            try:
                el = page.query_selector(sel)
                if el and el.is_visible():
                    return el
            except Exception:
                continue
        for inp in page.query_selector_all("input"):
            try:
                if inp.is_visible():
                    return inp
            except Exception:
                continue
        return None

    def _type_query(self, page, query: str):
        # NOT networkidle — the SignalR WebSocket stays open, so networkidle may
        # never settle; domcontentloaded + an explicit wait is the reliable path.
        page.goto(HOME, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(1500)
        inp = self._input(page)
        if not inp:
            raise RuntimeError("Seminole: search input not found")
        inp.click()
        try:
            inp.fill("")
        except Exception:
            pass
        inp.type(query, delay=130)
        # Poll for the typeahead dropdown rather than a single fixed sleep — it is
        # sometimes slow (cold cache / parcel# queries) and a flat wait flakily
        # returned "no suggestions". Bounded to ~8s.
        for _ in range(32):
            page.wait_for_timeout(250)
            if self._suggestion_elements(page):
                return
        self._log(f"typeahead empty after poll for {query!r}")

    def _suggestion_elements(self, page):
        out = []
        seen = set()
        for el in page.query_selector_all("li, div, a, tr, span"):
            try:
                if not el.is_visible():
                    continue
                t = re.sub(r"\s+", " ", el.inner_text()).strip()
                if t and len(t) < 140 and _PARCEL_RE.search(t):
                    key = _PARCEL_RE.search(t).group(0)
                    if key not in seen:
                        seen.add(key)
                        out.append((el, t))
            except Exception:
                continue
        return out

    def _open_detail(self, page, query: str, expect: str = "") -> str:
        """Type query, keyboard-select the top suggestion, return rendered detail HTML.

        The suggestion dropdown is a custom Syncfusion combobox whose items sit
        behind the fixed nav bar, so an ElementHandle.click() is intercepted.
        Pressing ArrowDown (highlight the top match) then Enter navigates cleanly.
        ``expect`` (a parcel) is checked against the opened record and logged on
        mismatch, so a wrong top-suggestion never passes silently.
        """
        self._type_query(page, query)
        if not self._suggestion_elements(page):
            self._log(f"no suggestions for {query!r}")
            return ""
        page.keyboard.press("ArrowDown")
        page.wait_for_timeout(500)
        page.keyboard.press("Enter")
        for _ in range(48):                    # wait for the detail-route nav
            if DETAIL_RE.search(page.url):
                break
            page.wait_for_timeout(250)
        if not DETAIL_RE.search(page.url):
            self._log(f"no detail nav for {query!r} (url={page.url})")
            return ""
        page.wait_for_timeout(2600)            # let Blazor finish rendering
        html = page.content()
        if expect:
            got = re.search(r"Parcel #:\s*([0-9A-Za-z\-]+)", html)
            norm = lambda s: re.sub(r"[^0-9A-Za-z]", "", s or "")
            if got and norm(got.group(1)) != norm(expect):
                self._log(f"WARN opened {got.group(1)} but requested {expect}")
        return html

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        pid = (parcel_id or "").strip()
        if not pid:
            raise ValueError("Seminole: empty parcel id")
        from playwright.sync_api import sync_playwright
        html, url = "", ""
        with sync_playwright() as pw:
            b = self._launch(pw)
            try:
                page = b.new_page()
                page.set_default_timeout(15000)     # don't hang 30s on a bad selector
                html = self._open_detail(page, pid, expect=pid)
                url = page.url
            finally:
                b.close()
        if not html:
            raise ValueError(f"Seminole: no match for parcel {parcel_id!r}")
        source = url if DETAIL_RE.search(url or "") else _appr_url(html, pid)
        return parse_seminole_detail(html, source_url=source)

    def _search(self, query: str) -> list[PropertyRecord]:
        from playwright.sync_api import sync_playwright
        records: list[PropertyRecord] = []
        with sync_playwright() as pw:
            b = self._launch(pw)
            try:
                page = b.new_page()
                page.set_default_timeout(15000)
                self._type_query(page, query)
                sugg = [parse_suggestion(t) for _, t in self._suggestion_elements(page)]
                sugg = [s for s in sugg if s][:MAX_SEARCH_RESULTS]
                self._log(f"search {query!r} -> {len(sugg)} suggestions")
                for s in sugg:
                    try:
                        html = self._open_detail(page, s["parcel"], expect=s["parcel"])
                        if html:
                            url = page.url if DETAIL_RE.search(page.url) else \
                                f"https://www.scpafl.org/search/parcels/details/?APPRID={_appr_id(html)}"
                            records.append(parse_seminole_detail(html, source_url=url))
                    except Exception as e:
                        self._log(f"enrich {s.get('parcel')} failed: {e}")
            finally:
                b.close()
        return records

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if len(name) < 2:
            return []
        return self._search(name)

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
        return self._search(addr)


def _appr_id(html: str) -> str:
    m = re.search(r"APPRID=(\d+)", html)
    return m.group(1) if m else ""


def _appr_url(html: str, parcel: str) -> str:
    aid = _appr_id(html)
    return f"https://www.scpafl.org/search/parcels/details/?APPRID={aid}" if aid else HOME
