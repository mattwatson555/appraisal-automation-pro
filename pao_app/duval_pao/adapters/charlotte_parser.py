"""
Charlotte County PAO parser (ccappraiser.com)
=============================================
Parses the classic-ASP record page `Show_Parcel.asp?acct=...&gen=T&...`
and the `RPSearchQuery.asp` results page. Plain HTTP — no Playwright.

Page anatomy (verified live June 2026):
  <h1>Property Record Information for {acct}</h1>
  Owner: block        name line(s) <br> street <br> "CITY, FL ZIP"
  Property Location   "Property Address:" / "Property City & Zip:" pairs
  General Parcel Information   <strong>Label:</strong></div><div>value pairs
                      (Taxing District, Current Use, Zoning Code, Map Number,
                       Section/Township/Range, Waterfront, SOH Base Year)
  Sales Information   table: Date / Book/Page / Instrument Number /
                      Selling Price / Sales code (IMPROVED|VACANT|VAC-MULTI)
                      / Qualification code
  FEMA Flood Zone     table (not modeled yet — FEMA enrichment is separate)
  Certified Tax Roll Values  rows x County/City/School/Other columns
  Land Information    Line/Description/Land Use/Zoning/Unit Type/Units/
                      Acreage/Land Value
  Land Improvement Information  Code/Description/Size/Year Built
  Building Information  Building Number/Description/Quality/Building Use/
                      Year Built/Floors/Rooms/Bedrooms/Plumbing Fixtures/
                      Area/AC Area/Total Area      <- PAO BEDROOMS
  Building Component Information  per-building Exterior Walls / Roofing /
                      Heating-Cooling / Floor Cover + appendages
  Legal Description   Short Legal + Long Legal
"""
from __future__ import annotations

import re
from datetime import datetime

from bs4 import BeautifulSoup

from ..models.property import (
    BuildingDetail,
    BuildingFeature,
    LandRecord,
    PropertyRecord,
    SaleRecord,
    ValueSummary,
)


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\u00a0", " ")).strip()


def _money_to_int(s: str) -> int:
    try:
        return int(re.sub(r"[^\d]", "", s) or 0)
    except ValueError:
        return 0


def _table_by_caption(soup, pattern: str):
    for tbl in soup.find_all("table"):
        cap = tbl.find("caption")
        if cap is not None and re.search(pattern, _clean(cap.get_text()), re.I):
            return tbl
    return None


def _table_by_header(soup, *needles: str):
    for tbl in soup.find_all("table"):
        hdr = " | ".join(_clean(th.get_text()).lower() for th in tbl.find_all("th"))
        if hdr and all(n in hdr for n in needles):
            return tbl
    return None


def _grid(tbl) -> tuple[list[str], list[list[str]]]:
    hdr = [_clean(th.get_text(" ", strip=True)).lower() for th in tbl.find_all("th")]
    rows = []
    for tr in tbl.find_all("tr"):
        tds = tr.find_all("td")
        if tds:
            rows.append([_clean(td.get_text(" ", strip=True)) for td in tds])
    return hdr, rows


def _col(hdr: list[str], row: list[str], *needles: str) -> str:
    for n in needles:
        for i, h in enumerate(hdr):
            if h == n and i < len(row):
                return row[i]
    for n in needles:
        for i, h in enumerate(hdr):
            if n in h and i < len(row):
                return row[i]
    return ""


_NOISE_LINES = {"online address change", "view map", "try tax estimator"}


def parse_charlotte_record(html: str, source_url: str = "") -> PropertyRecord:
    soup = BeautifulSoup(html, "html.parser")

    acct = ""
    h1 = soup.find("h1")
    if h1 is not None:
        m = re.search(r"Property Record Information for\s+(\S+)", h1.get_text())
        if m:
            acct = m.group(1).strip()

    # ── Owner block ──────────────────────────────────────────────────── #
    owner = mail_addr = mail_csz = ""
    for h2 in soup.find_all("h2"):
        if _clean(h2.get_text()).lower().startswith("owner"):
            blk = h2.find_next_sibling("div")
            if blk is not None:
                lines = [_clean(x) for x in blk.get_text("\n").split("\n")]
                lines = [x for x in lines if x and x.lower() not in _NOISE_LINES]
                csz_i = next((i for i, x in enumerate(lines)
                              if re.search(r",\s*[A-Z]{2}\s+\d{5}", x)), -1)
                if csz_i >= 1:
                    mail_csz = lines[csz_i]
                    mail_addr = lines[csz_i - 1]
                    owner = ", ".join(lines[:csz_i - 1])
                elif lines:
                    owner = lines[0]
            break

    # ── Property location ────────────────────────────────────────────── #
    site_addr = site_csz = ""
    for st in soup.find_all("strong"):
        label = _clean(st.get_text()).rstrip(":").lower()
        if label == "property address":
            nxt = st.find_parent("div")
            nxt = nxt.find_next_sibling("div") if nxt is not None else None
            if nxt is not None:
                site_addr = _clean(nxt.get_text(" ", strip=True))
        elif label.startswith("property city"):
            nxt = st.find_parent("div")
            nxt = nxt.find_next_sibling("div") if nxt is not None else None
            if nxt is not None:
                raw = _clean(nxt.get_text(" ", strip=True))
                m = re.match(r"^(.+?)\s+(\d{5})$", raw)
                site_csz = f"{m.group(1)}, FL {m.group(2)}" if m else raw

    # ── General Parcel Information label/value pairs ─────────────────── #
    info: dict[str, str] = {}
    for st in soup.find_all("strong"):
        label = _clean(st.get_text()).rstrip(":").lower()
        parent = st.find_parent("div")
        if not label or parent is None:
            continue
        sib = parent.find_next_sibling("div")
        if sib is not None and label not in info:
            info[label] = _clean(sib.get_text(" ", strip=True))

    use_desc = info.get("current use", "")
    zoning = info.get("zoning code", "")
    map_no = info.get("map number", "")

    # ── Sales ─────────────────────────────────────────────────────────── #
    sales: list[SaleRecord] = []
    st_tbl = _table_by_header(soup, "selling price")
    if st_tbl is not None:
        hdr, rows = _grid(st_tbl)
        for r in rows:
            date = _col(hdr, r, "date")
            if not re.match(r"\d{1,2}/\d{1,2}/\d{4}", date):
                continue
            scode = _col(hdr, r, "sales code").upper()
            vi = "I" if scode.startswith("IMPROVED") else ("V" if scode.startswith("VAC") else "")
            sales.append(
                SaleRecord(
                    book_page=_col(hdr, r, "book/page", "book"),
                    sale_date=date,
                    sale_price=_col(hdr, r, "selling price"),
                    deed_type="",
                    qualified=_col(hdr, r, "qualification"),
                    vacant_improved=vi,
                )
            )

    # ── Certified values (County column) ─────────────────────────────── #
    just = assessed = taxable = ""
    vt = _table_by_caption(soup, r"certified tax roll values")
    if vt is not None:
        for tr in vt.find_all("tr"):
            tds = tr.find_all("td")
            if len(tds) < 2:
                continue
            label = _clean(tds[0].get_text(" ", strip=True)).lower()
            county_val = _clean(tds[1].get_text(" ", strip=True))
            if label.startswith("certified just value"):
                just = county_val
            elif label.startswith("certified assessed value"):
                assessed = county_val
            elif label.startswith("certified taxable value"):
                taxable = county_val

    # ── Land ──────────────────────────────────────────────────────────── #
    land: list[LandRecord] = []
    land_total = 0
    acre_total = 0.0
    lt = _table_by_caption(soup, r"^land information$")
    if lt is not None:
        hdr, rows = _grid(lt)
        for r in rows:
            lu = _col(hdr, r, "land use")
            desc = _col(hdr, r, "description")
            if not (lu or desc):
                continue
            val = _col(hdr, r, "land value")
            land_total += _money_to_int(val)
            try:
                acre_total += float(_col(hdr, r, "acreage") or 0)
            except ValueError:
                pass
            land.append(
                LandRecord(
                    line=_col(hdr, r, "line") or str(len(land) + 1),
                    code=lu,
                    use_description=desc,
                    zoning=_col(hdr, r, "zoning"),
                    front="",
                    depth="",
                    category="",
                    land_units=_col(hdr, r, "units"),
                    land_type=_col(hdr, r, "unit type"),
                    land_value=val,
                )
            )
    land_value = f"${land_total:,}" if land_total else ""
    total_area = (f"{acre_total:g}" if acre_total else "")

    values = ValueSummary(
        total_building_value_certified="", total_building_value_progress="",
        extra_feature_value_certified="", extra_feature_value_progress="",
        land_value_market_certified=land_value, land_value_market_progress="",
        just_value_certified=just, just_value_progress="",
        assessed_value_certified=assessed, assessed_value_progress="",
        taxable_value_certified=taxable,
    )

    # ── Buildings ─────────────────────────────────────────────────────── #
    buildings: list[BuildingDetail] = []
    bt = _table_by_caption(soup, r"^building information$")
    if bt is not None:
        hdr, rows = _grid(bt)
        for r in rows:
            num = _col(hdr, r, "building number")
            if not num.isdigit():
                continue
            buildings.append(
                BuildingDetail(
                    building_number=int(num),
                    site_address=site_addr,
                    building_type=_col(hdr, r, "description"),
                    year_built=_col(hdr, r, "year built"),
                    building_value="",
                    stories=_col(hdr, r, "floors"),
                    bedrooms=_col(hdr, r, "bedrooms"),
                    baths="",
                    gross_area=_col(hdr, r, "total area"),
                    heated_area=_col(hdr, r, "a/c area"),
                    effective_area=_col(hdr, r, "area"),
                    exterior_wall="",
                    roof_structure="",
                    roofing_cover="",
                    interior_wall="",
                    flooring="",
                    heating_fuel="",
                    heating_type="",
                    air_conditioning="",
                )
            )

    # ── Building components: enrich buildings + collect appendages ───── #
    feats: list[BuildingFeature] = []
    ct = _table_by_caption(soup, r"^building component information$")
    if ct is not None:
        hdr, rows = _grid(ct)
        by_num = {b.building_number: b for b in buildings}
        for r in rows:
            bno = _col(hdr, r, "bld #", "bld")
            cat = _col(hdr, r, "category").lower()
            desc = _col(hdr, r, "description")
            ctype = _col(hdr, r, "type").lower()
            if not desc:
                continue
            b = by_num.get(int(bno)) if bno.isdigit() else None
            if b is not None:
                if cat == "exterior walls" and not b.exterior_wall:
                    b.exterior_wall = desc
                elif cat == "roofing" and not b.roofing_cover:
                    b.roofing_cover = desc
                elif cat == "heating/cooling" and not b.heating_type:
                    b.heating_type = desc
                    b.air_conditioning = desc
                elif cat == "floor cover" and not b.flooring:
                    b.flooring = desc
            if "appendage" in ctype:
                feats.append(
                    BuildingFeature(
                        line=str(len(feats) + 1),
                        feature_code=_col(hdr, r, "code"),
                        description=desc,
                        building=bno,
                        length="",
                        width="",
                        total_units=_col(hdr, r, "area"),
                        value="",
                    )
                )

    # ── Land improvements -> extra features ──────────────────────────── #
    it = _table_by_caption(soup, r"^land improvement information$")
    if it is not None:
        hdr, rows = _grid(it)
        for r in rows:
            desc = _col(hdr, r, "description")
            if not desc:
                continue
            feats.append(
                BuildingFeature(
                    line=str(len(feats) + 1),
                    feature_code=_col(hdr, r, "code"),
                    description=desc,
                    building="",
                    length="",
                    width="",
                    total_units=_col(hdr, r, "size"),
                    value="",
                )
            )

    # ── Legal ─────────────────────────────────────────────────────────── #
    legal: list[str] = []
    for st in soup.find_all("strong"):
        label = _clean(st.get_text()).rstrip(":").lower()
        if label in ("short legal", "long legal"):
            txt = ""
            parent = st.parent
            if parent is not None:
                txt = _clean(parent.get_text(" ", strip=True))
                txt = re.sub(r"^(Short|Long) Legal:\s*", "", txt, flags=re.I)
            if txt:
                legal.append(txt)

    use_code = ""
    if buildings:
        # Building Use of building 1 carries the DOR use code
        if bt is not None:
            hdr, rows = _grid(bt)
            for r in rows:
                if _col(hdr, r, "building number") == "1":
                    use_code = _col(hdr, r, "building use")
                    break
    if not use_code and land:
        use_code = land[0].code

    return PropertyRecord(
        re_number=acct,
        owner_name=owner,
        mailing_address=mail_addr,
        mailing_city_state_zip=mail_csz,
        site_address=site_addr,
        site_city_state_zip=site_csz,
        tax_district=info.get("taxing district", ""),
        property_use_code=use_code,
        property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code="",
        subdivision_name="",
        total_area=total_area,
        legal_description=legal,
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number=map_no,
        values=values,
        sales_history=sales,
        extra_features=feats,
        land_records=land,
        buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )


# ── Search-results helpers (pure, unit-testable) ────────────────────────── #

_ACCT_HREF_RE = re.compile(r"Show_Parcel\.asp\?acct=([0-9A-Za-z]+)", re.I)


def extract_result_accounts(html: str, cap: int = 12) -> list[str]:
    """Account numbers from a RPSearchQuery.asp results page (link hrefs;
    note the site emits a trailing space inside the href)."""
    out: list[str] = []
    for m in _ACCT_HREF_RE.finditer(html):
        a = m.group(1).strip()
        if a and a not in out:
            out.append(a)
        if len(out) >= cap:
            break
    return out


def no_results(html: str) -> bool:
    return "returned no properties" in html.lower()
