"""
qPublic county harvester v3 — RUN THIS ON YOUR MACHINE (needs real internet).

v3 exists because v2's diagnostics proved the blocker is Cloudflare bot
protection, not qPublic itself (60 of 61 captured pages were "Just a
moment..." challenges). v3 changes the game:

  * ONE persistent real-Chrome session for the entire run (v2 launched a
    fresh browser per county, discarding clearance 61 times). Cloudflare
    clearance earned once persists for every county — and across re-runs.
  * The browser window is VISIBLE. If Cloudflare shows a verification,
    the script pauses and tells you — click the checkbox in the window
    and it continues automatically. Usually needed at most once.
  * Discovery now scrapes qPublic's own county directory (homepage ->
    Florida -> county links), so we learn the TRUE list of qPublic
    counties instead of guessing app names. Name-guess ladder remains as
    fallback.
  * Search uses the real form structure (from the one page v2 captured):
    fill input[id$="txtName"], click its panel's btnSearch postback
    anchor. Plain Enter never worked — now we know why.
  * Human-ish pacing between counties.

Output:  qpublic_harvest/   (HTML samples + manifest.json + harvest.log)
         qpublic_harvest.zip  <- SEND THIS FILE BACK

Usage (from the pao_app folder; Chrome can stay open, we use our own profile):
    python harvest_counties.py                 # all remaining counties
    python harvest_counties.py --only bay,monroe,citrus   # subset / retry

Re-running skips counties whose datasheet is already saved.
"""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import sys
import time
from urllib.parse import urljoin

from duval_pao.adapters.qpublic import QPublicAdapter

QPUBLIC_HOME = "https://qpublic.schneidercorp.com/"
QPUBLIC = "https://qpublic.schneidercorp.com/Application.aspx"
BEACON  = "https://beacon.schneidercorp.com/Application.aspx"

CANDIDATES = [
    "Baker", "Bay", "Bradford", "Brevard", "Broward", "Calhoun", "Charlotte",
    "Citrus", "Collier", "Columbia", "DeSoto", "Dixie", "Escambia",
    "Franklin", "Gadsden", "Gilchrist", "Glades", "Gulf", "Hamilton",
    "Hardee", "Hendry", "Hernando", "Highlands", "Hillsborough", "Holmes",
    "Indian River", "Jackson", "Jefferson", "Lafayette", "Lake", "Lee",
    "Leon", "Liberty", "Madison", "Manatee", "Marion", "Martin",
    "Miami-Dade", "Monroe", "Nassau", "Okaloosa", "Okeechobee", "Orange",
    "Osceola", "Palm Beach", "Pasco", "Pinellas", "Polk", "Putnam",
    "St. Lucie", "Santa Rosa", "Sarasota", "Seminole", "Sumter", "Suwannee",
    "Taylor", "Union", "Volusia", "Wakulla", "Walton", "Washington",
]

# Confirmed AppID/LayerID from run 1 — direct entry, skip discovery.
# (walton corrected to the Real Property layer; run 1 hit the Tangible one)
KNOWN_APPS = {
    "bay": ("834", "15170"),
    "calhoun": ("829", "15004"),
    "dixie": ("867", "16385"),
    "franklin": ("816", "14540"),
    "gadsden": ("814", "14537"),
    "gilchrist": ("820", "15174"),
    "glades": ("818", "14562"),
    "gulf": ("819", "15077"),
    "hamilton": ("817", "14544"),
    "hardee": ("813", "14471"),
    "hendry": ("1105", "27399"),
    "holmes": ("821", "14700"),
    "indianriver": ("1109", "27749"),
    "jackson": ("851", "15884"),
    "jefferson": ("866", "16381"),
    "liberty": ("828", "15003"),
    "madison": ("911", "17548"),
    "monroe": ("605", "9946"),
    "okaloosa": ("855", "31795"),
    "sumter": ("1207", "36593"),
    "taylor": ("792", "11749"),
    "wakulla": ("836", "15205"),
    "walton": ("835", "15172"),
    "washington": ("896", "16944"),
}

OUT_DIR = "qpublic_harvest"
SEARCH_TERMS = ["SMITH", "JOHNSON"]

CHALLENGE_MARKERS = ("Just a moment", "cf_chl", "challenge-platform",
                     "Checking your browser", "turnstile",
                     "cf-browser-verification")


def code_of(name: str) -> str:
    return re.sub(r"[^a-z]", "", name.lower())


def app_name_of(name: str) -> str:
    return re.sub(r"[^A-Za-z]", "", name) + "CountyFL"


def log_line(msg: str):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        with open(os.path.join(OUT_DIR, "harvest.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def page_text_safe(page) -> str:
    try:
        return page.content()
    except Exception:
        return ""


def is_challenged(page) -> bool:
    c = page_text_safe(page)
    return any(m in c for m in CHALLENGE_MARKERS)


def clearance_gate(page, plog, max_wait: float = 240) -> bool:
    """If Cloudflare is challenging, ask the human to click it and wait."""
    if not is_challenged(page):
        return True
    plog("*" * 56)
    plog("*  CLOUDFLARE CHECK — click the verification box in the  *")
    plog("*  browser window. The script continues automatically.   *")
    plog("*" * 56)
    deadline = time.time() + max_wait
    while time.time() < deadline:
        time.sleep(2)
        if not is_challenged(page):
            plog("verification cleared — continuing")
            time.sleep(1.5)
            return True
    plog("verification was not cleared in time")
    return False


def smart_goto(page, url: str, plog) -> bool:
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
    except Exception as e:
        plog(f"load failed: {str(e)[:90]}")
        return False
    time.sleep(1.0)
    if not clearance_gate(page, plog):
        return False
    QPublicAdapter._accept_disclaimer(page, lambda m: plog(m))
    time.sleep(0.8)
    # disclaimer click can itself trigger a challenge on navigation
    clearance_gate(page, plog)
    return True


def extract_ids(text: str) -> dict:
    out = {}
    m = re.search(r"AppID=(\d+)", text)
    if m:
        out["app_id"] = m.group(1)
    m = re.search(r"LayerID=(\d+)", text)
    if m:
        out["layer_id"] = m.group(1)
    return out


def datasheet_bits(url: str) -> dict:
    out = {}
    m = re.search(r"PageID=(\d+)", url)
    if m:
        out["datasheet_page_id"] = m.group(1)
    m = re.search(r"KeyValue=([^&]+)", url)
    if m:
        out["parcel"] = m.group(1)
    return out


def first_datasheet_href(page) -> str | None:
    try:
        links = page.query_selector_all('a[href*="KeyValue="]')
    except Exception:
        return None
    best = None
    for a in links:
        href = a.get_attribute("href") or ""
        if "PageTypeID=4" in href:
            return href
        if best is None and href and "javascript:" not in href:
            best = href
    return best


def poll_for_result(page, seconds: float) -> str | None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if "PageTypeID=4" in page.url:
            return page.url
        href = first_datasheet_href(page)
        if href:
            return href
        time.sleep(0.5)
    return None


def do_search(page, term: str, plog) -> str | None:
    """Drive the real qPublic search form: owner-name input + its panel's
    btnSearch postback anchor."""
    # Hop to Real Property Search if we landed on a Tangible/other page.
    try:
        rp = page.query_selector('a:has-text("Real Property Search")')
        if rp and rp.is_visible():
            plog("hopping to Real Property Search")
            rp.click()
            time.sleep(2.0)
            clearance_gate(page, plog)
            QPublicAdapter._accept_disclaimer(page, lambda m: plog(m))
    except Exception:
        pass

    # Primary: owner-name panel.
    try:
        name_in = page.query_selector('input[id$="txtName"]')
        if name_in and name_in.is_visible():
            name_in.fill(term)
            btn = None
            iid = name_in.get_attribute("id") or ""
            if iid:
                btn = page.query_selector("#" + iid.replace("txtName", "btnSearch"))
            if btn is None:
                btn = page.query_selector('a[id$="btnSearch"]')
            if btn:
                plog(f"owner search '{term}' via btnSearch postback")
                btn.click()
                hit = poll_for_result(page, 10.0)
                if hit:
                    return hit
    except Exception as e:
        plog(f"owner-search error: {str(e)[:80]}")

    # Fallback: generic — first visible inputs, Enter, then any search button.
    try:
        boxes = [b for b in page.query_selector_all('input[type="text"]')
                 if b.is_visible()][:3]
    except Exception:
        boxes = []
    for box in boxes:
        try:
            box.fill(term)
            box.press("Enter")
        except Exception:
            continue
        hit = poll_for_result(page, 4.0)
        if hit:
            return hit
        for sel in ('a[id$="btnSearch"]', 'input[type="submit"]',
                    'button:has-text("Search")'):
            try:
                b = page.query_selector(sel)
                if b and b.is_visible():
                    b.click()
                    hit = poll_for_result(page, 6.0)
                    if hit:
                        return hit
            except Exception:
                continue
    return None


def norm_text(t: str) -> str:
    t = re.sub(r"[^a-z]", "", t.lower())
    for kill in ("propertyappraiser", "countyfl", "county", "florida", "fl"):
        t = t.replace(kill, "")
    return t


def scrape_directory(page, plog) -> dict:
    """Scrape qPublic's own state/county directory to learn true county
    app links. Returns {normalized_name: absolute_url}."""
    plog("directory: opening qPublic home (a Cloudflare check may appear ONCE here)")
    if not smart_goto(page, QPUBLIC_HOME, plog):
        return {}
    try:
        fl = page.query_selector('a:has-text("Florida")')
        if fl and fl.is_visible():
            fl.click()
            time.sleep(2.5)
            clearance_gate(page, plog)
    except Exception:
        pass
    links = {}
    try:
        for a in page.query_selector_all('a[href*="Application.aspx"]'):
            href = a.get_attribute("href") or ""
            text = (a.inner_text() or "").strip()
            if "AppID=" in href and text:
                links[norm_text(text)] = urljoin(page.url, href)
    except Exception:
        pass
    if links:
        plog(f"directory: found {len(links)} county app links")
        try:
            with open(os.path.join(OUT_DIR, "directory.json"), "w",
                      encoding="utf-8") as f:
                json.dump(links, f, indent=2)
        except Exception:
            pass
    else:
        plog("directory: no app links found — saving homepage for diagnosis")
        try:
            with open(os.path.join(OUT_DIR, "directory_debug.html"), "w",
                      encoding="utf-8") as f:
                f.write(page_text_safe(page))
        except Exception:
            pass
    return links


def discover(page, name: str, code: str, entry: dict, directory: dict,
             plog) -> int:
    attempts = []
    if code in KNOWN_APPS:
        a, l = KNOWN_APPS[code]
        attempts.append(("known", f"{QPUBLIC}?AppID={a}&LayerID={l}&PageTypeID=2"))
    # Directory hit?
    for key, url in directory.items():
        if key == code or code in key or key in code:
            attempts.append(("directory", url))
            break
    attempts.append(("qpublic-name",
                     f"{QPUBLIC}?App={app_name_of(name)}&Layer=Parcels&PageType=Search"))
    attempts.append(("legacy-portal", f"https://qpublic.net/fl/{code}/"))
    attempts.append(("beacon-name",
                     f"{BEACON}?App={app_name_of(name)}&Layer=Parcels&PageType=Search"))

    max_len = 0
    for label, url in attempts:
        plog(f"discovery [{label}] {url[:100]}")
        if not smart_goto(page, url, plog):
            continue
        content = page_text_safe(page)
        max_len = max(max_len, len(content))

        if label == "legacy-portal":
            m = re.search(
                r"https?://(?:qpublic|beacon)\.schneidercorp\.com/Application\.aspx\?[^\"'\s<>]+",
                content)
            if not m:
                continue
            target = m.group(0).replace("&amp;", "&")
            plog(f"  legacy portal links to {target[:100]}")
            if not smart_goto(page, target, plog):
                continue
            content = page_text_safe(page)
            max_len = max(max_len, len(content))

        ids = extract_ids(page.url)
        if "app_id" not in ids:
            ids.update(extract_ids(content))
        if "app_id" in ids and not is_challenged(page):
            entry.update(ids)
            entry["entry_via"] = label
            plog(f"  -> AppID={ids.get('app_id')} LayerID={ids.get('layer_id','?')} via {label}")
            return max_len
    return max_len


def harvest_county(page, name: str, directory: dict) -> dict:
    code = code_of(name)
    entry = {"code": code, "county": name, "app_name": app_name_of(name),
             "status": "", "note": ""}
    html_path = os.path.join(OUT_DIR, f"{code}.html")
    if os.path.exists(html_path):
        entry["status"] = "ok"
        entry["note"] = "cached from previous run"
        entry["html_file"] = f"{code}.html"
        log_line(f"{name}: already harvested — skipping")
        return entry

    def plog(msg):
        log_line(f"{name}: {msg}")

    def save_debug(suffix: str):
        try:
            with open(os.path.join(OUT_DIR, f"{code}_{suffix}.html"),
                      "w", encoding="utf-8") as f:
                f.write(page_text_safe(page))
            plog(f"saved {code}_{suffix}.html for diagnosis")
        except Exception:
            pass

    try:
        max_len = discover(page, name, code, entry, directory, plog)

        if "app_id" not in entry:
            if is_challenged(page):
                entry["status"] = "blocked_by_cloudflare"
                entry["note"] = "could not get past the verification for this county"
                plog("still challenged — try this county again with --only")
            elif max_len < 2000:
                entry["status"] = "load_blocked_or_error"
                entry["note"] = f"pages nearly empty (max len={max_len}) — network issue"
            else:
                entry["status"] = "not_qpublic"
                entry["note"] = "no Schneider app via directory, name, legacy, or Beacon — custom site"
                plog("NOT on qPublic/Beacon — custom platform")
                save_debug("landing")
            return entry

        href = None
        if "PageTypeID=4" in page.url:
            href = page.url
        else:
            for term in SEARCH_TERMS:
                href = do_search(page, term, plog)
                if href:
                    break

        if not href:
            entry["status"] = "search_failed"
            entry["note"] = "app reached but no result link — search page saved"
            plog("search failed — saving search page")
            save_debug("searchpage")
            return entry

        dest = urljoin(page.url, href)
        plog(f"opening datasheet {dest[:110]}")
        if not smart_goto(page, dest, plog):
            entry["status"] = "error"
            entry["note"] = "datasheet navigation failed"
            return entry
        try:
            page.wait_for_selector("text=Summary", timeout=5000)
        except Exception:
            pass

        html = page_text_safe(page)
        entry.update(datasheet_bits(page.url))
        if "datasheet_page_id" not in entry:
            entry.update(datasheet_bits(dest))

        if is_challenged(page):
            entry["status"] = "blocked_by_cloudflare"
            entry["note"] = "datasheet hidden behind verification"
            save_debug("datasheet_challenge")
            return entry
        marker_ok = ('class="module' in html) or ("Parcel" in html)
        if len(html) < 20000 or not marker_ok:
            entry["status"] = "datasheet_unverified"
            entry["note"] = f"page captured but looks wrong (len={len(html)})"
        else:
            entry["status"] = "ok"
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(html)
        entry["html_file"] = f"{code}.html"
        plog(f"saved {code}.html (len={len(html)}, "
             f"PageID={entry.get('datasheet_page_id','?')}, "
             f"parcel={entry.get('parcel','?')})")
        return entry
    except Exception as e:
        entry["status"] = "error"
        entry["note"] = f"{type(e).__name__}: {str(e)[:140]}"
        log_line(f"{name}: ERROR {entry['note']}")
        return entry


def open_session(pw):
    """One persistent, visible, real-Chrome session for the whole run."""
    profile = os.path.join(
        os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
        "AAP", "harvest_profile")
    os.makedirs(profile, exist_ok=True)
    args = ["--disable-blink-features=AutomationControlled"]
    for channel in ("chrome", "msedge", None):
        try:
            kwargs = dict(headless=False, args=args, viewport={"width": 1280, "height": 950})
            if channel:
                kwargs["channel"] = channel
            else:
                exe = QPublicAdapter._find_chromium()
                if exe:
                    kwargs["executable_path"] = exe
            ctx = pw.chromium.launch_persistent_context(profile, **kwargs)
            log_line(f"browser session: {channel or 'bundled chromium'} "
                     f"(profile: {profile})")
            return ctx
        except Exception as e:
            log_line(f"could not launch {channel or 'chromium'}: {str(e)[:80]}")
    raise RuntimeError("No usable browser found (Chrome/Edge/Chromium)")


def main():
    args = sys.argv[1:]
    only = None
    for a in args:
        if a.startswith("--only"):
            val = a.split("=", 1)[1] if "=" in a else ""
            if not val:
                i = args.index(a)
                if i + 1 < len(args):
                    val = args[i + 1]
            only = {s.strip().lower() for s in val.split(",") if s.strip()}

    counties = [c for c in CANDIDATES if only is None or code_of(c) in only]
    if not counties:
        print("No counties matched --only filter.")
        return 2

    os.makedirs(OUT_DIR, exist_ok=True)
    print(f"Harvesting {len(counties)} counties -> ./{OUT_DIR}/")
    print("A browser window will open and STAY OPEN for the whole run.")
    print("If a Cloudflare verification appears, click it — the script waits.\n")

    from playwright.sync_api import sync_playwright
    results = []
    with sync_playwright() as pw:
        ctx = open_session(pw)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(6000)

        directory = scrape_directory(page, lambda m: log_line(f"setup: {m}")) \
            if any(code_of(c) not in KNOWN_APPS for c in counties) else {}

        for i, name in enumerate(counties, 1):
            print(f"--- [{i}/{len(counties)}] {name} " + "-" * 30)
            try:
                results.append(harvest_county(page, name, directory))
            except Exception as e:
                log_line(f"{name}: fatal {type(e).__name__} — recreating page")
                try:
                    page = ctx.new_page()
                    page.set_default_timeout(6000)
                except Exception:
                    break
            time.sleep(random.uniform(2.5, 6.0))
        try:
            ctx.close()
        except Exception:
            pass

    manifest_path = os.path.join(OUT_DIR, "manifest.json")
    prior = {}
    if os.path.exists(manifest_path):
        try:
            for e in json.load(open(manifest_path, encoding="utf-8")):
                prior[e.get("code")] = e
        except Exception:
            pass
    for e in results:
        prior[e["code"]] = e
    merged = sorted(prior.values(), key=lambda e: e.get("county", ""))
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(merged, f, indent=2)

    ok = [e for e in merged if e["status"] == "ok"]
    notq = [e for e in merged if e["status"] == "not_qpublic"]
    other = [e for e in merged if e["status"] not in ("ok", "not_qpublic")]
    print("\n" + "=" * 60)
    print(f"  OK (datasheet captured) : {len(ok)}")
    print(f"  Not on qPublic (custom) : {len(notq)}"
          + (f"  ({', '.join(e['county'] for e in notq)})" if notq else ""))
    print(f"  Needs attention         : {len(other)}"
          + (f"  ({', '.join(e['county'] for e in other)})" if other else ""))
    print("=" * 60)

    zip_base = os.path.abspath("qpublic_harvest")
    shutil.make_archive(zip_base, "zip", OUT_DIR)
    print(f"\nDone. SEND THIS FILE: {zip_base}.zip")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
