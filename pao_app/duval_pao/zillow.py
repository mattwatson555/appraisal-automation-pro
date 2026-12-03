"""
Zillow property data fetcher using session-based HTTP (no paid API, no browser).

Strategy:
  1. Establish a session by visiting zillow.com homepage (gets cookies)
  2. Use those cookies to hit Zillow's autocomplete API to find the ZPID
  3. Use the ZPID to fetch the homedetails page and extract __NEXT_DATA__

This mimics exactly what a browser does — get cookies first, then use them.
"""
from __future__ import annotations
import json, re, gzip, ssl, time, zlib
import urllib.request, urllib.parse, urllib.error
from http.cookiejar import CookieJar
from dataclasses import dataclass, field


@dataclass
class ZillowData:
    # ── Identity & valuation ─────────────────────────────────────────────── #
    address: str = ""; zpid: str = ""; zestimate: str = ""
    zestimate_low: str = ""; zestimate_high: str = ""
    rent_zestimate: str = ""; last_sold_date: str = ""
    last_sold_price: str = ""; listing_status: str = ""
    listing_price: str = ""; days_on_zillow: str = ""
    price_history: list = field(default_factory=list)

    # ── Basic facts ──────────────────────────────────────────────────────── #
    bedrooms: str = ""; bathrooms: str = ""; living_area: str = ""
    lot_size: str = ""; year_built: str = ""; home_type: str = ""
    description: str = ""; zillow_url: str = ""; error: str = ""
    source: str = ""

    # ── Coordinates (for FEMA lookup) ────────────────────────────────────── #
    latitude: str = ""
    longitude: str = ""

    # ── resoFacts — improvements detail ──────────────────────────────────── #
    # Each of these is free-form from Zillow; uad_mapping.py does translation.
    stories: str = ""
    architectural_style: str = ""
    heating: list = field(default_factory=list)       # e.g. ["Forced Air", "Natural Gas"]
    cooling: list = field(default_factory=list)
    appliances: list = field(default_factory=list)
    flooring: list = field(default_factory=list)
    foundation: list = field(default_factory=list)
    roof_type: str = ""
    exterior_features: list = field(default_factory=list)

    # Amenities
    fireplaces_count: str = ""
    fireplace_features: list = field(default_factory=list)
    patio_porch_features: list = field(default_factory=list)
    pool_features: list = field(default_factory=list)
    has_spa: str = ""
    fencing: list = field(default_factory=list)

    # Parking
    garage_spaces: str = ""
    has_attached_garage: str = ""   # "true"/"false"/""
    has_carport: str = ""
    carport_spaces: str = ""
    parking_features: list = field(default_factory=list)

    # ── HOA ──────────────────────────────────────────────────────────────── #
    hoa_fee: str = ""
    hoa_frequency: str = ""         # e.g. "Monthly", "Annually"
    has_hoa: str = ""

    # ── Tax ──────────────────────────────────────────────────────────────── #
    # taxPaid from the most recent taxHistory entry — this is the actual
    # annual tax amount, which is what the FNMA "R.E. Taxes $" field wants.
    tax_annual_amount: str = ""
    tax_year: str = ""
    tax_history: list = field(default_factory=list)  # [{year, taxPaid, value}]


def _fmt(val) -> str:
    if not val: return ""
    try:
        v = str(val).replace(",", "").replace("$", "").strip()
        return f"${int(float(v)):,}"
    except: return str(val)


def _title(addr: str) -> str:
    """'4650 POLARIS ST, JACKSONVILLE, FL 32205' → '4650 Polaris St, Jacksonville, FL 32205'"""
    parts = addr.split(",")
    result = []
    for part in parts:
        words = part.strip().split()
        titled = []
        for w in words:
            # Keep state abbrev and zip as-is
            if re.match(r'^[A-Z]{2}$', w) or re.match(r'^\d{5}', w):
                titled.append(w)
            else:
                titled.append(w.capitalize())
        result.append(" ".join(titled))
    return ", ".join(result)


def _clean(address: str) -> str:
    """Strip zip+4, trim punctuation."""
    a = re.sub(r'(\d{5})-\d{4}', r'\1', address.strip().strip(", "))
    return a


# ── Session-based HTTP client ──────────────────────────────────────────────── #

class ZillowSession:
    """
    Manages a Zillow HTTP session with cookies.
    Mimics a real browser visiting Zillow.
    """
    UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
          "AppleWebKit/537.36 (KHTML, like Gecko) "
          "Chrome/124.0.0.0 Safari/537.36")

    def __init__(self):
        self.jar = CookieJar()
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        handler = urllib.request.HTTPSHandler(context=ctx)
        cookie_handler = urllib.request.HTTPCookieProcessor(self.jar)
        self.opener = urllib.request.build_opener(handler, cookie_handler)
        self._warmed = False

    def _base_headers(self, referer: str = "https://www.zillow.com/") -> dict:
        return {
            "User-Agent": self.UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            # No "br": urllib can't decode Brotli, and a Brotli body fell
            # through to raw.decode() as garbage (no __NEXT_DATA__ found).
            "Accept-Encoding": "gzip, deflate",
            "Connection": "keep-alive",
            "Upgrade-Insecure-Requests": "1",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Referer": referer,
        }

    def _get(self, url: str, headers: dict = None, is_json: bool = False) -> str:
        h = self._base_headers()
        if is_json:
            h["Accept"] = "application/json, text/plain, */*"
            h["Sec-Fetch-Dest"] = "empty"
            h["Sec-Fetch-Mode"] = "cors"
            h["Sec-Fetch-Site"] = "same-origin"
        if headers:
            h.update(headers)

        req = urllib.request.Request(url, headers=h)
        try:
            with self.opener.open(req, timeout=15) as r:
                raw = r.read()
                encoding = (r.headers.get("Content-Encoding") or "").lower()
        except urllib.error.HTTPError as e:
            # Re-raise with the URL so the debug log surfaces which endpoint
            # was blocked — 403 on /homedetails/ vs 403 on /suggest/v2 means
            # different things for the retry strategy.
            e.msg = f"{e.msg} [url={url}]"
            raise
        try:
            if "gzip" in encoding or raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            elif "deflate" in encoding:
                try:
                    raw = zlib.decompress(raw)
                except zlib.error:
                    raw = zlib.decompress(raw, -zlib.MAX_WBITS)
        except Exception:
            pass
        return raw.decode("utf-8", errors="replace")

    def warm(self):
        """Visit Zillow homepage to establish session cookies."""
        if self._warmed:
            return
        try:
            self._get("https://www.zillow.com/")
            time.sleep(1)
            self._warmed = True
        except Exception:
            self._warmed = True  # Continue even if warm fails

    def find_zpid(self, address: str) -> tuple[str, str]:
        """
        Search Zillow for a property. Returns (zpid, url).
        Tries multiple address formats.
        """
        self.warm()
        clean = _clean(address)
        tc = _title(clean)

        # Build a list of address variants to try
        variants = [tc]
        if tc.lower() != clean.lower():
            variants.append(clean)
        # Also try without zip code
        no_zip = re.sub(r',?\s*\d{5}\s*$', '', tc).strip()
        if no_zip not in variants:
            variants.append(no_zip)

        for addr in variants:
            enc = urllib.parse.quote(addr)

            # Method A: Zillow suggest API
            try:
                suggest_url = f"https://www.zillow.com/search/suggest/v2/?q={enc}&resultType=address&sessionId=x1"
                html = self._get(suggest_url, is_json=True)
                data = json.loads(html)
                for r in data.get("results", []):
                    meta = r.get("metaData", {})
                    zpid = str(meta.get("zpid", ""))
                    hdp  = meta.get("hdpUrl", "")
                    if zpid and zpid != "0":
                        url = f"https://www.zillow.com{hdp}" if hdp and not hdp.startswith("http") else hdp
                        return zpid, url
            except Exception:
                pass

            # Method B: Zillow search page (parse zpid from results)
            try:
                slug = re.sub(r'[^\w\s-]', '', addr)
                slug = re.sub(r'\s+', '-', slug.strip())
                search_url = f"https://www.zillow.com/homes/{slug}_rb/"
                html = self._get(search_url)
                m = re.search(r'"zpid"\s*:\s*(\d+)', html)
                if m:
                    zpid = m.group(1)
                    return zpid, f"https://www.zillow.com/homedetails/{zpid}_zpid/"
            except Exception:
                pass

        return "", ""

    def fetch_details(self, zpid: str) -> dict:
        """Fetch property details page and extract __NEXT_DATA__."""
        url = f"https://www.zillow.com/homedetails/{zpid}_zpid/"
        try:
            html = self._get(url)
            m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
            if m:
                return {"_source": "nextdata", "_data": json.loads(m.group(1)), "_url": url}

            # Fall back to regex extraction from raw HTML
            z = ZillowData()
            z.source = "Zillow"
            z.zpid = zpid
            z.zillow_url = url
            for pat, field_name in [
                (r'"zestimate"\s*:\s*(\d+)',      "zestimate"),
                (r'"bedrooms"\s*:\s*(\d+)',        "bedrooms"),
                (r'"bathrooms"\s*:\s*([\d.]+)',    "bathrooms"),
                (r'"livingArea"\s*:\s*(\d+)',      "living_area"),
                (r'"yearBuilt"\s*:\s*(\d+)',       "year_built"),
                (r'"rentZestimate"\s*:\s*(\d+)',   "rent_zestimate"),
                (r'"lastSoldPrice"\s*:\s*(\d+)',   "last_sold_price"),
                (r'"homeStatus"\s*:\s*"([^"]+)"',  "listing_status"),
            ]:
                match = re.search(pat, html)
                if match:
                    val = match.group(1)
                    if field_name in ("zestimate", "rent_zestimate", "last_sold_price"):
                        setattr(z, field_name, _fmt(val) + ("/mo" if field_name == "rent_zestimate" else ""))
                    elif field_name == "listing_status":
                        setattr(z, field_name, val.replace("_", " ").title())
                    else:
                        setattr(z, field_name, val)
            return {"_source": "html_regex", "_parsed": z, "_url": url}

        except Exception as e:
            return {"_error": str(e)}


def _parse_next_data(raw: dict, url: str) -> ZillowData:
    z = ZillowData()
    z.source = "Zillow"
    z.zillow_url = url

    def _str(v):
        if isinstance(v, dict): return str(v.get("value", v.get("formattedValue", "")))
        return str(v) if v is not None else ""

    try:
        props = raw.get("props", {}).get("pageProps", {})
        comp  = props.get("componentProps", {})
        gdp   = comp.get("gdpClientCache", "")
        if isinstance(gdp, str) and gdp:
            gdp = json.loads(gdp)

        prop = {}
        for key, val in (gdp.items() if isinstance(gdp, dict) else []):
            if isinstance(val, dict) and "property" in val:
                prop = val["property"]
                break

        if not prop:
            z.error = "Could not parse Zillow property data"
            return z

        z.zpid        = str(prop.get("zpid", ""))
        addr = prop.get("address") or {}
        if isinstance(addr, dict):
            z.address = ", ".join(x for x in (
                str(addr.get("streetAddress") or "").strip(),
                str(addr.get("city") or "").strip(),
                (str(addr.get("state") or "") + " " + str(addr.get("zipcode") or "")).strip(),
            ) if x)
        elif not z.address:
            z.address = str(prop.get("streetAddress") or "")
        z.bedrooms    = _str(prop.get("bedrooms"))   if prop.get("bedrooms")   else ""
        z.bathrooms   = _str(prop.get("bathrooms"))  if prop.get("bathrooms")  else ""
        z.living_area = _str(prop.get("livingArea")) if prop.get("livingArea") else ""
        z.year_built  = _str(prop.get("yearBuilt"))  if prop.get("yearBuilt")  else ""
        z.home_type   = _str(prop.get("homeType",  ""))
        z.lot_size    = (_str(prop.get("lotAreaValue")) + " " + _str(prop.get("lotAreaUnit", "sqft"))).strip()
        hdp = prop.get("hdpUrl", "")
        z.zillow_url  = f"https://www.zillow.com{hdp}" if hdp and not hdp.startswith("http") else (hdp or url)

        zest = prop.get("zestimate")
        if zest:
            z.zestimate = _fmt(zest)
            lo = prop.get("zestimateLowPercent")
            hi = prop.get("zestimateHighPercent")
            if lo and hi:
                try:
                    z.zestimate_low  = _fmt(int(zest) * (1 - float(lo) / 100))
                    z.zestimate_high = _fmt(int(zest) * (1 + float(hi) / 100))
                except Exception: pass

        rent = prop.get("rentZestimate")
        if rent: z.rent_zestimate = _fmt(rent) + "/mo"

        z.listing_status = prop.get("homeStatus", "").replace("_", " ").title()
        if prop.get("price"):      z.listing_price  = _fmt(prop["price"])
        if prop.get("daysOnZillow") is not None: z.days_on_zillow = str(prop["daysOnZillow"])
        if prop.get("lastSoldPrice"): z.last_sold_price = _fmt(prop["lastSoldPrice"])
        z.last_sold_date = _str(prop.get("lastSoldDate") or prop.get("dateSoldString", ""))

        for h in (prop.get("priceHistory") or [])[:20]:
            if isinstance(h, dict):
                z.price_history.append({
                    "date":   _str(h.get("date", "")),
                    "price":  _fmt(h.get("price")),
                    "event":  _str(h.get("event", "")),
                    "source": _str(h.get("source", "")),
                })

        # ── Coordinates — for FEMA flood lookup ───────────────────────── #
        lat = prop.get("latitude")
        lon = prop.get("longitude")
        if lat is not None:
            try: z.latitude = str(float(lat))
            except Exception: pass
        if lon is not None:
            try: z.longitude = str(float(lon))
            except Exception: pass

        # ── resoFacts — improvements detail ───────────────────────────── #
        # resoFacts is Zillow's normalized Real Estate Standards Organization
        # facts block — heating, cooling, appliances, parking, HOA, etc.
        reso = prop.get("resoFacts") or {}
        if isinstance(reso, dict):
            def _getlist(key):
                v = reso.get(key)
                if isinstance(v, list):
                    return [str(x) for x in v if x]
                if v:
                    return [str(v)]
                return []

            z.stories              = _str(reso.get("stories", ""))
            z.architectural_style  = _str(reso.get("architecturalStyle", ""))
            z.heating              = _getlist("heating")
            z.cooling              = _getlist("cooling")
            z.appliances           = _getlist("appliances")
            z.flooring             = _getlist("flooring")
            z.foundation           = _getlist("foundationDetails") or _getlist("foundation")
            z.roof_type            = _str(reso.get("roofType", ""))
            z.exterior_features    = _getlist("exteriorFeatures")

            # Amenities
            fc = reso.get("fireplaces")
            if fc is not None:
                try: z.fireplaces_count = str(int(fc))
                except Exception: z.fireplaces_count = _str(fc)
            z.fireplace_features   = _getlist("fireplaceFeatures")
            z.patio_porch_features = _getlist("patioAndPorchFeatures")
            z.pool_features        = _getlist("poolFeatures")
            if reso.get("hasSpa") is not None:
                z.has_spa = str(reso.get("hasSpa")).lower()
            z.fencing              = _getlist("fencing")

            # Parking
            gs = reso.get("garageSpaces") or reso.get("garageParkingCapacity")
            if gs is not None:
                try: z.garage_spaces = str(int(gs))
                except Exception: z.garage_spaces = _str(gs)
            if reso.get("hasAttachedGarage") is not None:
                z.has_attached_garage = str(reso.get("hasAttachedGarage")).lower()
            if reso.get("hasCarport") is not None:
                z.has_carport = str(reso.get("hasCarport")).lower()
            cp = reso.get("carportSpaces") or reso.get("carportParkingCapacity")
            if cp is not None:
                try: z.carport_spaces = str(int(cp))
                except Exception: z.carport_spaces = _str(cp)
            z.parking_features     = _getlist("parkingFeatures")

            # HOA
            fee = reso.get("associationFee") or reso.get("hoaFee")
            if fee:
                z.hoa_fee = _fmt(fee)
            freq = (reso.get("associationFeeFrequency")
                    or reso.get("hoaFeeFrequency", ""))
            if freq:
                z.hoa_frequency = _str(freq)
            if reso.get("hasAssociation") is not None:
                z.has_hoa = str(reso.get("hasAssociation")).lower()
            elif fee:
                z.has_hoa = "true"

            # Tax (resoFacts copy — may have current-year amount)
            tax_amt = reso.get("taxAnnualAmount")
            if tax_amt:
                z.tax_annual_amount = _fmt(tax_amt)

        # ── Tax history — authoritative source for annual taxes paid ──── #
        # Each entry: {time, taxPaid, value, valueIncreaseRate, taxIncreaseRate}
        # `time` is epoch ms; `taxPaid` is the actual annual tax bill paid.
        for th in (prop.get("taxHistory") or [])[:10]:
            if not isinstance(th, dict):
                continue
            entry = {}
            t = th.get("time")
            if t:
                try:
                    from datetime import datetime as _dt
                    from datetime import timezone as _tz
                    # Epoch ms at UTC midnight Jan 1 — local time would
                    # report the previous year.
                    entry["year"] = str(_dt.fromtimestamp(int(t) / 1000, tz=_tz.utc).year)
                except Exception:
                    entry["year"] = ""
            else:
                entry["year"] = ""
            tp = th.get("taxPaid")
            if tp:
                entry["taxPaid"] = _fmt(tp)
            val = th.get("value")
            if val:
                entry["value"] = _fmt(val)
            if entry:
                z.tax_history.append(entry)

        # Most-recent tax paid is the authoritative annual-tax figure.
        # Prefer taxHistory over resoFacts.taxAnnualAmount because the
        # former has a year stamp we can report.
        if z.tax_history:
            for th in z.tax_history:  # already sorted newest-first by Zillow
                if th.get("taxPaid") and th["taxPaid"] != "$0":
                    z.tax_annual_amount = th["taxPaid"]
                    z.tax_year = th.get("year", "")
                    break
    except Exception as e:
        z.error = f"Parse error: {e}"

    return z


# ── Public entry point ─────────────────────────────────────────────────────── #

def fetch_zillow(address: str, headless: bool = True) -> ZillowData:
    """Fetch Zillow reference data using session-based HTTP. Never raises."""
    z = ZillowData()
    try:
        session = ZillowSession()
        clean = _clean(address)

        # Step 1: Find ZPID
        zpid, url = session.find_zpid(clean)
        if not zpid:
            z.error = "Property not found on Zillow"
            return z

        # Step 2: Fetch details
        raw = session.fetch_details(zpid)

        if "_error" in raw:
            z.error = raw["_error"]
            return z

        # Step 3: Parse
        src = raw.get("_source", "")
        if src == "nextdata":
            z = _parse_next_data(raw["_data"], raw.get("_url", url))
        elif src == "html_regex":
            z = raw["_parsed"]
        else:
            z.error = "No parseable data found"
            return z

        if not z.zpid:   z.zpid = zpid
        if not z.zillow_url: z.zillow_url = url

    except Exception as e:
        z.error = str(e)

    return z

# ── Result validation ──────────────────────────────────────────────────── #

def _has_data(z) -> bool:
    """True when a ZillowData carries real property facts, not just a ZPID.
    A bot-challenge page still yields a ZPID via the regex fallback."""
    return bool(z) and not z.error and bool(
        z.zestimate or z.bedrooms or z.living_area or z.year_built)


def _house_number(address: str) -> str:
    m = re.match(r"\s*(\d+)", address or "")
    return m.group(1) if m else ""


def _same_house(requested: str, z) -> bool:
    """
    Guard against Zillow resolving to a different property (the search page
    fallback takes the first zpid on the page, which can be a nearby
    listing). Only rejects when both house numbers are known and differ.
    """
    want = _house_number(requested)
    got = _house_number(getattr(z, "address", ""))
    return not (want and got and want != got)


def _accept(address: str, z, log) -> bool:
    if not _has_data(z):
        return False
    if not _same_house(address, z):
        log(f"REJECTED zpid={z.zpid}: Zillow address {z.address!r} "
            f"doesn't match {address!r}")
        return False
    return True


# ── Playwright fallback (used only if HTTP method fails) ──────────────── #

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


def _playwright_fallback(address: str) -> ZillowData:
    """Playwright fallback — only runs if HTTP method fails."""
    z = ZillowData()
    z.source = "Zillow"

    chromium = _find_chromium()
    if not chromium:
        z.error = "HTTP method failed and Chromium not found"
        return z

    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        z.error = f"Playwright unavailable: {e}"
        return z

    clean = _clean(address)
    tc = _title(clean)
    slug = re.sub(r'[^\w\s-]', '', tc)
    slug = re.sub(r'\s+', '-', slug.strip())

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=chromium, headless=True,
                args=["--no-sandbox", "--disable-blink-features=AutomationControlled"])
            ctx = browser.new_context(
                user_agent=ZillowSession.UA,
                viewport={"width": 1280, "height": 800}, locale="en-US",
                timezone_id="America/New_York")
            ctx.add_init_script("""
                Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
                Object.defineProperty(navigator, 'plugins', {get: () => [1,2,3,4,5]});
            """)
            page = ctx.new_page()
            try:
                search_url = f"https://www.zillow.com/homes/{slug}_rb/"
                # networkidle gives anti-bot challenges time to clear and JS
                # time to render; fall back to domcontentloaded if idle never
                # settles (some Zillow pages keep fetching indefinitely).
                try:
                    page.goto(search_url, wait_until="networkidle", timeout=30000)
                except Exception:
                    page.goto(search_url, wait_until="domcontentloaded", timeout=25000)
                time.sleep(8)   # was 4 — Zillow's PX anti-bot can take 5-7s
                current = page.url
                html = page.content()
                zpid = ""
                m = re.search(r'/(\d+)_zpid/', current)
                if m: zpid = m.group(1)
                else:
                    m = re.search(r'"zpid"\s*:\s*(\d+)', html)
                    if m: zpid = m.group(1)
                if not zpid:
                    z.error = "Property not found on Zillow (Playwright fallback)"
                    return z
                detail_url = f"https://www.zillow.com/homedetails/{zpid}_zpid/"
                z.zpid = zpid
                z.zillow_url = detail_url
                if zpid not in current:
                    try:
                        page.goto(detail_url, wait_until="networkidle", timeout=30000)
                    except Exception:
                        page.goto(detail_url, wait_until="domcontentloaded", timeout=25000)
                    time.sleep(6)   # was 3 — detail page runs PX too
                    html = page.content()
                nd = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
                if nd:
                    try:
                        parsed = _parse_next_data(json.loads(nd.group(1)), detail_url)
                        if parsed.zestimate or parsed.bedrooms:
                            return parsed
                    except Exception:
                        pass
                z.error = "Playwright loaded page but could not parse Zillow data"
            finally:
                browser.close()
    except Exception as e:
        z.error = f"Playwright error: {e}"
    return z


# Wrap fetch_zillow to add cache-first lookup + Playwright fallback
_original_fetch_zillow = fetch_zillow

def _fetch_details_by_zpid(zpid: str, address: str) -> ZillowData:
    """
    Fetch a Zillow property by a known ZPID.

    Important: we DON'T go straight to the homedetails URL. Zillow's anti-bot
    protection blocks "cold" homedetails hits (no session context) with 403
    Forbidden. Instead we simulate a human browsing sequence:

        homepage → search page for this address → homedetails

    This is the same number of HTTP requests as the uncached flow — the only
    thing the cache saves is parsing the suggest API response. But it's
    dramatically more reliable (search-originated visits look human).
    """
    import random
    session = ZillowSession()
    session.warm()                           # homepage → gets cookies

    # Simulate the user searching for this address. We don't actually care
    # what the search page returns — we just need Zillow to see the request
    # pattern. Use the same slug the uncached flow uses.
    try:
        tc = _title(_clean(address))
        slug = re.sub(r'[^\w\s-]', '', tc)
        slug = re.sub(r'\s+', '-', slug.strip())
        time.sleep(0.3 + random.random() * 0.5)   # small humanlike pause
        session._get(f"https://www.zillow.com/homes/{slug}_rb/")
    except Exception:
        pass  # non-fatal — still try direct fetch below

    time.sleep(0.5 + random.random() * 0.7)      # pause before "clicking" through

    raw = session.fetch_details(zpid)
    url = f"https://www.zillow.com/homedetails/{zpid}_zpid/"
    if "_error" in raw:
        z = ZillowData()
        z.error = raw["_error"]
        return z
    src = raw.get("_source", "")
    if src == "nextdata":
        return _parse_next_data(raw["_data"], raw.get("_url", url))
    if src == "html_regex":
        return raw["_parsed"]
    z = ZillowData()
    z.error = "No parseable data found via cached ZPID"
    return z


def fetch_zillow(address: str, headless: bool = True) -> ZillowData:
    """Fetch Zillow data. Order of operations:
      1. Check the persistent ZPID cache. On hit, go straight to homedetails.
      2. If cache miss (or cached fetch failed), try the HTTP suggest/search path.
      3. If that fails too, fall back to Playwright.
    Cache successful ZPIDs so future lookups skip the search entirely.
    Writes debug info to %TEMP%\\aap_zillow_debug.log."""
    import os, tempfile
    from . import zpid_cache

    log_path = os.path.join(tempfile.gettempdir(), "aap_zillow_debug.log")
    def log(msg):
        try:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception: pass

    log(f"=== fetch_zillow start: {address!r}")

    # ── Step 0: Check ZPID cache (skip search step if known) ──────────── #
    cached = zpid_cache.lookup(address)
    if cached:
        cached_zpid, cached_url = cached
        log(f"cache HIT: zpid={cached_zpid}")
        try:
            z = _fetch_details_by_zpid(cached_zpid, address)
            if _accept(address, z, log):
                if not z.zpid:      z.zpid = cached_zpid
                if not z.zillow_url: z.zillow_url = cached_url
                log(f"cache PATH success: zpid={z.zpid}, zestimate={z.zestimate}, bd={z.bedrooms}")
                return z
            log(f"cached ZPID didn't yield data (error={z.error if z else 'None'}); falling through to search")
            if z and _has_data(z) and not _same_house(address, z):
                zpid_cache.forget(address)   # cached ZPID points at another house
        except Exception as e:
            log(f"cache PATH exception: {e}")
        # Don't auto-invalidate yet — the search step might succeed and confirm
        # the same ZPID, or find a new one (home re-listed under a new ID).
    else:
        log("cache MISS")

    # ── Step 1: HTTP method (suggest API + search page) ───────────────── #
    try:
        z = _original_fetch_zillow(address, headless=headless)
        if _accept(address, z, log):
            log(f"HTTP success: zpid={z.zpid}, zestimate={z.zestimate}, bd={z.bedrooms}")
            if z.zpid:
                zpid_cache.remember(address, z.zpid, z.zillow_url)
                log(f"cache UPDATED for this address → {z.zpid}")
            return z
        log(f"HTTP returned error/empty: {z.error if z else 'None'}")
    except Exception as e:
        log(f"HTTP method exception: {e}")

    # ── Step 2: Playwright fallback ───────────────────────────────────── #
    log("Falling back to Playwright...")
    try:
        z = _playwright_fallback(address)
        if _accept(address, z, log):
            log(f"Playwright success: zpid={z.zpid}, zestimate={z.zestimate}")
            if z.zpid:
                zpid_cache.remember(address, z.zpid, z.zillow_url)
                log(f"cache UPDATED for this address → {z.zpid}")
            return z
        log(f"Playwright returned: error={z.error if z else 'None'}")
    except Exception as e:
        log(f"Playwright exception: {e}")

    # ── Step 3: Cooldown + one-shot retry of HTTP path ────────────────── #
    # All three paths failed — Zillow is likely rate-limiting this session.
    # Wait out the immediate cooldown window and try one more time. This
    # costs ~30s of user wait in the worst case but dramatically improves
    # success rate on transient blocks. Only runs when everything else has
    # already failed, so the happy path is unchanged.
    log("All paths failed; sleeping 30s then retrying HTTP once...")
    try:
        time.sleep(30)
        z = _original_fetch_zillow(address, headless=headless)
        if _accept(address, z, log):
            log(f"HTTP retry success: zpid={z.zpid}, zestimate={z.zestimate}")
            if z.zpid:
                zpid_cache.remember(address, z.zpid, z.zillow_url)
                log(f"cache UPDATED for this address → {z.zpid}")
            return z
        log(f"HTTP retry failed: {z.error if z else 'None'}")
        if z and not z.error:
            # Never hand back unverified / empty data as a success.
            z = ZillowData(error="Zillow returned no usable data for this address"
                           if _same_house(address, z) else
                           f"Zillow matched a different property ({z.address})")
        return z
    except Exception as e:
        log(f"HTTP retry exception: {e}")
        z = ZillowData()
        z.error = str(e)
        return z
