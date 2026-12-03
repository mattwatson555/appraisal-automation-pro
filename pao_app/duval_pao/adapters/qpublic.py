"""
Generic qPublic / Schneider "Beacon" adapter.

This is the reusable *host method* for every Florida county that runs on
qPublic (~30+ of them). Instead of one adapter file per county, a county is
described entirely by three endpoint IDs (AppID / LayerID / datasheet PageID),
which are passed in via the registry. All the fetching, disclaimer handling,
and parsing logic lives here, once.

Adding a qPublic county becomes a single registry line — see counties.py and
QPUBLIC_COUNTIES there. No new adapter file is needed.

Per-county IDs are read straight off any datasheet URL on that county's site:
    Application.aspx?AppID=830&LayerID=15008&PageTypeID=4&PageID=6756&KeyValue=...
                            ^app_id     ^layer_id                  ^datasheet_page_id
"""
from __future__ import annotations

import os
import tempfile
import urllib.parse
import time as _time

from ..models.property import PropertyRecord
from .base import BasePAOAdapter
from .qpublic_parser import parse_qpublic_datasheet

QPUBLIC_BASE = "https://qpublic.schneidercorp.com/Application.aspx"


class QPublicAdapter(BasePAOAdapter):
    """
    One adapter class, configured per county. The registry constructs it with
    that county's IDs and metadata via CountyConfig.make_adapter, e.g.:

        QPublicAdapter(app_id="830", layer_id="15008", datasheet_page_id="6756")
    """

    def __init__(
        self,
        app_id: str = "",
        layer_id: str = "",
        datasheet_page_id: str = "",
        timeout: int = 20,
        headless: bool = True,
    ):
        super().__init__(timeout=timeout, headless=headless)
        self.app_id = app_id
        self.layer_id = layer_id
        self.datasheet_page_id = datasheet_page_id

    # ── URL ────────────────────────────────────────────────────────────── #

    def _datasheet_url(self, parcel_id: str) -> str:
        # KeyValue is the parcel ID exactly as displayed (with dashes).
        return (f"{QPUBLIC_BASE}?AppID={self.app_id}&LayerID={self.layer_id}"
                f"&PageTypeID=4&PageID={self.datasheet_page_id}"
                f"&KeyValue={urllib.parse.quote(parcel_id, safe='-')}")

    # ── Parcel lookup (Playwright; qPublic is disclaimer/session gated) ── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        if not (self.app_id and self.layer_id and self.datasheet_page_id):
            raise RuntimeError(
                f"{self.display_name or self.county_code}: qPublic endpoint IDs "
                "not configured (app_id / layer_id / datasheet_page_id)."
            )
        parcel = parcel_id.strip()
        html = self._fetch_datasheet_html(parcel)
        return parse_qpublic_datasheet(html, source_url=self._datasheet_url(parcel))

    def _fetch_datasheet_html(self, parcel: str) -> str:
        from playwright.sync_api import sync_playwright

        log_path = os.path.join(
            tempfile.gettempdir(),
            f"aap_{self.county_code or 'qpublic'}_debug.log",
        )

        def log(msg: str):
            try:
                with open(log_path, "a", encoding="utf-8") as f:
                    f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
            except Exception:
                pass

        chromium = self._find_chromium()
        url = self._datasheet_url(parcel)
        log(f"=== {self.county_code} fetch: parcel={parcel!r} url={url}")

        with sync_playwright() as pw:
            launch_opts = {"headless": self.headless}
            if chromium:
                launch_opts["executable_path"] = chromium
            browser = pw.chromium.launch(**launch_opts)
            ctx = browser.new_context(
                user_agent=self.UA,
                viewport={"width": 1280, "height": 1000},
            )
            page = ctx.new_page()
            page.set_default_timeout(8000)
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=25000)
                _time.sleep(1.5)

                self._accept_disclaimer(page, log)

                # qPublic may bounce to the search page after accepting; if so,
                # re-navigate straight to the datasheet URL.
                if "PageTypeID=4" not in page.url:
                    log(f"not on datasheet (url={page.url}); re-navigating")
                    page.goto(url, wait_until="domcontentloaded", timeout=25000)
                    _time.sleep(1.5)
                    self._accept_disclaimer(page, log)

                try:
                    page.wait_for_selector("text=Parcel Summary", timeout=8000)
                except Exception:
                    log("Parcel Summary not detected; capturing whatever rendered")

                html = page.content()
                log(f"captured HTML length={len(html)}; final url={page.url}")
                return html
            finally:
                try:
                    browser.close()
                except Exception:
                    pass

    @staticmethod
    def _accept_disclaimer(page, log):
        """Click the qPublic 'Agree'/'Accept' button if the splash is present."""
        candidates = [
            'input[id$="btnDisclaimerAccept"]',
            'input[id*="Disclaimer"][type="submit"]',
            'button:has-text("Agree")',
            'input[type="submit"][value*="Agree"]',
            'input[type="submit"][value*="Accept"]',
            'a:has-text("Agree")',
        ]
        for sel in candidates:
            try:
                el = page.query_selector(sel)
                if el and el.is_visible():
                    el.click(timeout=4000)
                    log(f"accepted disclaimer via {sel}")
                    _time.sleep(1.5)
                    return True
            except Exception as e:
                log(f"disclaimer click {sel} failed: {e}")
        return False

    # ── Chromium finder (same strategy as Duval) ───────────────────────── #

    @staticmethod
    def _find_chromium() -> str | None:
        import glob, sys
        bases = []
        for env in ["LOCALAPPDATA", "APPDATA"]:
            v = os.environ.get(env, "")
            if v:
                bases.append(os.path.join(v, "ms-playwright"))
        up = os.environ.get("USERPROFILE", "")
        if up:
            bases.append(os.path.join(up, "AppData", "Local", "ms-playwright"))
        bases.append(os.path.join(os.path.expanduser("~"), "AppData", "Local", "ms-playwright"))
        if getattr(sys, "frozen", False):
            bases.append(os.path.join(os.path.dirname(sys.executable), "ms-playwright"))
        for base in bases:
            if not os.path.isdir(base):
                continue
            for exe in ["chrome-headless-shell.exe", "chromium.exe", "chrome.exe"]:
                hits = glob.glob(os.path.join(base, "**", exe), recursive=True)
                if hits:
                    return hits[0]
        return None
