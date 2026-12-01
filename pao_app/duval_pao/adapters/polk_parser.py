"""
Polk County PAO parser (polkflpa.gov CamaDisplay.aspx)
======================================================
Parses the stateless ``CamaDisplay.aspx`` record page (~116 KB). Plain HTTP.

Page anatomy (verified live June 2026):
  Property-data block (flat text + nested rows):
    "Owners ... Click here. <NAME NN% ...> Mailing Address (...) <street csz>
     Physical Street Address ... Click here. <street> Postal City and Zip <csz>"
  Parcel-info rows: Municipality / Neighborhood / Subdivision /
    "Property (DOR) Use Code" = "Res. Lakefront (Code: 0180)" / Acreage.
  Building Characteristics text: "Living Area: N sqft  Total Under Roof: N sqft
    Actual Year Built: YYYY  Building Value: $N".
  Element / Units / Information table — BEDROOM/FULL BATH/HALF BATH (Units col),
    STYLE/EXTERIOR WALL/ROOF STRUCTURE/FRAME/SUBSTRUCT/STORY HEIGHT (Information).
  Value rows table: LAND VALUE / BUILDING VALUE / EXTRA FEATURES VALUE.
  Value-summary table (per district): District | Just Market Value |
    Assessed Value | ... | Taxable Value | ... (first/county row).
  Sales table: OR Book/Page | Date | Type Inst | Vacant/Improved | Grantee | Price.
  Land table: LN | Land Description | Ag/GreenBelt | Unit Type | Front | Depth | Units.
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


def _clean(s) -> str:
    return re.sub(r"\s+", " ", str(s if s is not None else "").replace("\xa0", " ")).strip()


def _money_to_int(s) -> int:
    try:
        return int(re.sub(r"[^\d]", "", (str(s) or "").split(".")[0]) or 0)
    except ValueError:
        return 0


def _money(s) -> str:
    n = _money_to_int(s)
    return f"${n:,}" if n else ""


def _csz(raw: str) -> str:
    """'AUBURNDALE FL 33823-9738' -> 'AUBURNDALE, FL 33823-9738'."""
    raw = _clean(raw)
    m = re.match(r"^(.+?)\s+([A-Z]{2})\s+(\d{5}(?:-\d{4})?)$", raw)
    return f"{m.group(1).strip()}, {m.group(2)} {m.group(3)}" if m else raw


def _rows(tbl):
    out = []
    for tr in tbl.find_all("tr"):
        cells = [_clean(c.get_text(" ", strip=True)) for c in tr.find_all(["td", "th"])]
        if any(cells):
            out.append(cells)
    return out


def _find_table(soup, *header_cells):
    want = [h.lower() for h in header_cells]
    for tbl in soup.find_all("table"):
        cells = [_clean(c.get_text()).lower() for c in tbl.find_all(["th", "td"])][:len(want)]
        if cells == want:
            return tbl
    return None


def parse_polk_record(html: str, parcel_id: str = "", source_url: str = "") -> PropertyRecord:
    soup = BeautifulSoup(html, "html.parser")
    full = _clean(soup.get_text(" ", strip=True))

    # ── owners + address lines (from the nested rows, which preserve the
    #    line breaks the flat text loses) ──────────────────────────────── #
    owner_names: list[str] = []
    addr_lines: list[str] = []
    block = None
    for tbl in soup.find_all("table"):
        if any(len(r) == 2 and re.fullmatch(r"\d+%", r[1].replace(" ", ""))
               for r in _rows(tbl)):
            block = tbl
            break
    if block is not None:
        for r in _rows(block):
            if len(r) == 2 and re.fullmatch(r"\d+%", r[1].replace(" ", "")):
                owner_names.append(r[0])
            elif owner_names and len(r) == 1 and 1 < len(r[0]) < 60:
                addr_lines.append(r[0])
            elif owner_names and len(r) >= 2:
                break
            if len(addr_lines) >= 4:
                break
    owner = ", ".join(owner_names)
    if not owner:
        m = re.search(r"Owners\b.*?Click here\.\s*(.*?)\s*Mailing Address", full)
        if m:
            owner = ", ".join(_clean(x) for x in re.split(r"\s*\d+%\s*", m.group(1)) if _clean(x))

    # ── site address (clean labels) ────────────────────────────────────── #
    site_address = site_csz = ""
    m = re.search(r"Physical Street Address.*?Click here\.\s*(.*?)\s*Postal City and Zip\s*(.*?)\s*Parcel Information", full)
    if m:
        site_address = _clean(m.group(1))
        site_csz = _csz(m.group(2))

    # ── mailing (address_lines[0:2] = mail street + csz) ───────────────── #
    mail_address = mail_csz = ""
    if len(addr_lines) >= 2:
        mail_address = _clean(addr_lines[0])
        mail_csz = _csz(addr_lines[1])
    else:
        m = re.search(r"Mailing Address[^)]*\)\s*(.*?)\s*Physical Street Address", full)
        if m:
            mail_full = _clean(m.group(1))
            if site_address and mail_full.upper().startswith(site_address.upper()):
                mail_address = site_address
                mail_csz = _csz(mail_full[len(site_address):])
            else:
                mail_address = mail_full

    # ── parcel info (Use Code / Subdivision / Acreage / Municipality) ──── #
    def _info(label):
        mm = re.search(re.escape(label) + r"\s+(.*?)\s*(?:Municipality|Neighborhood|Subdivision|Property \(DOR\)|Acreage|Community Redevelopment|Building|$)", full)
        return _clean(mm.group(1)) if mm else ""

    use_raw = _info("Property (DOR) Use Code")
    use_code = use_desc = ""
    um = re.match(r"^(.*?)\s*\(Code:\s*(\w+)\)", use_raw)
    if um:
        use_desc, use_code = _clean(um.group(1)), um.group(2)
    subdivision = _info("Subdivision")
    acreage = ""
    am = re.search(r"Acreage\s+([\d.]+)", full)
    if am:
        acreage = am.group(1)
    muni = _info("Municipality")

    # ── building characteristics ───────────────────────────────────────── #
    def _bc(pat):
        mm = re.search(pat, full)
        return mm.group(1) if mm else ""
    living = _bc(r"Living Area:\s*([\d,]+)")
    under_roof = _bc(r"Total Under Roof:\s*([\d,]+)")
    year_built = _bc(r"Actual Year Built:\s*(\d+)")
    bldg_val = _bc(r"Building Value:\s*\$?([\d,]+)")

    # Element / Units / Information table
    elem: dict[str, str] = {}
    et = _find_table(soup, "Element", "Units", "Information")
    if et is not None:
        for r in _rows(et):
            if len(r) >= 3 and r[0].lower() != "element":
                elem[r[0].upper()] = r[1] or r[2]   # Units col, else Information
    beds = re.sub(r"\D", "", elem.get("BEDROOM", ""))
    full_bath = float(re.sub(r"[^\d.]", "", elem.get("FULL BATH", "") or "0") or 0)
    half_bath = float(re.sub(r"[^\d.]", "", elem.get("HALF BATH", "") or "0") or 0)
    baths_v = full_bath + 0.5 * half_bath
    baths = (str(int(baths_v)) if baths_v and baths_v.is_integer()
             else (str(baths_v) if baths_v else ""))
    story = elem.get("STORY HEIGHT INFO ONLY", "") or elem.get("STORY HEIGHT", "")
    sm = re.search(r"(\d+)", story)
    stories = sm.group(1) if sm else ""
    ac = "Central" if elem.get("CNTRL HEATING / AC", "").upper().startswith("Y") else ""

    buildings: list[BuildingDetail] = []
    if year_built or living:
        buildings.append(BuildingDetail(
            building_number=1, site_address=site_address,
            building_type=elem.get("STYLE", ""),
            year_built=year_built, building_value=_money(bldg_val),
            stories=stories, bedrooms=beds, baths=baths,
            gross_area=under_roof.replace(",", ""),
            heated_area=living.replace(",", ""),
            effective_area=under_roof.replace(",", ""),
            exterior_wall=elem.get("EXTERIOR WALL", ""),
            roof_structure=elem.get("ROOF STRUCTURE", ""),
            roofing_cover=elem.get("ROOF STRUCTURE", ""),
            interior_wall=elem.get("FRAME / CONST TYPE", ""),
            flooring="", heating_fuel="", heating_type=ac, air_conditioning=ac))

    # ── values ─────────────────────────────────────────────────────────── #
    land_v = bldg_v2 = xf_v = ""
    vt = _find_table(soup, "Desc", "Value")
    if vt is not None:
        for r in _rows(vt):
            if len(r) >= 2:
                k = r[0].upper()
                if k == "LAND VALUE":
                    land_v = r[1]
                elif k == "BUILDING VALUE":
                    bldg_v2 = r[1]
                elif k.startswith("EXTRA FEATURES"):
                    xf_v = r[1]
    just = assessed = taxable = ""
    for tbl in soup.find_all("table"):
        first = tbl.find("tr")
        if first is None:
            continue
        hdr = [_clean(c.get_text()).lower() for c in first.find_all(["th", "td"])]
        if not (any("just market value" in h for h in hdr)
                and any("taxable value" in h for h in hdr)):
            continue
        ji = next((i for i, h in enumerate(hdr) if "just market value" in h), None)
        ai = next((i for i, h in enumerate(hdr) if "assessed value" in h), None)
        ti = next((i for i, h in enumerate(hdr) if "taxable value" in h), None)
        for tr in tbl.find_all("tr")[1:]:
            cells = [_clean(c.get_text(" ", strip=True)) for c in tr.find_all("td")]
            if "$" in "".join(cells) and ti is not None and len(cells) > ti:
                just = cells[ji] if ji is not None and ji < len(cells) else ""
                assessed = cells[ai] if ai is not None and ai < len(cells) else ""
                taxable = cells[ti]
                break
        break

    values = ValueSummary(
        total_building_value_certified=_money(bldg_v2 or bldg_val),
        total_building_value_progress="",
        extra_feature_value_certified=_money(xf_v),
        extra_feature_value_progress="",
        land_value_market_certified=_money(land_v),
        land_value_market_progress="",
        just_value_certified=_money(just), just_value_progress="",
        assessed_value_certified=_money(assessed), assessed_value_progress="",
        taxable_value_certified=_money(taxable),
    )

    # ── sales ──────────────────────────────────────────────────────────── #
    sales: list[SaleRecord] = []
    salet = _find_table(soup, "OR Book/Page", "Date", "Type Inst",
                        "Vacant/ Improved", "Grantee", "Sales Price")
    if salet is not None:
        for r in _rows(salet):
            if len(r) >= 6 and re.search(r"\d{4}", r[1]) and r[0].lower() != "or book/page":
                sales.append(SaleRecord(
                    book_page=r[0].replace(" ", ""), sale_date=_clean(r[1]),
                    sale_price=_money(r[5]), deed_type=_clean(r[2]),
                    qualified="", vacant_improved=_clean(r[3]).replace(" ", "")))

    # ── land ───────────────────────────────────────────────────────────── #
    land: list[LandRecord] = []
    lt = _find_table(soup, "LN", "Land Description", "Ag/GreenBelt",
                     "Land Unit Type", "Front", "Depth", "Units")
    if lt is not None:
        for r in _rows(lt):
            if r and r[0].isdigit():
                land.append(LandRecord(
                    line=r[0], code="", use_description=_clean(r[1]).lstrip("* "),
                    zoning="", front=r[4] if len(r) > 4 else "",
                    depth=r[5] if len(r) > 5 else "", category="",
                    land_units=r[6] if len(r) > 6 else "",
                    land_type=_clean(r[3]) if len(r) > 3 else "",
                    land_value=_money(land_v) if len(land) == 0 else ""))

    legal = subdivision

    return PropertyRecord(
        re_number=_clean(parcel_id),
        owner_name=owner,
        mailing_address=mail_address, mailing_city_state_zip=mail_csz,
        site_address=site_address, site_city_state_zip=site_csz,
        tax_district=muni,
        property_use_code=use_code, property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code="", subdivision_name=subdivision,
        total_area=acreage,
        legal_description=[legal] if legal else [],
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number="",
        values=values, sales_history=sales, extra_features=[],
        land_records=land, buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )


# ── search-results helper ─────────────────────────────────────────────────#

def extract_result_parcels(html: str, cap: int = 12) -> list[str]:
    out: list[str] = []
    for m in re.finditer(r"CamaDisplay\.aspx\?[^\"'>]*ParcelID=(\w+)", html):
        if m.group(1) not in out:
            out.append(m.group(1))
        if len(out) >= cap:
            break
    return out
