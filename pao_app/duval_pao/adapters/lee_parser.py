"""
Lee County PAO parser (leepa.org DisplayParcel.aspx NAL field block)
====================================================================
Parses the static "NAL File Data Fields" block (Florida DOR NAL standard,
F01..F92) embedded in the DisplayParcel page. Plain HTTP. Verified live
June 2026.

The on-page $ value tables are AJAX-loaded and ABSENT from the static GET, but
the NAL block (`FNN:  value <br/>`) is always present. Lee is a THIN county —
no bedrooms/bathrooms, no exterior wall/roof, and sales carry price but no
reliable date (NAL F38 = latest sale price). Zillow fills the gaps.

NAL field map (verified): F02 parcel/strap, F08 just/market, F11 assessed,
F13 taxable, F14 land value, F38 latest sale price, F41 land area sqft,
F44 actual year built, F45 effective year, F46 DOR use code, F47 total building
area, F51 owner, F52/F54/F56 site street/city/zip, F65 subdivision,
F75/F76/F77 township/range/section, F79/F81/F82 mailing street/city/zip.
"""
from __future__ import annotations

import re
from datetime import datetime

from ..models.property import (
    BuildingDetail,
    LandRecord,
    PropertyRecord,
    SaleRecord,
    ValueSummary,
)

_DOR_CLASS = {
    "00": "Vacant Residential", "01": "Single Family", "02": "Mobile Home",
    "03": "Multi-Family", "04": "Condominium", "05": "Cooperative",
    "07": "Misc Residential", "08": "Multi-Family <10", "09": "Residential Common",
}


def _clean(s) -> str:
    return re.sub(r"\s+", " ", str(s if s is not None else "").replace("�", "")).strip()


def _money(s) -> str:
    n = re.sub(r"[^\d]", "", (str(s) or "").split(".")[0])
    try:
        n = int(n or 0)
    except ValueError:
        return ""
    return f"${n:,}" if n else ""


def _nal(html: str) -> dict:
    return {f"F{m[0]}": _clean(m[1])
            for m in re.findall(r"F(\d{2}):\s*([^<]*?)\s*<br", html)}


def _strap(f02: str) -> str:
    d = _clean(f02)
    m = re.match(r"^(\w{2})(\w{2})(\w{2})(\w{2})(\w{5})(\w{4})$", d)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}-{m.group(4)}-{m.group(5)}.{m.group(6)}"
    return d


def parse_lee_record(html: str, folio: str = "", source_url: str = "") -> PropertyRecord:
    f = _nal(html)

    re_number = _strap(f.get("F02", "")) or _clean(folio)
    owner = _clean(f.get("F51"))

    site_address = _clean(f.get("F52"))
    scity = _clean(f.get("F54"))
    szip = _clean(f.get("F56"))
    site_csz = f"{scity}, FL {szip}".strip().rstrip() if scity else ""

    mail_address = _clean(f.get("F79")) or site_address
    mcity = _clean(f.get("F81")) or scity
    mzip = _clean(f.get("F82")) or szip
    mail_csz = f"{mcity}, FL {mzip}".strip().rstrip() if mcity else ""

    use_code = _clean(f.get("F46"))
    use_desc = _DOR_CLASS.get(use_code[:2], "")

    just = f.get("F08")
    land = f.get("F14")
    try:
        bldg_v = int(re.sub(r"\D", "", just or "0")) - int(re.sub(r"\D", "", land or "0"))
    except ValueError:
        bldg_v = 0

    values = ValueSummary(
        total_building_value_certified=_money(bldg_v) if bldg_v > 0 else "",
        total_building_value_progress="",
        extra_feature_value_certified="", extra_feature_value_progress="",
        land_value_market_certified=_money(land), land_value_market_progress="",
        just_value_certified=_money(just), just_value_progress="",
        assessed_value_certified=_money(f.get("F11")), assessed_value_progress="",
        taxable_value_certified=_money(f.get("F13")),
    )

    buildings: list[BuildingDetail] = []
    year = _clean(f.get("F44"))
    area = _clean(f.get("F47"))
    if (year and year != "0") or (area and area != "0"):
        buildings.append(BuildingDetail(
            building_number=1, site_address=site_address,
            building_type=use_desc, year_built=year if year != "0" else "",
            building_value=_money(bldg_v) if bldg_v > 0 else "",
            stories="", bedrooms="", baths="",
            gross_area=area if area != "0" else "",
            heated_area=area if area != "0" else "",
            effective_area=area if area != "0" else "",
            exterior_wall="", roof_structure="", roofing_cover="",
            interior_wall="", flooring="", heating_fuel="", heating_type="",
            air_conditioning=""))

    land_lines: list[LandRecord] = []
    lsqft = _clean(f.get("F41"))
    if lsqft and lsqft != "0":
        land_lines.append(LandRecord(
            line="1", code=use_code, use_description=use_desc, zoning="",
            front="", depth="", category="", land_units=lsqft, land_type="SF",
            land_value=_money(land)))

    # sales: NAL gives only the latest sale price (no reliable date)
    sales: list[SaleRecord] = []
    sp = _clean(f.get("F38"))
    if sp and sp != "0":
        sales.append(SaleRecord(
            book_page="", sale_date="", sale_price=_money(sp),
            deed_type="", qualified="", vacant_improved=""))

    # section/township/range
    str_parts = [_clean(f.get(k)) for k in ("F77", "F75", "F76")]
    tile = "-".join(p for p in str_parts if p)

    return PropertyRecord(
        re_number=re_number, owner_name=owner,
        mailing_address=mail_address, mailing_city_state_zip=mail_csz,
        site_address=site_address, site_city_state_zip=site_csz,
        tax_district="",
        property_use_code=use_code, property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code="", subdivision_name=_clean(f.get("F65")),
        total_area=lsqft if lsqft != "0" else "",
        legal_description=[], official_record_book_page="",
        tile_number=tile or _clean(folio),
        values=values, sales_history=sales, extra_features=[],
        land_records=land_lines, buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )


def extract_result_folios(html: str, cap: int = 12) -> list[str]:
    out: list[str] = []
    for m in re.finditer(r"DisplayParcel\.aspx\?FolioID=(\d+)", html):
        if m.group(1) not in out:
            out.append(m.group(1))
        if len(out) >= cap:
            break
    return out
