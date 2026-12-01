"""
Martin County PAO parser (pamartinfl.gov) — plain HTTP, embedded JSON + detail HTML
===================================================================================
RICH county. Two sources, both plain HTTP (verified live June 2026):

1. Search results page `/app/search/real-property?search=...&searchField=all`
   embeds a JSON blob `...,"results":{"records":[ {...} ]}` — each record carries
   the full core data: AIN (internal id), PIN (parcel), owner, situs, mailing,
   PropertyUseClass, all values (land/impr/total/assessed/exempt/taxable), the
   most-recent sale (date/price/grantor/deed/book-page), legal, subdivision,
   acres, district.
2. Detail card `/app/search/view/{AIN}` is server-rendered HTML whose
   "Building Information" block carries construction detail (year built, beds,
   full/half baths, finished area, wall, exterior cover, roof cover, stories).

`build_record(rec_json, detail_html)` merges the two. Values reconcile
(land + improvement = total market). Sample PIN 01-38-40-011-000-00040-3
(JONES, 2790 SW MURPHY RD PALM CITY): 0100 Single Family, 2003, 3bd/2ba, 2,196 SF
concrete block / stucco / metal roof; land $247,500 + impr $278,820 = $526,320.
"""
from __future__ import annotations

import json
import re
from datetime import datetime

from ..models.property import (
    BuildingDetail,
    LandRecord,
    PropertyRecord,
    SaleRecord,
    ValueSummary,
)


def _clean(s) -> str:
    return re.sub(r"\s+", " ", str(s if s is not None else "")).strip()


def _money(v) -> str:
    if v in (None, "", 0, "0"):
        return ""
    n = re.sub(r"[^\d]", "", str(v).split(".")[0])
    try:
        return f"${int(n):,}" if n else ""
    except ValueError:
        return ""


def _date(s) -> str:
    s = _clean(s)
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return f"{m.group(2)}/{m.group(3)}/{m.group(1)}"
    return s


def extract_records(html: str) -> list[dict]:
    """Pull results.records[] out of the embedded JSON blob."""
    i = html.find('"results"')
    if i < 0:
        return []
    j = html.find("{", i)
    depth = 0
    for k in range(j, len(html)):
        if html[k] == "{":
            depth += 1
        elif html[k] == "}":
            depth -= 1
            if depth == 0:
                try:
                    obj = json.loads(html[j:k + 1])
                except Exception:
                    return []
                recs = obj.get("records", [])
                return recs if isinstance(recs, list) else []
    return []


_BLABELS = {"Building Type", "Year Built", "Bedrooms", "Finished Area", "Wall",
            "Full Baths", "Exterior Cover", "Number of Units", "Half Baths",
            "Roof Cover", "Wall Height", "Stories", "Max Stories"}


def _parse_detail(detail_html: str) -> dict:
    """Building characteristics from the detail card's Building Information block."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(detail_html, "html.parser")
    text = re.sub(r"[ \t]+", " ", soup.get_text("\n", strip=True))
    lines = [_clean(l) for l in text.split("\n") if _clean(l)]
    b: dict = {}
    for i, l in enumerate(lines):
        if l in _BLABELS and i + 1 < len(lines) and lines[i + 1] not in _BLABELS:
            b.setdefault(l, lines[i + 1])
    return b


def _sf(v) -> str:
    return _clean(re.sub(r"\s*SF\s*$", "", v or "", flags=re.I))


def build_record(rec: dict, detail_html: str = "", source_url: str = "") -> PropertyRecord:
    pin = _clean(rec.get("PIN"))
    owner = _clean(rec.get("PrimaryOwner"))
    sec = _clean(rec.get("SecondaryOwner"))
    if sec:
        owner = f"{owner} & {sec}" if owner else sec

    situs_full = _clean(rec.get("SitusAddress") or rec.get("FullSitusAddress"))
    scity = _clean(rec.get("SitusCity"))
    site_street = situs_full
    if scity:
        site_street = re.sub(r"\s+" + re.escape(scity) + r"\s+FL\s*$", "", situs_full, flags=re.I).strip()
    site_csz = f"{scity}, FL".strip(", ") if scity else ""

    mail_street = _clean(rec.get("MailAddrLine1"))
    mcsz = _clean(rec.get("MailCityStateZip"))
    mail_csz = re.sub(r"^(.*?)\s+(FL)\s+(\d{5})", r"\1, \2 \3", mcsz) if mcsz else ""
    if not mail_street:
        mail_street, mail_csz = site_street, site_csz

    use_raw = _clean(rec.get("PropertyUseClass"))           # "0100 - 0100 Single Family"
    use_code, use_desc = use_raw, ""
    m = re.match(r"^(\S+)\s*-\s*(?:\S+\s+)?(.*)$", use_raw)
    if m:
        use_code = m.group(1)
        use_desc = _clean(m.group(2))

    land = rec.get("LandMarketValue")
    impr = rec.get("ImprovementMarketValue")
    values = ValueSummary(
        total_building_value_certified=_money(impr), total_building_value_progress="",
        extra_feature_value_certified="", extra_feature_value_progress="",
        land_value_market_certified=_money(land), land_value_market_progress="",
        just_value_certified=_money(rec.get("TotalMarketValue")), just_value_progress="",
        assessed_value_certified=_money(rec.get("AssessedValue")), assessed_value_progress="",
        taxable_value_certified=_money(rec.get("CountyTaxableValue")),
    )

    # sale (most recent) from the JSON record
    sales: list[SaleRecord] = []
    if rec.get("SalePrice") or rec.get("SaleDate"):
        sales.append(SaleRecord(
            book_page=_clean(rec.get("FullBookPage")),
            sale_date=_date(rec.get("SaleDate")),
            sale_price=_money(rec.get("SalePrice")),
            deed_type=_clean(rec.get("DeedType")),
            qualified="", vacant_improved=""))

    # building characteristics from the detail card
    buildings: list[BuildingDetail] = []
    b = _parse_detail(detail_html) if detail_html else {}
    if b or impr:
        full_b = _clean(b.get("Full Baths"))
        half_b = _clean(b.get("Half Baths"))
        baths = full_b
        if half_b and half_b not in ("0", ""):
            baths = f"{full_b}/{half_b}H" if full_b else f"0/{half_b}H"
        fin = _sf(b.get("Finished Area"))
        buildings.append(BuildingDetail(
            building_number=1, site_address=site_street,
            building_type=_clean(b.get("Building Type")) or use_desc,
            year_built=_clean(b.get("Year Built")),
            building_value=_money(impr),
            stories=_clean(b.get("Stories") or b.get("Max Stories")),
            bedrooms=_clean(b.get("Bedrooms")), baths=baths,
            gross_area=fin, heated_area=fin, effective_area=fin,
            exterior_wall=_clean(b.get("Wall")),
            roof_structure="", roofing_cover=_clean(b.get("Roof Cover")),
            interior_wall="", flooring="", heating_fuel="", heating_type="",
            air_conditioning=""))

    # land
    land_lines: list[LandRecord] = []
    acres = rec.get("LegalAcres")
    if acres:
        land_lines.append(LandRecord(
            line="1", code=use_code, use_description=use_desc, zoning="",
            front="", depth="", category="", land_units=f"{acres} AC",
            land_type="Acres", land_value=_money(land)))

    legal = _clean(rec.get("LegalDescription"))
    return PropertyRecord(
        re_number=pin, owner_name=owner,
        mailing_address=mail_street, mailing_city_state_zip=mail_csz,
        site_address=site_street, site_city_state_zip=site_csz,
        tax_district=_clean(rec.get("Districtdescr")),
        property_use_code=use_code, property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code="", subdivision_name=_clean(rec.get("Subdivision")),
        total_area=f"{acres} AC" if acres else "",
        legal_description=[legal] if legal else [],
        official_record_book_page=_clean(rec.get("FullBookPage")),
        tile_number=str(rec.get("AIN") or ""),
        values=values, sales_history=sales, extra_features=[],
        land_records=land_lines, buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )
