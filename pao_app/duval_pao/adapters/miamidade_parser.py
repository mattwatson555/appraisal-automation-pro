"""
Miami-Dade County PAO parser (apps.miamidadepa.gov PaServicesProxy JSON)
========================================================================
Maps the GetPropertySearchByFolio JSON to a normalized PropertyRecord.
Pure JSON. Verified live June 2026.

Detail JSON sections:
  PropertyInfo : FolioNumber (formatted), DORCode/DORDescription, YearBuilt,
      BedroomCount, BathroomCount, HalfBathroomCount, FloorCount,
      BuildingHeatedArea (living), BuildingGrossArea (gross), LotSize,
      Subdivision/Neighborhood.
  OwnerInfos[] : Name, PercentageOwn.
  MailingAddress: Address1/2/3, City, State, ZipCode.
  SiteAddress[]: Address "street, City, FL zip", City, Zip, StreetNumber/Name.
  Assessment.AssessmentInfos[] (per year, newest first): TotalValue (=just),
      LandValue, BuildingOnlyValue, ExtraFeatureValue, AssessedValue, Year.
  Taxable.TaxableInfos[] (per year): CountyTaxableValue.
  SalesInfos[] : DateOfSale (m/d/yyyy), SalePrice, SaleInstrument (deed),
      OfficialRecordBook/Page, QualifiedFlag (Q/U), VacantFlag, Grantor/Grantee.
  Land.Landlines[] : CalculatedValue, Units, UnitType, LandUse, Zone.
  ExtraFeature.ExtraFeatureInfos[] : Description, Units, DepreciatedValue, year.
  LegalDescription.Description : pipe-separated legal lines.

Miami-Dade exposes beds/baths/year/areas/values/sales/land but NOT exterior
wall / roof material in this JSON (BuildingInfos are cost segments).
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


def _first(v):
    return v[0] if isinstance(v, list) and v else {}


def parse_miamidade_record(d: dict, source_url: str = "") -> PropertyRecord:
    pi = d.get("PropertyInfo") or {}

    re_number = _clean(pi.get("FolioNumber"))

    owner = "; ".join(_clean(o.get("Name")) for o in (d.get("OwnerInfos") or [])
                      if _clean(o.get("Name")))

    mail = d.get("MailingAddress") or {}
    mail_address = " ".join(_clean(mail.get(f"Address{i}")) for i in (1, 2, 3)
                            if _clean(mail.get(f"Address{i}")))
    mcity = _clean(mail.get("City"))
    mstate = _clean(mail.get("State")) or "FL"
    mzip = _clean(mail.get("ZipCode"))
    mail_csz = f"{mcity}, {mstate} {mzip}".strip().rstrip(",") if mcity else ""

    sa = _first(d.get("SiteAddress"))
    site_full = _clean(sa.get("Address"))
    site_address = site_full.split(",")[0].strip() if site_full else ""
    scity = _clean(sa.get("City"))
    szip = _clean(sa.get("Zip")).replace("-0000", "")
    site_csz = f"{scity}, FL {szip}".strip().rstrip() if scity else ""

    use_code = _clean(pi.get("DORCode"))
    use_desc = _clean(pi.get("DORDescription"))

    # ── values (latest assessment year) ────────────────────────────────── #
    av = _first(d.get("Assessment", {}).get("AssessmentInfos"))
    tx = _first(d.get("Taxable", {}).get("TaxableInfos"))
    values = ValueSummary(
        total_building_value_certified=_money(av.get("BuildingOnlyValue")),
        total_building_value_progress="",
        extra_feature_value_certified=_money(av.get("ExtraFeatureValue")),
        extra_feature_value_progress="",
        land_value_market_certified=_money(av.get("LandValue")),
        land_value_market_progress="",
        just_value_certified=_money(av.get("TotalValue")), just_value_progress="",
        assessed_value_certified=_money(av.get("AssessedValue")), assessed_value_progress="",
        taxable_value_certified=_money(tx.get("CountyTaxableValue")),
    )

    # ── building ──────────────────────────────────────────────────────── #
    buildings: list[BuildingDetail] = []
    if pi.get("YearBuilt") or pi.get("BedroomCount") or pi.get("BuildingHeatedArea"):
        full = float(pi.get("BathroomCount") or 0)
        half = float(pi.get("HalfBathroomCount") or 0)
        bv = full + 0.5 * half
        baths = (str(int(bv)) if bv and float(bv).is_integer() else (str(bv) if bv else ""))
        yr = _clean(pi.get("YearBuilt"))
        ym = re.search(r"(19|20)\d{2}", yr)
        buildings.append(BuildingDetail(
            building_number=1, site_address=site_address,
            building_type=use_desc.split(":")[0].strip(),
            year_built=ym.group(0) if ym else "",
            building_value=_money(av.get("BuildingOnlyValue")),
            stories=_num(pi.get("FloorCount")),
            bedrooms=_num(pi.get("BedroomCount")),
            baths=baths,
            gross_area=_num(pi.get("BuildingGrossArea")),
            heated_area=_num(pi.get("BuildingHeatedArea")),
            effective_area=_num(pi.get("BuildingGrossArea")),
            exterior_wall="", roof_structure="", roofing_cover="",
            interior_wall="", flooring="", heating_fuel="", heating_type="",
            air_conditioning=""))

    # ── land (latest roll year only) ───────────────────────────────────── #
    land: list[LandRecord] = []
    _lls = (d.get("Land") or {}).get("Landlines") or []
    if _lls:
        _ly = max((ll.get("RollYear") or 0) for ll in _lls)
        _lls = [ll for ll in _lls if (ll.get("RollYear") or 0) == _ly] or _lls
    for l in _lls:
        land.append(LandRecord(
            line=str(len(land) + 1), code="",
            use_description=_clean(l.get("LandUse")), zoning=_clean(l.get("Zone")),
            front=_num(l.get("FrontFeet")), depth=_num(l.get("Depth")),
            category="", land_units=_num(l.get("Units")),
            land_type=_clean(l.get("UnitType")),
            land_value=_money(l.get("CalculatedValue"))))

    # ── sales ─────────────────────────────────────────────────────────── #
    sales: list[SaleRecord] = []
    for sh in d.get("SalesInfos") or []:
        book, page = _clean(sh.get("OfficialRecordBook")), _clean(sh.get("OfficialRecordPage"))
        q = _clean(sh.get("QualifiedFlag")).upper()
        vf = _clean(sh.get("VacantFlag")).upper().replace("\x00", "")
        sales.append(SaleRecord(
            book_page=f"{book}/{page}" if (book and page) else "",
            sale_date=_clean(sh.get("DateOfSale")),
            sale_price=_money(sh.get("SalePrice")),
            deed_type=_clean(sh.get("SaleInstrument")),
            qualified=("Q" if q.startswith("Q") else ("U" if q else "")),
            vacant_improved=("V" if vf in ("V", "1", "Y") else ("I" if buildings else ""))))

    # ── extra features ─────────────────────────────────────────────────── #
    feats: list[BuildingFeature] = []
    for x in (d.get("ExtraFeature") or {}).get("ExtraFeatureInfos") or []:
        desc = _clean(x.get("Description"))
        if not desc:
            continue
        feats.append(BuildingFeature(
            line=str(len(feats) + 1), feature_code=_clean(x.get("UseCode")),
            description=desc, building="", length="", width="",
            total_units=_num(x.get("Units")), value=_money(x.get("DepreciatedValue"))))

    legal_raw = _clean((d.get("LegalDescription") or {}).get("Description"))
    legal = [s.strip() for s in legal_raw.split("|") if s.strip()] if legal_raw else []

    return PropertyRecord(
        re_number=re_number, owner_name=owner,
        mailing_address=mail_address, mailing_city_state_zip=mail_csz,
        site_address=site_address, site_city_state_zip=site_csz,
        tax_district=_clean(pi.get("Municipality")),
        property_use_code=use_code, property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code=_clean(pi.get("Subdivision")),
        subdivision_name=_clean(pi.get("SubdivisionDescription")),
        total_area=_num(pi.get("LotSize")),
        legal_description=legal,
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number=re_number,
        values=values, sales_history=sales, extra_features=feats,
        land_records=land, buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )
