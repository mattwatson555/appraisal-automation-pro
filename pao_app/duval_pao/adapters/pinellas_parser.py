"""
Pinellas County PAO parser (pcpao.gov/property-details)
=======================================================
Parses the server-rendered ``property-details?s={STRAP}`` page (~180 KB).
Plain HTTP. Verified live June 2026.

Pinellas does NOT publish bedroom/bathroom counts (Zillow fills those, as with
the thin qPublic counties). Everything else is rich.

Page anatomy:
  Parcel Summary — `label#site_address`, `div#mailling_add` (note the site's
      spelling), `span#first_second_owner`+`span#third_owner` (owner; <br>
      between names; renders "***** *****" when privacy-masked); plus flat text
      "Parcel Number {p} Owner Name ... Property Use {code} {desc}".
  Building block (flat text) — "Year Built {y} Living SF {l} Gross SF {g}
      Living Units {u} Buildings {n}".
  Structural Elements table (label: value rows) — Foundation, Floor System,
      Exterior Walls, Unit Stories, Roof Frame, Roof Cover, Building Type,
      Quality, Floor Finish, Interior Finish, Heating.
  Value history table (TH "Year | Just/Market Value | Assessed Value/SOH Cap |
      County Taxable Value | School Taxable Value | Municipal Taxable Value";
      newest row first).
  Land table (TH "Property Use | Land Dimensions | Unit Value | Units | Method |
      Total Adjustments | Adjusted Value").
  Sales table (TH "Sale Date | Price | Qualified / Unqualified |
      Vacant / Improved | Grantor | Grantee | Book / Page").
"""
from __future__ import annotations

import re
from datetime import datetime

from bs4 import BeautifulSoup

from ..models.property import (
    BuildingDetail,
    LandRecord,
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


def _lines(el) -> list[str]:
    return [_clean(x) for x in el.get_text("\n").split("\n") if _clean(x)] if el else []


def _rows(tbl):
    out = []
    for tr in tbl.find_all("tr"):
        cells = [_clean(c.get_text(" ", strip=True)) for c in tr.find_all(["td", "th"])]
        if any(cells):
            out.append(cells)
    return out


def parse_pinellas_record(html: str, strap: str = "", source_url: str = "") -> PropertyRecord:
    soup = BeautifulSoup(html, "html.parser")
    full = _clean(soup.get_text(" ", strip=True))

    # ── parcel / owner / use ───────────────────────────────────────────── #
    parcel = ""
    m = re.search(r"Parcel Number\s+([\w-]+)", full)
    if m:
        parcel = m.group(1)
    use_code = use_desc = ""
    m = re.search(r"Property Use\s+(\d{4})\s+(.*?)\s+(?:Site Address|More|Census|Last Recorded)", full)
    if m:
        use_code, use_desc = m.group(1), _clean(m.group(2))

    owner_el = soup.find(id="first_second_owner")
    owner_names = _lines(owner_el)
    third = soup.find(id="third_owner")
    owner_names += _lines(third)
    owner = "; ".join(owner_names)
    if owner.replace("*", "").strip() == "":
        owner = ""   # privacy-masked

    # ── site / mailing (id'd, <br>-split) ──────────────────────────────── #
    s_lines = _lines(soup.find(id="site_address"))
    site_address = s_lines[0] if s_lines else ""
    site_csz = _clean(s_lines[1]) if len(s_lines) > 1 else ""
    m_lines = _lines(soup.find(id="mailling_add"))
    mail_address = m_lines[0] if m_lines else ""
    mail_csz = _clean(m_lines[1]) if len(m_lines) > 1 else ""

    # ── building block + structural elements table ─────────────────────── #
    year = living = gross = ""
    m = re.search(r"Year Built\s+(\d{4})\s+Living SF\s+([\d,]+)\s+Gross SF\s+([\d,]+)", full)
    if m:
        year, living, gross = m.group(1), m.group(2).replace(",", ""), m.group(3).replace(",", "")

    se: dict[str, str] = {}
    for tbl in soup.find_all("table"):
        txt = tbl.get_text()
        if "Exterior Walls" in txt and "Roof" in txt:
            for r in _rows(tbl):
                if len(r) >= 2 and r[0].endswith(":"):
                    se[r[0][:-1].strip().lower()] = r[1]
            break

    buildings: list[BuildingDetail] = []
    if year or living or se:
        buildings.append(BuildingDetail(
            building_number=1, site_address=site_address,
            building_type=se.get("building type", ""),
            year_built=year or se.get("year built", ""),
            building_value="",
            stories=re.sub(r"\D", "", se.get("unit stories", "")),
            bedrooms="", baths="",
            gross_area=gross, heated_area=living, effective_area=gross,
            exterior_wall=se.get("exterior walls", ""),
            roof_structure=se.get("roof frame", ""),
            roofing_cover=se.get("roof cover", ""),
            interior_wall=se.get("interior finish", ""),
            flooring=se.get("floor finish", ""),
            heating_fuel="",
            heating_type=se.get("heating", ""),
            air_conditioning=("Central" if "central" in se.get("heating", "").lower() else ""),
        ))

    # ── values (newest value-history row) ──────────────────────────────── #
    just = assessed = taxable = ""
    for tbl in soup.find_all("table"):
        ths = [_clean(c.get_text()) for c in tbl.find_all("th")]
        if ths[:2] == ["Year", "Just/Market Value"]:
            for r in _rows(tbl):
                if r and re.fullmatch(r"\d{4}", r[0]) and len(r) >= 4:
                    just, assessed, taxable = _money(r[1]), _money(r[2]), _money(r[3])
                    break
            break
    values = ValueSummary(
        total_building_value_certified="", total_building_value_progress="",
        extra_feature_value_certified="", extra_feature_value_progress="",
        land_value_market_certified="", land_value_market_progress="",
        just_value_certified=just, just_value_progress="",
        assessed_value_certified=assessed, assessed_value_progress="",
        taxable_value_certified=taxable,
    )

    # ── land ───────────────────────────────────────────────────────────── #
    land: list[LandRecord] = []
    land_total = 0
    for tbl in soup.find_all("table"):
        ths = [_clean(c.get_text()) for c in tbl.find_all("th")]
        if "Land Dimensions" in ths:
            for r in _rows(tbl):
                if len(r) >= 7 and r[0].lower() != "property use" and "$" in r[-1]:
                    land_total += int(re.sub(r"[^\d]", "", r[6].split(".")[0]) or 0)
                    land.append(LandRecord(
                        line=str(len(land) + 1), code="",
                        use_description=r[0], zoning="",
                        front="", depth="", category=r[1],
                        land_units=r[3], land_type=r[4],
                        land_value=_money(r[6])))
            break
    if land_total:
        values.land_value_market_certified = _money(land_total)

    # ── sales ──────────────────────────────────────────────────────────── #
    sales: list[SaleRecord] = []
    for tbl in soup.find_all("table"):
        ths = [_clean(c.get_text()) for c in tbl.find_all("th")]
        if ths[:2] == ["Sale Date", "Price"]:
            for r in _rows(tbl):
                if len(r) >= 7 and re.search(r"\d{4}", r[0]) and r[0].lower() != "sale date":
                    sales.append(SaleRecord(
                        book_page=r[6].replace(" ", ""), sale_date=_clean(r[0]),
                        sale_price=_money(r[1]), deed_type="",
                        qualified=("Q" if r[2].upper().startswith("Q") else ("U" if r[2] else "")),
                        vacant_improved=("I" if r[3].upper().startswith("I") else ("V" if r[3] else ""))))
            break

    return PropertyRecord(
        re_number=parcel or _clean(strap),
        owner_name=owner,
        mailing_address=mail_address, mailing_city_state_zip=mail_csz,
        site_address=site_address, site_city_state_zip=site_csz,
        tax_district="",
        property_use_code=use_code, property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code="", subdivision_name="",
        total_area="",
        legal_description=[],
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number=_clean(strap),
        values=values, sales_history=sales, extra_features=[],
        land_records=land, buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )


# ── search-results helper ─────────────────────────────────────────────────#

def extract_result_straps(rows: list, cap: int = 12) -> list[str]:
    """STRAPs from the quicksearch JSON rows (each row is a list of HTML cells)."""
    out: list[str] = []
    for row in rows:
        blob = "".join(str(c) for c in row)
        m = re.search(r"property-details\?s=(\d+)", blob)
        if m and m.group(1) not in out:
            out.append(m.group(1))
        if len(out) >= cap:
            break
    return out
