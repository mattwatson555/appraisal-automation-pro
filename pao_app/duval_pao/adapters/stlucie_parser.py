"""
St. Lucie County PAO parser (api.paslc.gov record-card JSON)
============================================================
Assembles a normalized ``PropertyRecord`` from the per-resource JSON arrays
returned by the recordcard API. Pure JSON — no HTML. Verified live June 2026.

Resources (each = JSON list; pick the latest YearID):
  baserecordcard : ParcelID, SiteAddress, SiteCity, DistrictGroup, SecTnRng,
                   Zoning, LUC (use code), Owner1/2/3, Street1/Street2/City/
                   State/Zip (mailing), LegalDescription.
  building       : per building — ExtTypeDescription, StoryHeightDescription,
                   YearBlt, EffYearBlt, RoofCoverDescription, RoofStructDescription,
                   FrameDescription, PrimeWallDescription, FinishedArea, GrossArea,
                   NumofBedrooms, FullBath, ThreeQuarterBath, HalfBath,
                   HeatTypeDescription, PrimaryFloorsDescription, PercentAirConditioned.
  assessmentvalue: per year/category — TotalAppraisedLandValue,
                   TotalAppraisedBuildingValue, TotalAppraisedSFYIValue,
                   TotalAssessedValue, TotalAppraisedValue (= just), TotalTaxableValue.
  sale           : SaleDate, SalePrice, DeedType, Book, Page, Grantor,
                   NALCodeDescription (qualification).
  totalArea      : TotalArea (gross), TotalFinishedArea (living), TotalSF (lot),
                   TotalAcres.
  sfyi           : outbuildings / yard items (OutbuildingDescription, Quantity,
                   Units, YearBuilt) — no value published.
"""
from __future__ import annotations

import re
from datetime import datetime

from ..models.property import (
    BuildingDetail,
    BuildingFeature,
    LandRecord,
    PropertyRecord,
    SaleRecord,
    ValueSummary,
)


def _clean(s) -> str:
    return re.sub(r"\s+", " ", str(s if s is not None else "")).strip()


def _money(n) -> str:
    try:
        n = int(round(float(n)))
    except (TypeError, ValueError):
        return ""
    return f"${n:,}" if n else ""


def _num(n) -> str:
    if n in (None, ""):
        return ""
    try:
        f = float(n)
    except (TypeError, ValueError):
        return _clean(n)
    return str(int(f)) if f.is_integer() else str(f)


def _iso_to_mdy(s: str) -> str:
    s = _clean(s)
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    return f"{int(m.group(2))}/{int(m.group(3))}/{m.group(1)}" if m else s


def _latest(rows: list, by: str = "YearID") -> dict:
    rows = [r for r in (rows or []) if isinstance(r, dict)]
    if not rows:
        return {}
    return max(rows, key=lambda r: (r.get(by) or 0))


def _baths(b: dict) -> str:
    full = float(b.get("FullBath") or 0)
    tq = float(b.get("ThreeQuarterBath") or 0)
    half = float(b.get("HalfBath") or 0)
    total = full + 0.75 * tq + 0.5 * half
    if not total:
        return ""
    return str(int(total)) if float(total).is_integer() else str(round(total, 2))


def parse_stlucie_record(card: dict, parcel_id: str = "",
                         source_url: str = "") -> PropertyRecord:
    base = _latest(card.get("baserecordcard"))
    val = _latest(card.get("assessmentvalue"))
    area = _latest(card.get("totalArea"))

    re_number = _clean(base.get("ParcelID")) or _clean(parcel_id)

    owner = ", ".join(x for x in (_clean(base.get("Owner1")),
                                  _clean(base.get("Owner2")),
                                  _clean(base.get("Owner3"))) if x)

    mail_addr = " ".join(x for x in (_clean(base.get("Street1")),
                                     _clean(base.get("Street2"))) if x)
    mcity = _clean(base.get("City"))
    mstate = _clean(base.get("State")) or "FL"
    mzip = _clean(base.get("Zip"))
    mail_csz = f"{mcity}, {mstate} {mzip}".strip().rstrip(",") if mcity else ""

    site_address = _clean(base.get("SiteAddress"))
    site_city = _clean(base.get("SiteCity"))
    site_csz = (f"{site_city}, FL {mzip}".strip().rstrip()
                if (site_city and mcity and mcity.upper() == site_city.upper())
                else (f"{site_city}, FL" if site_city else ""))
    site_csz = _clean(site_csz)

    use_code = _clean(base.get("LUC"))

    # ── buildings ──────────────────────────────────────────────────────── #
    buildings: list[BuildingDetail] = []
    for b in card.get("building") or []:
        if not isinstance(b, dict):
            continue
        ac = b.get("PercentAirConditioned")
        buildings.append(BuildingDetail(
            building_number=int(b.get("BuildingSequence") or (len(buildings) + 1)),
            site_address=site_address,
            building_type=_clean(b.get("ExtTypeDescription")),
            year_built=_num(b.get("YearBlt")),
            building_value="",
            stories=_clean(b.get("StoryHeightDescription")),
            bedrooms=_num(b.get("NumofBedrooms")),
            baths=_baths(b),
            gross_area=_num(b.get("GrossArea")),
            heated_area=_num(b.get("FinishedArea")),
            effective_area=_num(b.get("GrossArea")),
            exterior_wall=_clean(b.get("PrimeWallDescription")),
            roof_structure=_clean(b.get("RoofStructDescription")),
            roofing_cover=_clean(b.get("RoofCoverDescription")),
            interior_wall=_clean(b.get("PrimeIntWallDescription")),
            flooring=_clean(b.get("PrimaryFloorsDescription")),
            heating_fuel=_clean(b.get("HeatFuelDescription")),
            heating_type=_clean(b.get("HeatTypeDescription")),
            air_conditioning=("Central" if ac and float(ac or 0) > 0 else ""),
        ))

    use_desc = buildings[0].building_type if buildings else ""

    # ── values ─────────────────────────────────────────────────────────── #
    values = ValueSummary(
        total_building_value_certified=_money(val.get("TotalAppraisedBuildingValue")),
        total_building_value_progress="",
        extra_feature_value_certified=_money(val.get("TotalAppraisedSFYIValue")),
        extra_feature_value_progress="",
        land_value_market_certified=_money(val.get("TotalAppraisedLandValue")),
        land_value_market_progress="",
        just_value_certified=_money(val.get("TotalAppraisedValue")),
        just_value_progress="",
        assessed_value_certified=_money(val.get("TotalAssessedValue")),
        assessed_value_progress="",
        taxable_value_certified=_money(val.get("TotalTaxableValue")),
    )

    # ── land (single synthesized line from totalArea) ──────────────────── #
    land: list[LandRecord] = []
    if area:
        land.append(LandRecord(
            line="1", code="", use_description="", zoning=_clean(base.get("Zoning")),
            front="", depth="", category="",
            land_units=_num(area.get("TotalSF")), land_type="SF",
            land_value=_money(val.get("TotalAppraisedLandValue"))))

    # ── sales ──────────────────────────────────────────────────────────── #
    sales: list[SaleRecord] = []
    for sh in card.get("sale") or []:
        if not isinstance(sh, dict):
            continue
        book, page = _clean(sh.get("Book")), _clean(sh.get("Page"))
        bp = f"{book}/{page}" if (book and page) else ""
        sales.append(SaleRecord(
            book_page=bp,
            sale_date=_iso_to_mdy(sh.get("SaleDate")),
            sale_price=_money(sh.get("SalePrice")),
            deed_type=_clean(sh.get("DeedType")),
            qualified=_clean(sh.get("NALCodeDescription")),
            vacant_improved="",
        ))
    sales.sort(key=lambda s: s.sale_date.split("/")[::-1], reverse=True)

    # ── extra features (SFYI) ──────────────────────────────────────────── #
    feats: list[BuildingFeature] = []
    for x in card.get("sfyi") or []:
        if not isinstance(x, dict):
            continue
        desc = _clean(x.get("OutbuildingDescription"))
        if not desc:
            continue
        feats.append(BuildingFeature(
            line=str(x.get("SeqNumber") or (len(feats) + 1)),
            feature_code=_clean(x.get("OutbuildingCode")),
            description=desc, building=_clean(x.get("BuildingID")),
            length="", width="",
            total_units=_num(x.get("Units")), value=""))

    legal = _clean(base.get("LegalDescription"))

    return PropertyRecord(
        re_number=re_number,
        owner_name=owner,
        mailing_address=mail_addr,
        mailing_city_state_zip=mail_csz,
        site_address=site_address,
        site_city_state_zip=site_csz,
        tax_district=_clean(base.get("DistrictGroup")),
        property_use_code=use_code,
        property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code="",
        subdivision_name="",
        total_area=_num(area.get("TotalAcres")) if area else "",
        legal_description=[legal] if legal else [],
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number=_clean(base.get("SecTnRng")),
        values=values,
        sales_history=sales,
        extra_features=feats,
        land_records=land,
        buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )
