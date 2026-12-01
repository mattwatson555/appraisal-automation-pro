"""
Generic Tyler iasWorld / Akanda adapter
=======================================
Playwright-driven adapter for counties on Tyler Technologies' iasWorld
public-access platform (`/_web/search/commonsearch.aspx` +
`/_web/datalets/Datalet.aspx`). First county: Citrus (citruspa.org).

Flow (verified live June 2026):
  1. GET  {base}/_web/search/commonsearch.aspx?mode=owner|address|realprop
  2. Disclaimer page -> click #btAgree (per-session)
  3. Fill #inpOwner / (#inpNumber + #inpStreet) / #inpParid -> click #btSearch
  4. Results: tr.SearchResults rows with
       onclick="selectSearchRow('../Datalets/Datalet.aspx?sIndex=0&idx=N')"
     (a single exact match auto-opens the Datalet page directly)
  5. Record: {base}/_web/datalets/Datalet.aspx?sIndex=0&idx=N
     The default view IS the full Summary (mode=profileall): profile,
     mailing, owners, value history, sales, land, Residential (incl. PAO
     bedrooms/baths!), misc improvements.

ASP.NET ViewState + session cookies make plain HTTP painful — Playwright
end-to-end, per the long-standing UpdatePanel lesson.
"""
from __future__ import annotations

import os
import tempfile
import time as _time

from ..models.property import PropertyRecord
from .base import BasePAOAdapter
from .tyler_parser import extract_result_indexes, parse_tyler_record

MAX_SEARCH_RESULTS = 8       # full record loads are page navigations — keep modest
PW_TIMEOUT_MS = 10000


class TylerAdapter(BasePAOAdapter):
    """
    One adapter class, configured per county by the registry:

        TylerAdapter(base_url="https://www.citruspa.org")
    """

    def __init__(self, base_url: str = "", timeout: int = 30, headless: bool = True):
        super().__init__(timeout=timeout, headless=headless)
        self.base_url = base_url.rstrip("/")

    def _log(self, msg: str):
        try:
            path = os.path.join(
                tempfile.gettempdir(), f"aap_{self.county_code or 'tyler'}_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    @staticmethod
    def _find_chromium():
        from .duval import DuvalPAOAdapter
        return DuvalPAOAdapter._find_chromium()

    # ── Playwright session plumbing ───────────────────────────────────── #

    def _launch(self, pw):
        opts = {"headless": self.headless}
        chromium = self._find_chromium()
        if chromium:
            opts["executable_path"] = chromium
        return pw.chromium.launch(**opts)

    def _open_search(self, page, mode: str):
        url = f"{self.base_url}/_web/search/commonsearch.aspx?mode={mode}"
        self._log(f"goto {url}")
        page.goto(url, wait_until="domcontentloaded")
        try:
            if page.locator("#btAgree").count():
                page.click("#btAgree")
                page.wait_for_load_state("domcontentloaded")
                self._log("disclaimer agreed")
        except Exception as e:
            self._log(f"agree skip: {type(e).__name__}")

    def _record_html(self, page, idx: int) -> str:
        url = (f"{self.base_url}/_web/datalets/Datalet.aspx"
               f"?sIndex=0&idx={idx}")
        self._log(f"record goto idx={idx}")
        page.goto(url, wait_until="domcontentloaded")
        return page.content()

    def _run_search(self, mode: str, fills: dict[str, str]) -> list[PropertyRecord]:
        from playwright.sync_api import sync_playwright

        out: list[PropertyRecord] = []
        with sync_playwright() as pw:
            browser = self._launch(pw)
            try:
                page = browser.new_page()
                page.set_default_timeout(PW_TIMEOUT_MS)
                self._open_search(page, mode)
                for sel, val in fills.items():
                    page.fill(sel, val)
                page.click("#btSearch")
                page.wait_for_load_state("domcontentloaded")

                if "Datalet.aspx" in page.url:
                    # single exact match auto-opened the record
                    self._log("single match -> direct datalet")
                    out.append(parse_tyler_record(page.content(), source_url=page.url))
                    return out

                idxs = extract_result_indexes(page.content(), cap=MAX_SEARCH_RESULTS)
                self._log(f"results -> {len(idxs)} rows")
                if not idxs:
                    return out
                # establish datalet session context via the first row, then jump by idx
                page.click("tr.SearchResults >> nth=0")
                page.wait_for_load_state("domcontentloaded")
                out.append(parse_tyler_record(page.content(), source_url=page.url))
                for idx in idxs[1:]:
                    html = self._record_html(page, idx)
                    out.append(parse_tyler_record(
                        html,
                        source_url=f"{self.base_url}/_web/datalets/Datalet.aspx?sIndex=0&idx={idx}"))
            finally:
                browser.close()
        return out

    # ── BasePAOAdapter API ────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        if not self.base_url:
            raise RuntimeError(
                f"{self.display_name or self.county_code}: base_url not configured")
        q = (parcel_id or "").strip()
        recs = self._run_search("realprop", {"#inpParid": q})
        if not recs:
            raise ValueError(f"{self.county_code}: no match for parcel {parcel_id!r}")
        rec = recs[0]
        self._log(f"record parsed: pin={rec.re_number!r} owner={rec.owner_name!r} "
                  f"bldgs={rec.num_buildings} sales={len(rec.sales_history)}")
        return rec

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if not name:
            return []
        return self._run_search("owner", {"#inpOwner": name})

    def search_by_address(
        self,
        street_number: str = "",
        street_name: str = "",
        street_type: str = "",
        city: str = "",
        unit: str = "",
        zip_code: str = "",
    ) -> list[PropertyRecord]:
        street = " ".join(x for x in (street_name, street_type) if x).strip()
        if not (street_number or street):
            return []
        fills = {}
        if street_number:
            fills["#inpNumber"] = street_number
        if street:
            fills["#inpStreet"] = street
        return self._run_search("address", fills)
