"""
Marion County PAO parser (pa.marion.fl.us PRC.aspx Property Record Card)
========================================================================
RICH county, PLAIN HTTP. The PA site is DevExpress ASP.NET **WebForms**, which
renders server-side — so the Property Record Card is a normal GET, no Playwright.
Verified live June 2026.

Detail: GET PRC.aspx?key={ALT_KEY}. The card carries:
  * header  — parcel, Prime Key, Owner + mailing, Millage, PC (use code), Acres,
              Situs (site address)
  * value   — "{year} Certified Value": Land Just / Buildings / Miscellaneous /
              Total Just / Total Assessed / Exemptions / Total Taxable / School
              Taxable (land+buildings+misc == total just; income parcels show N/A)
  * building— "Building Characteristics": Year Built, Bedrooms, Fixture-baths
              (3-Fixture = full, 2-Fixture = half), and a sections table whose
              first RES row gives Exterior Walls / Stories / Total Flr Area (living)
  * legal   — "Property Description"; sales — "Property Transfer History";
              land — "Land Data".

Sample key 3930959 (parcel 8003-0338321, 329 MARION OAKS BLVD OCALA): PC 01,
2021, 3bd / 2 full baths, 1,351 SF, CONC BLK-STUCO; land $10,296 + buildings
$217,306 + misc $684 = just $228,286 (reconciles); taxable $228,286.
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

# Marion County municipalities / situs cities (longest first for suffix match)
_CITIES = sorted([
    "FORT MCCOY", "SILVER SPRINGS", "EASTLAKE WEIR", "OCKLAWAHA", "SUMMERFIELD",
    "DUNNELLON", "BELLEVIEW", "MORRISTON", "WEIRSDALE", "FELLOWSHIP", "MCINTOSH",
    "REDDICK", "ANTHONY", "CANDLER", "LOWELL", "CITRA", "SPARR", "OCALA",
], key=len, reverse=True)

_PC_DESC = {
    "00": "Vacant Residential", "01": "Single Family", "02": "Mobile Home",
    "03": "Multi-Family", "04": "Condominium", "05": "Cooperative",
    "07": "Misc Residential", "08": "Multi-Family", "10": "Vacant Commercial",
}


def _clean(s) -> str:
    return re.sub(r"\s+", " ", str(s if s is not None else "")).strip()


def _money(s) -> str:
    s = str(s or "")
    if "n/a" in s.lower():
        return ""
    n = re.sub(r"[^\d]", "", s.split(".")[0])
    try:
        v = int(n or 0)
    except ValueError:
        return ""
    return f"${v:,}" if v else ""        # $0 -> "" (no value)


def _lines(html: str) -> list[str]:
    txt = re.sub(r"[ \t]+", " ", BeautifulSoup(html, "html.parser").get_text("\n", strip=True))
    return [_clean(l) for l in txt.split("\n") if _clean(l)]


def _first(pat, text, grp=1, flags=re.I):
    m = re.search(pat, text, flags)
    return _clean(m.group(grp)) if m else ""


def _split_situs(situs: str):
    s = _clean(situs)
    up = s.upper()
    for c in _CITIES:
        if up.endswith(c):
            return _clean(s[:len(s) - len(c)]), f"{c.title()}, FL"
    return s, ""


def parse_marion_prc(html: str, parcel: str = "", key: str = "", source_url: str = "") -> PropertyRecord:
    lines = _lines(html)
    flat = "\n".join(lines)

    re_number = _clean(parcel)
    for i, l in enumerate(lines):                 # "{year} Property Record Card" then parcel
        if re.match(r"^\d{4} Property Record Card$", l) and i + 1 < len(lines):
            cand = lines[i + 1]
            if re.match(r"^[\dA-Z]+(?:-[\dA-Z]+)+$", cand):
                re_number = cand
            break
    if not re_number:
        re_number = _clean(parcel)
    prime_key = _first(r"Prime Key:\s*(\d+)", flat) or _clean(key)

    # owner + mailing: lines after "Property Information" until "Taxes"
    owner_parts, mail_parts = [], []
    for i, l in enumerate(lines):
        if l == "Property Information":
            for nx in lines[i + 1:i + 7]:
                if nx.startswith("Taxes") or nx.startswith("Map ID"):
                    break
                (mail_parts if (mail_parts or re.match(r"^\d", nx)) else owner_parts).append(nx)
            break
    owner = " ".join(owner_parts) if owner_parts else (mail_parts[0] if mail_parts else "")
    mail_address = mail_parts[0] if mail_parts else ""
    mail_csz = mail_parts[-1] if len(mail_parts) > 1 else ""

    pc = _first(r"\nPC:\s*\n?\s*(\w+)", flat)
    use_desc = _PC_DESC.get(pc[:2], "")
    acres = _first(r"Acres:\s*([\d.]+)", flat)
    site_address, site_csz = _split_situs(_first(r"Situs:\s*([^\n]+)", flat))

    # value block: $-sequence after "Certified Value" (positional)
    vstart = re.search(r"Certified (?:Property )?Value", flat)
    vals = []
    if vstart:
        seg = flat[vstart.end():]
        seg = seg[:seg.find("Ex Codes")] if "Ex Codes" in seg else seg[:600]
        vals = re.findall(r"(\$[\d,]+|N/A)", seg)
    g = lambda i: _money(vals[i]) if i < len(vals) else ""
    values = ValueSummary(
        total_building_value_certified=g(1), total_building_value_progress="",
        extra_feature_value_certified=g(2), extra_feature_value_progress="",
        land_value_market_certified=g(0), land_value_market_progress="",
        just_value_certified=g(3), just_value_progress="",
        assessed_value_certified=g(4), assessed_value_progress="",
        taxable_value_certified=g(6),
    )

    # building characteristics
    year_built = _first(r"Building Characteristics.*?Year Built\s*\n\s*((?:18|19|20)\d{2})", flat, flags=re.I | re.S)
    beds = _first(r"Bedrooms:\s*(\d+)", flat)
    full_b = re.findall(r"([34]) Fixture Baths:\s*(\d+)", flat)   # 3- & 4-fixture = full
    half_b = _first(r"2 Fixture Baths:\s*(\d+)", flat)
    full_n = sum(int(n) for _, n in full_b) if full_b else 0
    baths = (f"{full_n}/{half_b}H" if half_b and half_b != "0" else str(full_n)) if (full_n or half_b) else ""

    ext_wall, stories, living = _building_section(lines)

    buildings: list[BuildingDetail] = []
    if year_built or beds or g(1):
        buildings.append(BuildingDetail(
            building_number=1, site_address=site_address,
            building_type=use_desc, year_built=year_built,
            building_value=g(1), stories=stories, bedrooms=beds, baths=baths,
            gross_area=living, heated_area=living, effective_area=living,
            exterior_wall=ext_wall, roof_structure="", roofing_cover="",
            interior_wall="", flooring="", heating_fuel="", heating_type="",
            air_conditioning=""))

    # legal: lines between "Property Description" and "Land Data"
    legal_parts = []
    for i, l in enumerate(lines):
        if l == "Property Description":
            for nx in lines[i + 1:i + 9]:
                if nx.startswith("Land Data") or nx.startswith("Property Transfer"):
                    break
                legal_parts.append(nx)
            break
    legal = " ".join(legal_parts)

    sales = _sales(lines)
    land_lines = _land(lines, pc, use_desc, g(0))

    return PropertyRecord(
        re_number=re_number, owner_name=owner,
        mailing_address=mail_address, mailing_city_state_zip=mail_csz,
        site_address=site_address, site_city_state_zip=site_csz,
        tax_district=_first(r"Millage:\s*\n?\s*([^\n]+)", flat),
        property_use_code=pc, property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code="", subdivision_name="",
        total_area=f"{acres} AC" if acres else "",
        legal_description=[legal] if legal else [],
        official_record_book_page="",
        tile_number=prime_key,
        values=values, sales_history=sales, extra_features=[],
        land_records=land_lines, buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )


def _building_section(lines: list[str]):
    """Exterior wall / stories / living area from the first RES section row.

    The whole PRC is one nested layout table, so the building grid isn't a clean
    <table>. The residential sections grid is 10 columns —
    Type | ID | Exterior Walls | Stories | Year Built | Finished Attic |
    Bsmt Area | Bsmt Finish | Ground Floor Area | Total Flr Area — rendered as a
    flat run of lines after the "Total Flr Area" header.
    """
    for i, l in enumerate(lines):
        if l == "Total Flr Area":
            row = lines[i + 1:i + 11]
            if len(row) >= 10 and re.match(r"^[A-Z]{2,4}$", row[0]) \
                    and re.match(r"^(18|19|20)\d{2}$", row[4] or ""):
                return row[2], row[3], (row[9] or "").replace(",", "")
            break
    # fallback: scan for an "NN - NAME" exterior wall + the building's total area
    ext = ""
    for l in lines:
        m = re.match(r"^\d{2} - [A-Z].+", l)
        if m:
            ext = l
            break
    return ext, "", ""


def _sales(lines: list[str]) -> list[SaleRecord]:
    out: list[SaleRecord] = []
    for i, l in enumerate(lines):
        if l == "Property Transfer History":
            # rows look like: <book/page> <date m/d/yyyy> <instr> <code> <Q/U> <V/I> <$price>
            blob = " ".join(lines[i + 1:i + 30])
            for m in re.finditer(
                    r"(\d{3,5}[/-]\d{3,5})\s+(\d{1,2}/\d{1,2}/\d{4})\s+(\w+)\s+\S*\s*[QUVI/]*\s*(\$[\d,]+)",
                    blob):
                out.append(SaleRecord(
                    book_page=m.group(1), sale_date=m.group(2),
                    sale_price=_money(m.group(4)), deed_type=m.group(3),
                    qualified="", vacant_improved=""))
            break
    return out[:6]


def _land(lines: list[str], pc: str, use_desc: str, land_val: str) -> list[LandRecord]:
    for i, l in enumerate(lines):
        if l.startswith("Land Data"):
            blob = lines[i + 1:i + 30]
            m = re.search(r"(\d{4})\s+([\d.]+)\s+([\d.]+)\s+(\w+)", " ".join(blob))
            if m:
                return [LandRecord(
                    line="1", code=m.group(1), use_description=use_desc, zoning=m.group(4),
                    front=m.group(2), depth=m.group(3), category="",
                    land_units="", land_type="", land_value=land_val)]
            break
    return []


def extract_prc_keys(html: str, cap: int = 12) -> list[str]:
    out: list[str] = []
    for m in re.finditer(r"PRC\.aspx\?key=(\d+)", html):
        if m.group(1) not in out:
            out.append(m.group(1))
        if len(out) >= cap:
            break
    return out
