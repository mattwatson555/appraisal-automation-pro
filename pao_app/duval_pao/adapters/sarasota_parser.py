"""
Sarasota County PAO parser (ags3.scgov.net ArcGIS CAMA layers)
==============================================================
Builds a normalized ``PropertyRecord`` from two public ArcGIS FeatureServer
layers. Pure JSON — no HTML. Verified live June 2026.

  ParcelAppraisal2 (primary, self-consistent roll): account/strap, name1 (owner),
      locn+locd+locs (situs street), stcd (use code), subname (subdivision),
      yrbl/effyearblt, living, grossarea, bath, halfbath, storyhgt,
      roofcover_desc, roofstruct_desc, primewall_desc, pool, lsqft (lot SF),
      legal1, land_val/improvemt(building)/just/assessed/taxable (land+building=just),
      xfob_val (extra-features value), sale_amt/sale_date(epoch ms)/qual_code,
      prv_sal_am/prv_sal_dt (prior sale).  No bedroom count.
  ParcelProperty (supplement): bedr (bedrooms), name_add2..5/city/state/zip
      (mailing), fulladdress (situs incl CITY ST ZIP), zoning, municipality.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from ..models.property import (
    BuildingDetail,
    LandRecord,
    PropertyRecord,
    SaleRecord,
    ValueSummary,
)

_STCD_DESC = {
    "0100": "Single Family", "0400": "Condominium", "0800": "Multi-Family",
    "0000": "Vacant Residential", "0200": "Mobile Home",
}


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


def _epoch_to_mdy(ms) -> str:
    try:
        ms = float(ms)
    except (TypeError, ValueError):
        return ""
    # guard against 0 / negative / out-of-range epochs (Windows fromtimestamp
    # raises OSError on those); accept only ~1900-2100.
    if ms <= 0 or not (-2.2e12 < ms < 4.2e12):
        return ""
    try:
        d = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    except (OSError, ValueError, OverflowError):
        return ""
    return f"{d.month}/{d.day}/{d.year}"


def _date_any(v) -> str:
    """Accept epoch-ms (ParcelAppraisal2) or 'mm/dd/yyyy' (ParcelProperty)."""
    if v in (None, ""):
        return ""
    if isinstance(v, (int, float)):
        return _epoch_to_mdy(v)
    s = _clean(v)
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    return f"{int(m.group(1))}/{int(m.group(2))}/{m.group(3)}" if m else s


def _baths(bath, halfbath) -> str:
    try:
        total = float(bath or 0) + 0.5 * float(halfbath or 0)
    except (TypeError, ValueError):
        return ""
    if not total:
        return ""
    return str(int(total)) if float(total).is_integer() else str(total)


def _site_csz(fulladdress: str, street: str = "") -> str:
    """'2201 WEBBER ST SARASOTA FL, 34239' (street '2201 WEBBER ST')
    -> 'SARASOTA, FL 34239'. Strips the situs street prefix so a multi-word
    city is not mistaken for part of the street."""
    fa = _clean(fulladdress)
    street = _clean(street)
    if street and fa.upper().startswith(street.upper()):
        fa = fa[len(street):].strip()
    m = re.search(r"^(.+?)\s+([A-Z]{2}),?\s*(\d{5}(?:-\d{4})?)\s*$", fa)
    if m:
        return f"{m.group(1).strip().rstrip(',')}, {m.group(2)} {m.group(3)}"
    return ""


def parse_sarasota_record(appr: dict, prop: dict | None = None,
                          source_url: str = "") -> PropertyRecord:
    appr = appr or {}
    prop = prop or {}

    account = _clean(appr.get("account") or appr.get("strap")
                     or prop.get("account"))
    owner = _clean(appr.get("name1") or prop.get("name1"))

    site_address = " ".join(x for x in (_clean(appr.get("locn")),
                                        _clean(appr.get("locd")),
                                        _clean(appr.get("locs"))) if x)
    site_csz = _site_csz(prop.get("fulladdress"), site_address)

    mail_addr = " ".join(_clean(prop.get(f"name_add{i}")) for i in (2, 3, 4, 5)
                         if _clean(prop.get(f"name_add{i}")))
    mcity = _clean(prop.get("city"))
    mstate = _clean(prop.get("state")) or "FL"
    mzip = _clean(prop.get("zip"))
    mail_csz = f"{mcity}, {mstate} {mzip}".strip().rstrip(",") if mcity else ""

    stcd = _clean(appr.get("stcd"))
    use_desc = _STCD_DESC.get(stcd, "")

    # ── building ──────────────────────────────────────────────────────── #
    buildings: list[BuildingDetail] = []
    if appr.get("yrbl") or appr.get("living") or appr.get("grossarea"):
        buildings.append(BuildingDetail(
            building_number=1,
            site_address=site_address,
            building_type=use_desc,
            year_built=_num(appr.get("yrbl")),
            building_value=_money(appr.get("improvemt")),
            stories=_num(appr.get("storyhgt")),
            bedrooms=_num(prop.get("bedr")),
            baths=_baths(appr.get("bath"), appr.get("halfbath")),
            gross_area=_num(appr.get("grossarea")),
            heated_area=_num(appr.get("living")),
            effective_area=_num(appr.get("grossarea")),
            exterior_wall=_clean(appr.get("primewall_desc")),
            roof_structure=_clean(appr.get("roofstruct_desc")),
            roofing_cover=_clean(appr.get("roofcover_desc")),
            interior_wall="",
            flooring="",
            heating_fuel="",
            heating_type="",
            air_conditioning="",
        ))

    # ── values (ParcelAppraisal2 — land + building = just) ─────────────── #
    values = ValueSummary(
        total_building_value_certified=_money(appr.get("improvemt")),
        total_building_value_progress="",
        extra_feature_value_certified=_money(appr.get("xfob_val")),
        extra_feature_value_progress="",
        land_value_market_certified=_money(appr.get("land_val")),
        land_value_market_progress="",
        just_value_certified=_money(appr.get("just")), just_value_progress="",
        assessed_value_certified=_money(appr.get("assessed")),
        assessed_value_progress="",
        taxable_value_certified=_money(appr.get("taxable")),
    )

    # ── land line (lot) ────────────────────────────────────────────────── #
    land: list[LandRecord] = []
    if appr.get("lsqft") or appr.get("land_val"):
        land.append(LandRecord(
            line="1", code=stcd, use_description=use_desc,
            zoning=_clean(prop.get("zoning")), front="", depth="",
            category="", land_units=_num(appr.get("lsqft")), land_type="SF",
            land_value=_money(appr.get("land_val"))))

    # ── sales (current + prior from the appraisal layer) ───────────────── #
    sales: list[SaleRecord] = []
    cur_date = _date_any(appr.get("sale_date") or prop.get("sale_date"))
    cur_amt = appr.get("sale_amt") if appr.get("sale_amt") else prop.get("sale_amt")
    if cur_date or cur_amt:
        sales.append(SaleRecord(
            book_page="", sale_date=cur_date, sale_price=_money(cur_amt),
            deed_type="", qualified=_clean(appr.get("qual_code")),
            vacant_improved=""))
    prv_date = _date_any(appr.get("prv_sal_dt"))
    if prv_date or appr.get("prv_sal_am"):
        sales.append(SaleRecord(
            book_page="", sale_date=prv_date,
            sale_price=_money(appr.get("prv_sal_am")),
            deed_type="", qualified="", vacant_improved=""))

    legal = _clean(appr.get("legal1"))
    try:
        acres = round(float(appr.get("lsqft") or 0) / 43560.0, 3)
    except (TypeError, ValueError):
        acres = 0
    total_area = str(acres) if acres else ""

    return PropertyRecord(
        re_number=account,
        owner_name=owner,
        mailing_address=mail_addr,
        mailing_city_state_zip=mail_csz,
        site_address=site_address,
        site_city_state_zip=site_csz,
        tax_district=_clean(prop.get("municipality")),
        property_use_code=stcd,
        property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code="",
        subdivision_name=_clean(appr.get("subname")),
        total_area=total_area,
        legal_description=[legal] if legal else [],
        official_record_book_page="",
        tile_number=_clean(appr.get("strap")),
        values=values,
        sales_history=sales,
        extra_features=[],
        land_records=land,
        buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )
