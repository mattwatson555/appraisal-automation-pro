"""
Leon County PAO parser (search.leonpa.gov/Property/Details)
===========================================================
Parses the large (~2.5 MB) server-rendered detail page. Plain HTTP.
Verified live June 2026.

Page anatomy:
  Summary labels (label element + value sibling / parent text): "Location:"
    (site), "Owner(s):", "Mailing Address:" (street CITY ST ZIP), "Property Use:"
    (0100 - SINGLE FAMILY RESIDENTIAL), "Subdivision Name:", "Acreage:".
  Buildings table (TH # | Building Use | Building Type | Yr Built |
    Heated/Cooled SqFt | Auxiliary SqFt).
  Characteristics table (label/value rows: Stories, Exterior Wall, Roof Frame,
    Roof Cover, Bed/Bath/Half "6/4/0", Pool).
  Value History table (TH Tax Year | Land | Building | Total Market | ...).
  Certified Taxable table (TH Taxing Authority | Millage Rate | Market |
    Assessed | Exempt | Taxable) — first row = county.
  Sales table (TH Sale Date | Sale Price | Book/Page | Instrument Type |
    Improved/Vacant).
"""
from __future__ import annotations

import re
from datetime import datetime

from bs4 import BeautifulSoup

from ..models.property import (
    BuildingDetail,
    PropertyRecord,
    SaleRecord,
    ValueSummary,
)


def _clean(s) -> str:
    return re.sub(r"\s+", " ", str(s if s is not None else "").replace("\xa0", " ")).strip()


def _money(s) -> str:
    n = re.sub(r"[^\d]", "", (str(s) or "").split(".")[0])
    try:
        n = int(n or 0)
    except ValueError:
        return ""
    return f"${n:,}" if n else ""


def _rows(tbl):
    out = []
    for tr in tbl.find_all("tr"):
        c = [_clean(x.get_text(" ", strip=True)) for x in tr.find_all(["td", "th"])]
        if any(c):
            out.append(c)
    return out


def _th(tbl):
    return [_clean(c.get_text()) for c in tbl.find_all("th")]


def _label_val(soup, label: str) -> str:
    for el in soup.find_all(["dt", "dd", "label", "strong", "b", "th", "span"]):
        if _clean(el.get_text()) == label:
            # the parent text usually holds the COMPLETE value (a value split
            # across sibling spans is only partially captured by find_next_sibling)
            par = _clean(el.parent.get_text(" ", strip=True))
            if par.startswith(label):
                val = _clean(par[len(label):])
                if val:
                    return val
            nxt = el.find_next_sibling()
            if nxt and _clean(nxt.get_text()):
                return _clean(nxt.get_text(" ", strip=True))
    return ""


def parse_leon_record(html: str, parcel_id: str = "", source_url: str = "") -> PropertyRecord:
    soup = BeautifulSoup(html, "html.parser")

    site_address = _label_val(soup, "Location:")
    owner = _label_val(soup, "Owner(s):")
    mail_raw = _label_val(soup, "Mailing Address:")
    use_raw = _label_val(soup, "Property Use:")
    subdivision = _label_val(soup, "Subdivision Name:") or _label_val(soup, "Subdivision:")
    subdivision = _clean(re.split(r"\s+(?:Section|Acreage|Tax|Parent)\b", subdivision)[0])
    acreage = _label_val(soup, "Acreage:")
    am = re.match(r"\s*([\d.]+)", acreage)
    acreage = am.group(1) if am else ""

    use_code = use_desc = ""
    um = re.match(r"^(\d+)\s*-\s*(.+)$", use_raw)
    if um:
        use_code, use_desc = um.group(1), _clean(um.group(2))

    # mailing: "1037 BETTON RD TALLAHASSEE FL 32308"
    mail_address = mail_csz = ""
    mm = re.match(r"^(.*?)\s+([A-Z][A-Za-z ]+?)\s+([A-Z]{2})\s+(\d{5}(?:-\d{4})?)$", mail_raw)
    if site_address and mail_raw.upper().startswith(site_address.upper()):
        mail_address = site_address
        rest = _clean(mail_raw[len(site_address):])
        rm = re.match(r"^([A-Za-z ]+?)\s+([A-Z]{2})\s+(\d{5}(?:-\d{4})?)$", rest)
        if rm:
            mail_csz = f"{rm.group(1).strip()}, {rm.group(2)} {rm.group(3)}"
    elif mm:
        mail_address = _clean(mm.group(1))
        mail_csz = f"{mm.group(2).strip()}, {mm.group(3)} {mm.group(4)}"
    else:
        mail_address = mail_raw
    # borrow city/zip for the site when mailing is the home
    site_csz = ""
    if mail_csz and (not mail_address or mail_address.upper() == (site_address or "").upper()):
        site_csz = mail_csz

    # ── tables ─────────────────────────────────────────────────────────── #
    def find_tbl(*needles):
        for tbl in soup.find_all("table"):
            th = " | ".join(_th(tbl)).lower()
            if th and all(n in th for n in needles):
                return tbl
        return None

    # buildings
    year = heated = aux = btype = ""
    bt = find_tbl("building use", "yr built", "heated/cooled sqft")
    if bt:
        for r in _rows(bt):
            if len(r) >= 5 and r[0] != "#" and "building use" not in r[0].lower():
                vals = r[1:] if r[0].isdigit() else r
                # vals: [use, type, year, heated, aux]
                if len(vals) >= 5:
                    btype, year = _clean(vals[1]), _clean(vals[2])
                    heated = re.sub(r"[^\d]", "", vals[3])
                    aux = re.sub(r"[^\d]", "", vals[4])
                break

    # characteristics
    ch: dict[str, str] = {}
    for tbl in soup.find_all("table"):
        rows = _rows(tbl)
        if any(r and r[0] == "Bed/Bath/Half" for r in rows):
            for r in rows:
                if len(r) >= 2:
                    ch[r[0]] = r[1]
            break
    beds = baths = ""
    bb = ch.get("Bed/Bath/Half", "")
    m = re.match(r"\s*(\d+)\s*/\s*(\d+)\s*/\s*(\d+)", bb)
    if m:
        beds = m.group(1)
        bv = int(m.group(2)) + 0.5 * int(m.group(3))
        baths = str(int(bv)) if float(bv).is_integer() else str(bv)

    gross = str(int(heated or 0) + int(aux or 0)) if (heated or aux) else ""
    buildings: list[BuildingDetail] = []
    if year or heated or ch:
        buildings.append(BuildingDetail(
            building_number=1, site_address=site_address,
            building_type=btype or use_desc, year_built=year,
            building_value="", stories=re.sub(r"\.0+$", "", _clean(ch.get("Stories"))),
            bedrooms=beds, baths=baths,
            gross_area=gross, heated_area=heated, effective_area=gross,
            exterior_wall=_clean(ch.get("Exterior Wall")),
            roof_structure=_clean(ch.get("Roof Frame")),
            roofing_cover=_clean(ch.get("Roof Cover")),
            interior_wall="", flooring="", heating_fuel="", heating_type="",
            air_conditioning=""))

    # value history (latest row)
    just = land = bldg_v = ""
    vt = find_tbl("tax year", "land", "building", "total market")
    if vt:
        for r in _rows(vt):
            if r and re.fullmatch(r"\d{4}", r[0]) and len(r) >= 4:
                land, bldg_v, just = _money(r[1]), _money(r[2]), _money(r[3])
                break
    assessed = taxable = ""
    tt = find_tbl("taxing authority", "assessed", "taxable")
    if tt:
        for r in _rows(tt):
            if len(r) >= 6 and "$" in "".join(r) and r[0].lower() != "taxing authority":
                assessed, taxable = _money(r[3]), _money(r[5])
                break

    values = ValueSummary(
        total_building_value_certified=bldg_v, total_building_value_progress="",
        extra_feature_value_certified="", extra_feature_value_progress="",
        land_value_market_certified=land, land_value_market_progress="",
        just_value_certified=just, just_value_progress="",
        assessed_value_certified=assessed, assessed_value_progress="",
        taxable_value_certified=taxable,
    )
    if buildings:
        buildings[0].building_value = bldg_v

    # sales
    sales: list[SaleRecord] = []
    st = find_tbl("sale date", "sale price")
    if st:
        for r in _rows(st):
            if len(r) >= 5 and re.search(r"\d{4}", r[0]) and r[0].lower() != "sale date":
                vi = r[4] if len(r) > 4 else ""
                sales.append(SaleRecord(
                    book_page=r[2].replace(" ", ""), sale_date=_clean(r[0]),
                    sale_price=_money(r[1]), deed_type=r[3] if len(r) > 3 else "",
                    qualified="",
                    vacant_improved=("I" if vi.upper().startswith("I") else ("V" if vi else ""))))

    return PropertyRecord(
        re_number=_clean(parcel_id), owner_name=owner,
        mailing_address=mail_address, mailing_city_state_zip=mail_csz,
        site_address=site_address, site_city_state_zip=site_csz,
        tax_district="Leon County",
        property_use_code=use_code, property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code="", subdivision_name=subdivision,
        total_area=_clean(acreage),
        legal_description=[], official_record_book_page=sales[0].book_page if sales else "",
        tile_number=_clean(parcel_id),
        values=values, sales_history=sales, extra_features=[],
        land_records=[], buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )
