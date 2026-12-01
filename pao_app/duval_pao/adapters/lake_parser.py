"""
Lake County PAO parser (lakecopropappr.com/property-details.aspx)
=================================================================
Parses the ASP.NET ``property-details.aspx?AltKey=N`` record page. Plain HTTP.

Page anatomy (verified live June 2026):
  table.property_head (header card) — label cell ("Name:", "Alternate Key:",
      "Mailing Address:", "Parcel Number:", "Property Location:",
      "Property Description:") followed by its value cell. The two address
      cells split street vs "CITY [,] FL [,] ZIP" on a <br>.
  table#cphMain_gvLandData     — Line | Land Use "SINGLE FAMILY (0100)" |
      Frontage | Depth | Notes | No. Units | Type | Class Value | Land Value.
      The line-1 Land Use carries the DOR use code; Land Value summed.
  table.property_building_summary (one per residential building) — "Year Built:",
      "Total Living Area:", "Central A/C:", "Fireplaces:", "Bedrooms:",
      "Full Bathrooms:", "Half Bathrooms:" cells; the enclosing card holds
      "Building Value: $..." and a Section grid (Section Type | Ext. Wall Type |
      No. Stories | Floor Area) — the FINISHED LIVING AREA row gives the
      exterior wall + stories; floor areas sum to the gross under-roof area.
  table#cphMain_gvImprovements — misc improvements / extra features
      (No | Type | No. Units | Unit Type | Year | Depreciated Value).
  table#cphMain_gvSalesHistory — Book/Page | Sale Date | Instrument |
      Qualified/Unqualified | Vacant/Improved | Sale Price.
  table#cphMain_gvEstTax       — Tax Authority | Market Value | Assessed Value |
      Taxable Value | Millage | Estimated Taxes; the first (county) row carries
      the just(market)/assessed/taxable totals.

Coded values render "DESC (NN)"; the code-in-parens is stripped for display.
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
    return re.sub(r"\s+", " ", (s or "").replace(" ", " ")).strip()


def _money_to_int(s: str) -> int:
    try:
        return int(re.sub(r"[^\d]", "", (s or "").split(".")[0]) or 0)
    except ValueError:
        return 0


def _money(n: int) -> str:
    return f"${n:,}" if n else ""


def _strip_paren_code(s: str) -> tuple[str, str]:
    """'SINGLE FAMILY (0100)' -> ('SINGLE FAMILY', '0100')."""
    s = _clean(s)
    m = re.match(r"^(.*?)\s*\(([^)]+)\)\s*$", s)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return s, ""


def _norm_csz(raw: str) -> str:
    """'MINNEOLA FL, 34715' or 'MINNEOLA, FL 34715' -> 'MINNEOLA, FL 34715'."""
    raw = _clean(raw)
    m = re.match(r"^(.*?)[ ,]+([A-Z]{2})[ ,]+(\d{5}(?:-\d{4})?)$", raw)
    if m:
        return f"{m.group(1).strip().rstrip(',')}, {m.group(2)} {m.group(3)}"
    return raw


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


# ── header card ─────────────────────────────────────────────────────────── #

def _header_card(soup):
    for tbl in soup.find_all("table", class_="property_head"):
        if "alternate key" in _clean(tbl.get_text(" ", strip=True)).lower()[:200]:
            return tbl
    return soup.find("table", class_="property_head")


def _header_pairs(card) -> dict:
    """label(lower, no colon) -> value <td> element."""
    out: dict[str, object] = {}
    if card is None:
        return out
    cells = card.find_all(["td", "th"])
    for i, c in enumerate(cells):
        t = _clean(c.get_text(" ", strip=True))
        if t.endswith(":") and i + 1 < len(cells):
            label = t[:-1].strip().lower()
            if label and label not in out:
                out[label] = cells[i + 1]
    return out


def _addr_lines(el) -> list[str]:
    if el is None:
        return []
    # drop the "Update Mailing Address" / address-change span
    for sp in el.find_all("span"):
        sp.extract()
    return [_clean(x) for x in el.get_text("\n").split("\n") if _clean(x)]


# ── values ──────────────────────────────────────────────────────────────── #

def _parse_values(soup, land_total: int, bldg_total: int) -> ValueSummary:
    just = assessed = taxable = ""
    vt = soup.find(id="cphMain_gvEstTax")
    if vt is not None:
        hdr, rows = _grid(vt)
        if rows:
            r = rows[0]
            just = _col(hdr, r, "market value")
            assessed = _col(hdr, r, "assessed value")
            taxable = _col(hdr, r, "taxable value")
    return ValueSummary(
        total_building_value_certified=_money(bldg_total),
        total_building_value_progress="",
        extra_feature_value_certified="", extra_feature_value_progress="",
        land_value_market_certified=_money(land_total),
        land_value_market_progress="",
        just_value_certified=_money(_money_to_int(just)), just_value_progress="",
        assessed_value_certified=_money(_money_to_int(assessed)),
        assessed_value_progress="",
        taxable_value_certified=_money(_money_to_int(taxable)),
    )


# ── land ────────────────────────────────────────────────────────────────── #

def _parse_land(soup) -> tuple[list[LandRecord], int, str, str]:
    land: list[LandRecord] = []
    total = 0
    use_desc = use_code = ""
    lt = soup.find(id="cphMain_gvLandData")
    if lt is None:
        return land, total, use_desc, use_code
    hdr, rows = _grid(lt)
    for r in rows:
        line = _col(hdr, r, "line")
        use = _col(hdr, r, "land use")
        if not (line.isdigit() and use):
            continue
        desc, code = _strip_paren_code(use)
        if not use_desc:
            use_desc, use_code = desc, code
        val = _col(hdr, r, "land value")
        total += _money_to_int(val)
        land.append(LandRecord(
            line=line, code=code, use_description=desc, zoning="",
            front=_col(hdr, r, "frontage"), depth=_col(hdr, r, "depth"),
            category="", land_units=_col(hdr, r, "no. units", "units"),
            land_type=_col(hdr, r, "type"),
            land_value=_money(_money_to_int(val))))
    return land, total, use_desc, use_code


# ── buildings ──────────────────────────────────────────────────────────────#

def _parse_buildings(soup) -> tuple[list[BuildingDetail], int]:
    buildings: list[BuildingDetail] = []
    bld_total = 0
    for bs in soup.find_all("table", class_="property_building_summary"):
        kv: dict[str, str] = {}
        for cell in bs.find_all(["td", "th"]):
            t = _clean(cell.get_text(" ", strip=True))
            m = re.match(r"^([A-Za-z/ .]+?):\s*(.+)$", t)
            if m:
                kv[m.group(1).strip().lower()] = m.group(2).strip()

        card = bs.find_parent("table", class_="property_head") or bs
        card_txt = _clean(card.get_text(" ", strip=True))

        bval = 0
        m = re.search(r"Building Value:\s*\$?([\d,]+)", card_txt)
        if m:
            bval = _money_to_int(m.group(1))
            bld_total += bval

        btype = "Residential"
        m = re.search(r"Building\s+\d+\s+(\w[\w ]*?)\s+Building Value", card_txt)
        if m:
            btype = m.group(1).strip()

        # Section grid: FLA row -> exterior wall + stories; sum floor area = gross
        ext_wall = stories = ""
        gross = 0
        for tbl in card.find_all("table"):
            ths = [_clean(t.get_text()).lower() for t in tbl.find_all("th")]
            if any("section type" in h for h in ths) and any("floor area" in h for h in ths):
                shdr, srows = _grid(tbl)
                for sr in srows:
                    stype = _col(shdr, sr, "section type")
                    area = _money_to_int(_col(shdr, sr, "floor area"))
                    gross += area
                    if "finished living area" in stype.lower() or (not ext_wall and "fla" in stype.lower()):
                        ew, _ = _strip_paren_code(_col(shdr, sr, "ext. wall type", "ext. wall", "wall"))
                        ext_wall = ew or ext_wall
                        stories = _col(shdr, sr, "no. stories", "stories")
                break

        full = re.sub(r"\D", "", kv.get("full bathrooms", "") or "0") or "0"
        half = re.sub(r"\D", "", kv.get("half bathrooms", "") or "0") or "0"
        baths_val = int(full) + 0.5 * int(half)
        baths = (str(int(baths_val)) if baths_val.is_integer() else str(baths_val))
        stories = re.sub(r"\.0+$", "", stories) if stories else ""

        buildings.append(BuildingDetail(
            building_number=len(buildings) + 1,
            site_address="",
            building_type=btype,
            year_built=kv.get("year built", ""),
            building_value=_money(bval),
            stories=stories,
            bedrooms=re.sub(r"\D", "", kv.get("bedrooms", "")),
            baths=baths if (full != "0" or half != "0") else "",
            gross_area=str(gross) if gross else "",
            heated_area=re.sub(r"[^\d]", "", kv.get("total living area", "")),
            effective_area=str(gross) if gross else "",
            exterior_wall=ext_wall,
            roof_structure="",
            roofing_cover="",
            interior_wall="",
            flooring="",
            heating_fuel="",
            heating_type="",
            air_conditioning="Central" if kv.get("central a/c", "").lower().startswith("y") else "",
        ))
    return buildings, bld_total


# ── extra features ──────────────────────────────────────────────────────── #

def _parse_features(soup) -> list[BuildingFeature]:
    feats: list[BuildingFeature] = []
    ft = soup.find(id="cphMain_gvImprovements")
    if ft is None:
        return feats
    hdr, rows = _grid(ft)
    for r in rows:
        typ = _col(hdr, r, "type")
        if not typ:
            continue
        desc, code = _strip_paren_code(typ)
        feats.append(BuildingFeature(
            line=_col(hdr, r, "no.") or str(len(feats) + 1),
            feature_code=code, description=desc, building="",
            length="", width="",
            total_units=_col(hdr, r, "no. units", "units"),
            value=_money(_money_to_int(_col(hdr, r, "depreciated value")))))
    return feats


# ── sales ────────────────────────────────────────────────────────────────── #

def _parse_sales(soup) -> list[SaleRecord]:
    sales: list[SaleRecord] = []
    st = soup.find(id="cphMain_gvSalesHistory")
    if st is None:
        return sales
    hdr, rows = _grid(st)
    for r in rows:
        date = _col(hdr, r, "sale date")
        if not re.match(r"\d{1,2}/\d{1,2}/\d{4}", date):
            continue
        qual = _col(hdr, r, "qualified/unqualified", "qualified")
        vi = _col(hdr, r, "vacant/improved", "vacant")
        sales.append(SaleRecord(
            book_page=_clean(_col(hdr, r, "book/page", "book / page")).replace(" ", ""),
            sale_date=date,
            sale_price=_col(hdr, r, "sale price", "price"),
            deed_type=_col(hdr, r, "instrument"),
            qualified=("Q" if qual.lower().startswith("q") else ("U" if qual else "")),
            vacant_improved=("I" if vi.lower().startswith("i") else ("V" if vi else ""))))
    return sales


# ── top level ──────────────────────────────────────────────────────────────#

def parse_lake_record(html: str, source_url: str = "") -> PropertyRecord:
    soup = BeautifulSoup(html, "html.parser")
    pairs = _header_pairs(_header_card(soup))

    def txt(label: str) -> str:
        return _clean(pairs[label].get_text(" ", strip=True)) if label in pairs else ""

    owner = txt("name")
    altkey = txt("alternate key")
    re_number = txt("parcel number")

    site_lines = _addr_lines(pairs.get("property location"))
    site_address = site_lines[0] if site_lines else ""
    site_csz = _norm_csz(site_lines[1]) if len(site_lines) > 1 else ""

    mail_lines = _addr_lines(pairs.get("mailing address"))
    mail_address = mail_lines[0] if mail_lines else ""
    mail_csz = _norm_csz(mail_lines[1]) if len(mail_lines) > 1 else ""

    legal_raw = txt("property description")
    legal = [legal_raw] if legal_raw else []

    land, land_total, use_desc, use_code = _parse_land(soup)
    buildings, bldg_total = _parse_buildings(soup)
    values = _parse_values(soup, land_total, bldg_total)
    feats = _parse_features(soup)
    sales = _parse_sales(soup)

    return PropertyRecord(
        re_number=re_number,
        owner_name=owner,
        mailing_address=mail_address,
        mailing_city_state_zip=mail_csz,
        site_address=site_address,
        site_city_state_zip=site_csz,
        tax_district="",
        property_use_code=use_code,
        property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code="",
        subdivision_name="",
        total_area="",
        legal_description=legal,
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number=altkey,
        values=values,
        sales_history=sales,
        extra_features=feats,
        land_records=land,
        buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )


# ── search-results helpers (pure, unit-testable) ────────────────────────── #

def extract_result_altkeys(html: str, cap: int = 12) -> list[str]:
    """AltKeys from a property-search.aspx results GridView (gvParcels)."""
    out: list[str] = []
    for m in re.finditer(r"property-details\.aspx\?AltKey=(\w+)", html):
        ak = m.group(1)
        if ak not in out:
            out.append(ak)
        if len(out) >= cap:
            break
    return out
