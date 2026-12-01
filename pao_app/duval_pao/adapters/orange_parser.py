"""
Orange County PAO parser (OCPA Azure JSON API)
==============================================
Assembles a normalized ``PropertyRecord`` from the OCPA ``api/PRC/*`` JSON
endpoints (fanned out by parcel id). Pure JSON. Verified live June 2026.

  general   GetPRCGeneralInfo   — parcelId, ownerName, propertyAddress,
            propertyCity/State/Zip, mailAddress/City/State/Zip, dorCode,
            dorDescription, prcTaxYear (the latest certified roll year).
  bldg      GetPRCPropFeatBldg  — per building: descBldg, dateBuilt, beds,
            baths, floors, grossArea, livingArea, extWall, intWall, bldgValue.
            (Orange publishes NO roof material.)
  values    GetPRCPropertyValues — landValue/buildingValue/featuresValue/
            marketValue(just)/assessedValue. CURRENT roll is uncertified → all
            -1; the adapter refetches with taxYear=prcTaxYear for certified
            values.
  certtaxes GetPRCCertifiedTaxes — per authority {taxType, assessedValue,
            exemption, taxValue(taxable)}. The CTY (General County) row is the
            county taxable.
  land      GetPRCPropFeatLand   — landDorCode, descShort, zoning, landValue.
  landarea  GetPRCPropFeatLandArea — acreage, sqft.
  legal     GetPRCPropFeatLegal  — propertyDescription.
  xfob      GetPRCPropFeatXfob   — extra features / outbuildings.
  sales     GetPRCSales          — saleDate, saleAmt, deedDesc, book, page,
            vacImpCode, buyer, seller.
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
    return f"${n:,}" if n and n > 0 else ""


def _num(n) -> str:
    if n in (None, "", -1):
        return ""
    try:
        f = float(n)
    except (TypeError, ValueError):
        return _clean(n)
    if f < 0:
        return ""
    return str(int(f)) if f.is_integer() else str(f)


def _iso_to_mdy(s) -> str:
    s = _clean(s)
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    return f"{int(m.group(2))}/{int(m.group(3))}/{m.group(1)}" if m else s


def _first(lst):
    return lst[0] if isinstance(lst, list) and lst else {}


def parse_orange_record(data: dict, source_url: str = "") -> PropertyRecord:
    g = data.get("general") or {}
    v = _first(data.get("values"))
    certtaxes = data.get("certtaxes") or []
    landarea = data.get("landarea") or {}

    re_number = _clean(g.get("parcelId"))
    owner = _clean(g.get("ownerName"))

    site_address = _clean(g.get("propertyAddress"))
    site_csz = ", ".join(x for x in (_clean(g.get("propertyCity")),
                                     f"{_clean(g.get('propertyState')) or 'FL'} "
                                     f"{_clean(g.get('propertyZip'))}".strip()) if x.strip())
    mail_address = _clean(g.get("mailAddress"))
    mail_csz = ", ".join(x for x in (_clean(g.get("mailCity")),
                                     f"{_clean(g.get('mailState')) or 'FL'} "
                                     f"{_clean(g.get('mailZip'))}".strip()) if x.strip())

    use_code = _clean(g.get("dorCode"))
    use_desc = _clean(g.get("dorDescription"))

    # ── buildings ──────────────────────────────────────────────────────── #
    buildings: list[BuildingDetail] = []
    for b in data.get("bldg") or []:
        if not isinstance(b, dict):
            continue
        yr = _clean(b.get("dateBuilt"))
        ym = re.match(r"(\d{4})", yr)
        buildings.append(BuildingDetail(
            building_number=int(b.get("buildingNum") or (len(buildings) + 1)),
            site_address=site_address,
            building_type=_clean(b.get("descBldg")),
            year_built=ym.group(1) if ym else "",
            building_value=_money(b.get("bldgValue")),
            stories=_num(b.get("floors")),
            bedrooms=_num(b.get("beds")),
            baths=_num(b.get("baths")),
            gross_area=_num(b.get("grossArea")),
            heated_area=_num(b.get("livingArea")),
            effective_area=_num(b.get("grossArea")),
            exterior_wall=_clean(b.get("extWall")),
            roof_structure="",
            roofing_cover="",
            interior_wall=_clean(b.get("intWall")),
            flooring="",
            heating_fuel="",
            heating_type="",
            air_conditioning="",
        ))

    # ── values (certified) + county taxable ────────────────────────────── #
    taxable = ""
    cty = next((r for r in certtaxes if _clean(r.get("taxType")).upper() == "CTY"),
               None) or next((r for r in certtaxes
                              if "SCH" not in _clean(r.get("taxType")).upper()), None)
    if cty:
        taxable = _money(cty.get("taxValue"))
    values = ValueSummary(
        total_building_value_certified=_money(v.get("buildingValue")),
        total_building_value_progress="",
        extra_feature_value_certified=_money(v.get("featuresValue")),
        extra_feature_value_progress="",
        land_value_market_certified=_money(v.get("landValue")),
        land_value_market_progress="",
        just_value_certified=_money(v.get("marketValue")), just_value_progress="",
        assessed_value_certified=_money(v.get("assessedValue")),
        assessed_value_progress="",
        taxable_value_certified=taxable,
    )

    # ── land ───────────────────────────────────────────────────────────── #
    land: list[LandRecord] = []
    for l in data.get("land") or []:
        if not isinstance(l, dict):
            continue
        lv = l.get("landValue")
        if (not lv or lv == -1) and len(land) == 0:
            lv = v.get("landValue")
        land.append(LandRecord(
            line=str(len(land) + 1), code=_clean(l.get("landDorCode")),
            use_description=_clean(l.get("descShort")),
            zoning=_clean(l.get("zoning")), front="", depth="", category="",
            land_units=_num(l.get("landQty")), land_type=_clean(l.get("landQtyCode")),
            land_value=_money(lv)))

    # ── extra features ─────────────────────────────────────────────────── #
    feats: list[BuildingFeature] = []
    for x in data.get("xfob") or []:
        if not isinstance(x, dict):
            continue
        desc = _clean(x.get("descXfob") or x.get("description") or x.get("descShort"))
        if not desc:
            continue
        feats.append(BuildingFeature(
            line=str(len(feats) + 1),
            feature_code=_clean(x.get("xfobCode") or x.get("code")),
            description=desc, building="", length="", width="",
            total_units=_num(x.get("units") or x.get("qty")),
            value=_money(x.get("xfobValue") or x.get("value"))))

    # ── sales ──────────────────────────────────────────────────────────── #
    sales: list[SaleRecord] = []
    for sh in data.get("sales") or []:
        if not isinstance(sh, dict):
            continue
        book, page = _clean(sh.get("book")), _clean(sh.get("page"))
        bp = f"{book}/{page}" if (book and page) else _clean(sh.get("instrNum"))
        vi = _clean(sh.get("vacImpCode"))
        sales.append(SaleRecord(
            book_page=bp, sale_date=_iso_to_mdy(sh.get("saleDate")),
            sale_price=_money(sh.get("saleAmt")),
            deed_type=_clean(sh.get("deedDesc")), qualified="",
            vacant_improved=("I" if vi.lower().startswith("i")
                             else ("V" if vi else ""))))

    legal = _clean((data.get("legal") or {}).get("propertyDescription"))
    acreage = landarea.get("acreage")
    total_area = (str(round(float(acreage), 3)) if acreage else "")

    return PropertyRecord(
        re_number=re_number,
        owner_name=owner,
        mailing_address=mail_address,
        mailing_city_state_zip=mail_csz,
        site_address=site_address,
        site_city_state_zip=site_csz,
        tax_district="Orange County",
        property_use_code=use_code,
        property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code="",
        subdivision_name="",
        total_area=total_area,
        legal_description=[legal] if legal else [],
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number="",
        values=values,
        sales_history=sales,
        extra_features=feats,
        land_records=land,
        buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )
