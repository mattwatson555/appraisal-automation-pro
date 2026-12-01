"""
Palm Beach County PAO parser (pbcpao.gov/Property/Details)
==========================================================
Parses the server-rendered PAPA ``Property/Details?parcelId={PCN}`` page
(~150 KB). Plain HTTP. Verified live June 2026. Very rich residential data.

Page anatomy (all clean tables):
  Field/Value tables (merged by label) — "Location Address", "Municipality",
    "Parcel Control Number"; "Total Square Feet*" (gross), "Acres",
    "Property Use Code" ("0100<FFFD>SINGLE FAMILY"), "Zoning"; and the building
    structural block: "Bldg Type", "Exterior Wall 1" ("MSY: CB STUCCO"),
    "Year Built", "Air Condition Desc.", "Heat Type", "Bed Rooms", "Full Baths",
    "Half Baths", "Roof Structure", "Roof Cover", "Interior Wall 1",
    "Floor Type 1", "Stories".
  Owner table — TH "Owner(s) | Mailing Address | Actions".
  Value table — TH "Tax Year | 2025 | 2024 | ..." rows Improvement Value /
    Land Value / Total Market Value (just); newest = column 1.
  Assessed table — rows Assessed Value / Exemption Amount / Taxable Value.
  Sales table#salesTable — Sales Date | Price | OR Book/Page | Sale Type | Owner.
  Extra-features table — Description | Year Built | Units.
  Land table — Land Line # | Description | Zoning | Acres.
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
    s = str(s if s is not None else "").replace("�", ":").replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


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
        cells = [_clean(c.get_text(" ", strip=True)) for c in tr.find_all(["td", "th"])]
        if any(cells):
            out.append((tr, cells))
    return out


def parse_palmbeach_record(html: str, pcn: str = "", source_url: str = "") -> PropertyRecord:
    soup = BeautifulSoup(html, "html.parser")

    # ── merge every Field/Value table into one dict ────────────────────── #
    fv: dict[str, str] = {}
    for tbl in soup.find_all("table"):
        ths = [_clean(c.get_text()) for c in tbl.find_all("th")]
        if ths[:2] == ["Field", "Value"]:
            for _, cells in _rows(tbl):
                if len(cells) >= 2 and cells[0] != "Field":
                    fv.setdefault(cells[0].rstrip(":").strip(), cells[1])

    def f(label, *alts):
        for k in (label, *alts):
            if k in fv:
                return fv[k]
        return ""

    site_address = _clean(f("Location Address"))
    municipality = _clean(f("Municipality"))
    parcel = _clean(f("Parcel Control Number")) or _clean(pcn)

    use_raw = f("Property Use Code")
    um = re.match(r"^(\d+)\W*(.+)$", use_raw, re.S)
    use_code, use_desc = (um.group(1), _clean(um.group(2))) if um else (use_raw, "")

    # ── owner + mailing ────────────────────────────────────────────────── #
    owner = mail_address = mail_csz = ""
    for tbl in soup.find_all("table"):
        ths = [_clean(c.get_text()) for c in tbl.find_all("th")]
        if ths[:2] == ["Owner(s)", "Mailing Address"]:
            body = [c for tr, c in _rows(tbl) if c and c[0] != "Owner(s)"]
            if body:
                cells = body[0]
                # owner cell: first <br>-line is the primary owner name
                owner_td = tbl.find_all("tr")[1].find_all("td")[0]
                lines = [_clean(x) for x in owner_td.get_text("\n").split("\n") if _clean(x)]
                owner = lines[0] if lines else _clean(cells[0])
                mail_raw = _clean(cells[1]) if len(cells) > 1 else ""
                zm = re.search(r"(\d{5})(?:[-\s](\d{4}))?\s*$", mail_raw)
                mzip = (zm.group(1) + ("-" + zm.group(2) if zm.group(2) else "")) if zm else ""
                if municipality and municipality in mail_raw:
                    mail_address = _clean(mail_raw.split(municipality)[0])
                    mail_csz = f"{municipality}, FL {mzip}".strip()
                else:
                    mail_address = mail_raw
            break

    site_zip = ""
    zm = re.search(r"(\d{5})", mail_csz)
    if zm:
        site_zip = zm.group(1)
    site_csz = f"{municipality}, FL {site_zip}".strip().rstrip() if municipality else ""

    # ── building ───────────────────────────────────────────────────────── #
    living = ""
    m = re.search(r"(?:Area Under Air|Under Air)\D{0,6}([\d,]+)",
                  _clean(soup.get_text(" ", strip=True)))
    if m:
        living = m.group(1).replace(",", "")
    gross = _clean(f("Total Square Feet*", "Total Square Feet")).replace(",", "")

    full = re.sub(r"\D", "", f("Full Baths") or "0") or "0"
    half = re.sub(r"\D", "", f("Half Baths") or "0") or "0"
    baths_v = int(full) + 0.5 * int(half)
    baths = (str(int(baths_v)) if baths_v and float(baths_v).is_integer()
             else (str(baths_v) if baths_v else ""))

    buildings: list[BuildingDetail] = []
    if f("Year Built") or f("Bldg Type"):
        buildings.append(BuildingDetail(
            building_number=1, site_address=site_address,
            building_type=_clean(f("Bldg Type")),
            year_built=_clean(f("Year Built")), building_value="",
            stories=re.sub(r"[^\d.]", "", f("Stories")),
            bedrooms=re.sub(r"\D", "", f("Bed Rooms", "Bedrooms")),
            baths=baths if (full != "0" or half != "0") else "",
            gross_area=gross, heated_area=living or gross, effective_area=gross,
            exterior_wall=_clean(f("Exterior Wall 1")),
            roof_structure=_clean(f("Roof Structure")),
            roofing_cover=_clean(f("Roof Cover")),
            interior_wall=_clean(f("Interior Wall 1")),
            flooring=_clean(f("Floor Type 1")),
            heating_fuel=_clean(f("Heat Fuel")),
            heating_type=_clean(f("Heat Type")),
            air_conditioning=_clean(f("Air Condition Desc.")),
        ))

    # ── values ─────────────────────────────────────────────────────────── #
    def _newest(tbl_pred, *labels):
        for tbl in soup.find_all("table"):
            ths = [_clean(c.get_text()) for c in tbl.find_all("th")]
            if ths[:1] == ["Tax Year"] and tbl_pred(tbl):
                got = {}
                for _, cells in _rows(tbl):
                    if len(cells) >= 2 and cells[0] in labels:
                        got[cells[0]] = cells[1]
                return got
        return {}

    vals = _newest(lambda t: "Total Market Value" in t.get_text(),
                   "Improvement Value", "Land Value", "Total Market Value")
    av = _newest(lambda t: "Assessed Value" in t.get_text() and "Taxable Value" in t.get_text(),
                 "Assessed Value", "Taxable Value")
    values = ValueSummary(
        total_building_value_certified=_money(vals.get("Improvement Value")),
        total_building_value_progress="",
        extra_feature_value_certified="", extra_feature_value_progress="",
        land_value_market_certified=_money(vals.get("Land Value")),
        land_value_market_progress="",
        just_value_certified=_money(vals.get("Total Market Value")), just_value_progress="",
        assessed_value_certified=_money(av.get("Assessed Value")), assessed_value_progress="",
        taxable_value_certified=_money(av.get("Taxable Value")),
    )

    # ── sales ──────────────────────────────────────────────────────────── #
    sales: list[SaleRecord] = []
    st = soup.find(id="salesTable")
    if st is not None:
        for _, cells in _rows(st):
            if len(cells) >= 4 and re.search(r"\d{4}", cells[0]) and cells[0] != "Sales Date":
                sales.append(SaleRecord(
                    book_page=cells[2].replace(" ", ""), sale_date=cells[0],
                    sale_price=_money(cells[1]), deed_type=cells[3] if len(cells) > 3 else "",
                    qualified="", vacant_improved=""))

    # ── extra features ─────────────────────────────────────────────────── #
    feats: list[BuildingFeature] = []
    for tbl in soup.find_all("table"):
        ths = [_clean(c.get_text()) for c in tbl.find_all("th")]
        if ths[:3] == ["Description", "Year Built", "Units"]:
            for _, cells in _rows(tbl):
                if len(cells) >= 3 and cells[0] != "Description":
                    feats.append(BuildingFeature(
                        line=str(len(feats) + 1), feature_code="",
                        description=cells[0], building="", length="", width="",
                        total_units=cells[2], value=""))
            break

    # ── land ───────────────────────────────────────────────────────────── #
    land: list[LandRecord] = []
    for tbl in soup.find_all("table"):
        ths = [_clean(c.get_text()) for c in tbl.find_all("th")]
        if ths[:2] == ["Land Line #", "Description"]:
            for _, cells in _rows(tbl):
                if len(cells) >= 3 and cells[0].isdigit():
                    land.append(LandRecord(
                        line=cells[0], code="", use_description=cells[1],
                        zoning=cells[2] if len(cells) > 2 else "", front="", depth="",
                        category="", land_units=cells[3] if len(cells) > 3 else "",
                        land_type="acres",
                        land_value=values.land_value_market_certified if len(land) == 0 else ""))
            break

    return PropertyRecord(
        re_number=parcel, owner_name=owner,
        mailing_address=mail_address, mailing_city_state_zip=mail_csz,
        site_address=site_address, site_city_state_zip=site_csz,
        tax_district=municipality,
        property_use_code=use_code, property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code="", subdivision_name="",
        total_area=_clean(f("Acres")),
        legal_description=[], official_record_book_page=sales[0].book_page if sales else "",
        tile_number=parcel,
        values=values, sales_history=sales, extra_features=feats,
        land_records=land, buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )


def extract_pcn(autocomplete_json: list) -> list[tuple[str, str]]:
    """[(pcn17, text), ...] from the AutoComplete JSON (strips the 'P:' prefix)."""
    out = []
    for item in autocomplete_json or []:
        pcn = _clean(item.get("pcn"))
        if pcn.startswith("P:"):
            pcn = pcn[2:]
        pcn = re.sub(r"\D", "", pcn)
        if pcn:
            out.append((pcn, _clean(item.get("text"))))
    return out
