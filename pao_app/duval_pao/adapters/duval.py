"""
Duval County (Jacksonville) Property Appraiser adapter.
- Parcel:        Direct HTTP GET (~0.2s)
- Address/Owner: Playwright browser — using the page.fill()/page.select_option()/page.click() pattern confirmed working in v32
"""
from __future__ import annotations
import re, ssl, urllib.request
from ..models.property import PropertyRecord
from .base import BasePAOAdapter
from .parser import parse_detail_page

BASE_URL   = "https://paopropertysearch.coj.net"
DETAIL_URL = BASE_URL + "/Basic/Detail.aspx"
SEARCH_URL = BASE_URL + "/Basic/Search.aspx"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

HEADERS = {
    "User-Agent":      UA,
    "Accept":          "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer":         BASE_URL + "/",
}


class DuvalPAOAdapter(BasePAOAdapter):
    county_code  = "duval"
    county_name  = "Duval"
    state        = "FL"
    display_name = "Duval (Jacksonville)"

    def __init__(self, timeout: int = 20, headless: bool = True):
        super().__init__(timeout=timeout, headless=headless)

    # ── Parcel lookup — fast HTTP GET ──────────────────────────────────── #

    def get_by_parcel(self, re_number: str) -> PropertyRecord:
        re_clean = re_number.replace("-", "").replace(" ", "")
        url  = f"{DETAIL_URL}?RE={re_clean}"
        html = self._http_get(url, headers=HEADERS)
        return parse_detail_page(html, source_url=url)

    # ── Address / Owner — Playwright (v32 approach) ────────────────────── #

    def search_by_address(self, street_number="", street_name="",
                          street_type="", city="", unit="", zip_code="") -> list[PropertyRecord]:
        re_numbers = self._playwright_search(
            street_number=street_number,
            street_name=street_name,
            street_type=street_type,
            city=city,
            unit=unit,
            zip_code=zip_code,
        )
        return [self.get_by_parcel(r) for r in re_numbers]

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        """
        PAO search: try user's input as-is first (works when they already
        know the exact tax roll format). If no results, fall back to shorter
        variants (Last First, then Last only).
        """
        name = owner_name.strip()
        if not name:
            return []

        # Single attempt while debugging — fallbacks just spam the log with
        # identical "owner field not found" errors
        re_numbers = self._playwright_search(owner_name=name)
        if re_numbers:
            return [self.get_by_parcel(r) for r in re_numbers]
        return []

    def _playwright_search(self, owner_name="", street_number="",
                           street_name="", street_type="", city="",
                           unit="", zip_code="") -> list[str]:
        """
        Fills the PAO search form via Playwright. Uses multiple selector
        strategies and short timeouts to fail fast rather than hang.
        Writes debug info to %TEMP%\\aap_search_debug.log to help diagnose.
        """
        from playwright.sync_api import sync_playwright
        import os, tempfile, time as _time

        chromium = self._find_chromium()
        re_numbers: list[str] = []
        log_path = os.path.join(tempfile.gettempdir(), "aap_search_debug.log")

        def log(msg):
            try:
                with open(log_path, "a", encoding="utf-8") as f:
                    f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
            except Exception:
                pass

        log(f"=== search start: owner={owner_name!r}, street={street_number} {street_name}")

        def try_fill(page, patterns, value, field_label):
            """Try multiple selectors; return True if any succeeds."""
            for sel in patterns:
                try:
                    el = page.query_selector(sel)
                    if el:
                        el.fill(value)
                        log(f"filled {field_label} via {sel}")
                        return True
                except Exception as e:
                    log(f"fill {field_label} via {sel} failed: {e}")
            log(f"FAILED to fill {field_label} — no selector matched")
            # Dump ALL input IDs/names to the log so we can see the real ones
            try:
                all_inputs = page.evaluate("""() => Array.from(
                    document.querySelectorAll('input, select, textarea'))
                    .map(el => `${el.tagName}|type=${el.type||''}|id=${el.id||''}|name=${el.name||''}|placeholder=${el.placeholder||''}`)
                """)
                log(f"ALL form fields on page ({len(all_inputs)}):")
                for s in all_inputs:
                    log(f"  {s}")
            except Exception as e:
                log(f"could not dump inputs: {e}")
            return False

        with sync_playwright() as pw:
            launch_opts = {"headless": self.headless}
            if chromium:
                launch_opts["executable_path"] = chromium

            browser = pw.chromium.launch(**launch_opts)
            ctx = browser.new_context(
                user_agent=UA,
                viewport={"width": 1280, "height": 900},
                extra_http_headers=HEADERS,
            )
            page = ctx.new_page()
            # Short default timeout so failed selectors don't hang 30s
            page.set_default_timeout(5000)

            try:
                log("goto Search.aspx")
                page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=20000)
                _time.sleep(1)

                # Fill owner name — try MANY selector patterns since the actual
                # control name differs from what we'd expect
                if owner_name:
                    filled = try_fill(page, [
                        'input[id$="tbOwnerName"]',
                        'input[name$="tbOwnerName"]',
                        'input[id$="tbName"]',
                        'input[name$="tbName"]',
                        'input[id$="tbOwner"]',
                        'input[name$="tbOwner"]',
                        'input[id*="OwnerName"]',
                        'input[name*="OwnerName"]',
                        'input[id*="Owner"]',
                        'input[name*="Owner"]',
                        'input[id*="BusinessName"]',
                        'input[name*="BusinessName"]',
                    ], owner_name, "OwnerName")

                    # Fallback: dump all inputs to log so we can see actual IDs,
                    # then fill by position (2nd text input = Owner on PAO form)
                    if not filled:
                        try:
                            all_inputs = page.query_selector_all("input")
                            log(f"FALLBACK: found {len(all_inputs)} input elements; dumping:")
                            text_inputs = []
                            for i, el in enumerate(all_inputs):
                                try:
                                    tid = el.get_attribute("id") or ""
                                    tname = el.get_attribute("name") or ""
                                    ttype = (el.get_attribute("type") or "text").lower()
                                    log(f"  [{i}] id={tid!r} name={tname!r} type={ttype}")
                                    if ttype in ("text", ""):
                                        text_inputs.append((i, el, tid, tname))
                                except Exception:
                                    pass
                            # PAO form order: RE#1, RE#2, Owner, Street#, Street Name, Unit, Zip
                            # So owner is the 3rd text input (index 2). Try that first,
                            # then index 1 as secondary fallback.
                            for target_idx in [2, 1, 3]:
                                if target_idx < len(text_inputs):
                                    try:
                                        idx, el, tid, tname = text_inputs[target_idx]
                                        el.fill(owner_name)
                                        log(f"POSITIONAL: filled input #{idx} ({tid or tname}) with {owner_name!r}")
                                        filled = True
                                        break
                                    except Exception as e:
                                        log(f"positional fill at slot {target_idx} failed: {e}")
                        except Exception as e:
                            log(f"input dump failed: {e}")

                    if not filled:
                        log("WARNING: owner field was never filled; submit will return empty")

                # Fill street number
                if street_number:
                    try_fill(page, [
                        'input[id$="tbStreetNumber"]',
                        'input[name$="tbStreetNumber"]',
                        'input[id*="StreetNumber"]',
                        'input[name*="StreetNumber"]',
                    ], street_number, "StreetNumber")

                # Fill street name
                if street_name:
                    try_fill(page, [
                        'input[id$="tbStreetName"]',
                        'input[name$="tbStreetName"]',
                        'input[id*="StreetName"]',
                        'input[name*="StreetName"]',
                    ], street_name, "StreetName")

                # Optional: street type, city (best-effort, don't fail if missing)
                if street_type:
                    for sel in ['select[id$="ddStreetType"]', 'select[name$="ddStreetType"]']:
                        try:
                            page.select_option(sel, label=street_type, timeout=2000)
                            log(f"selected StreetType via {sel}")
                            break
                        except Exception:
                            continue
                if city:
                    for sel in ['select[id$="ddCity"]', 'select[name$="ddCity"]']:
                        try:
                            page.select_option(sel, label=city, timeout=2000)
                            log(f"selected City via {sel}")
                            break
                        except Exception:
                            continue

                # Click the Search button — try multiple patterns
                clicked = False
                for sel in [
                    'input[type="submit"][value*="Search"]',
                    'input[type="submit"][id*="btnSearch"]',
                    'input[type="submit"][name*="btnSearch"]',
                    'input[type="submit"]',
                ]:
                    try:
                        el = page.query_selector(sel)
                        if el:
                            el.click(timeout=3000)
                            log(f"clicked submit via {sel}")
                            clicked = True
                            break
                    except Exception as e:
                        log(f"click {sel} failed: {e}")
                if not clicked:
                    log("FAILED to click Search — returning empty")
                    return re_numbers

                # Wait for page to settle after postback.
                _time.sleep(4)
                current_url = page.url
                log(f"after submit URL: {current_url}")

                # Single-result redirect case
                m = re.search(r"RE=(\d+)", current_url, re.I)
                if m and "Detail.aspx" in current_url:
                    re_numbers = [m.group(1)]
                    log(f"single-result redirect: {re_numbers}")
                else:
                    html = page.content()
                    log(f"page HTML length: {len(html)}")
                    re_numbers = _extract_re_numbers_from_results(html)
                    log(f"extracted {len(re_numbers)} RE numbers: {re_numbers[:5]}")

                    # If still nothing and we see "No matching" — real empty result
                    if not re_numbers and "No matching" in html:
                        log("confirmed no matching results in tax roll")

            except Exception as e:
                log(f"top-level exception: {type(e).__name__}: {e}")
            finally:
                try: browser.close()
                except: pass

        log(f"=== search end: returning {len(re_numbers)} results\n")
        return re_numbers

    # ── Chromium finder ────────────────────────────────────────────────── #

    @staticmethod
    def _find_chromium() -> str | None:
        import glob, os, sys
        bases = []
        for env in ["LOCALAPPDATA", "APPDATA"]:
            v = os.environ.get(env, "")
            if v: bases.append(os.path.join(v, "ms-playwright"))
        up = os.environ.get("USERPROFILE", "")
        if up: bases.append(os.path.join(up, "AppData", "Local", "ms-playwright"))
        bases.append(os.path.join(os.path.expanduser("~"), "AppData", "Local", "ms-playwright"))
        if getattr(sys, "frozen", False):
            bases.append(os.path.join(os.path.dirname(sys.executable), "ms-playwright"))
        for base in bases:
            if not os.path.isdir(base): continue
            for exe in ["chrome-headless-shell.exe", "chromium.exe", "chrome.exe"]:
                hits = glob.glob(os.path.join(base, "**", exe), recursive=True)
                if hits: return hits[0]
        return None


def _extract_re_numbers_from_results(html: str) -> list[str]:
    """Extract all RE# values from results page.
    Scans multiple patterns:
      1. Detail.aspx?RE= links (standard results format)
      2. WebForm_DoPostBackWithOptions with Detail.aspx
      3. Formatted RE numbers in table cells (NNNNNN-NNNN format)
    """
    re_numbers = []

    # Pattern 1: Standard href links
    for m in re.finditer(r'Detail\.aspx\?RE=(\d+)', html, re.I):
        re_numbers.append(m.group(1))

    # Pattern 2: JavaScript postback with RE parameter
    for m in re.finditer(r'Detail\.aspx[^"\']*?RE[=%]3[Dd](\d+)', html, re.I):
        re_numbers.append(m.group(1))

    # Pattern 3: Formatted RE numbers in table cells (e.g. "062352-0000")
    # Only used if no RE numbers found via links
    if not re_numbers:
        for m in re.finditer(r'\b(\d{6})-(\d{4})\b', html):
            re_numbers.append(m.group(1) + m.group(2))

    return list(dict.fromkeys(re_numbers))
