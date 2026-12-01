"""
Hernando County PAO parser (services2.arcgis.com / AGOL org x5zvhhxfUuRDntRe)
============================================================================
Builds a normalized ``PropertyRecord`` from the county's public ArcGIS
FeatureServer layers. Pure JSON — no token, no HTML. Verified live June 2026.

Layers (https://services2.arcgis.com/x5zvhhxfUuRDntRe/arcgis/rest/services):
  ESRI_PropSearch/FeatureServer/6   Parcels — owner/situs/mailing, STRUCT1_*
      (year/living), CER_STRU_SQFT (gross), and the value fields:
      CER_JUST_VALUE, CER_LAND_VALUE, CER_BLDG_VALUE, CER_FEAT_VALUE
      (extra features), CER_ASSESSED_CNTY, CER_TAXABLE_CNTY.
      Reconciles: LAND + BLDG + FEAT = JUST.
  ESRI_PropSearch/FeatureServer/31  BLDG_CHARACTERISTICS where ALT_KEY=<key>
      -> BED_ROOMS, BTH_ROOMS, STORIES, BASE_AREA, AUX_AREA, ACT_YEAR.
      ELEMENT01..12 are internal CAMA codes with no published lookup, so the
      exterior-wall/roof fields are left "".
  ESRI_PropSearch/FeatureServer/11  SALES_POST_2002  } union by PARCEL_KEY
  ESRI_PropSearch/FeatureServer/10  SALES_1965_2002  } SALE_PRICE, EFF_DAY
      (yyyy-mm-dd), OR_BOOK/OR_PAGE, QUAL_CODE, VORI, INST_CODE (deed type).
  ESRI_PropSearch/FeatureServer/32  FEATURE_POST_1997 where ALT_KEY=<key>
      -> extra features TYPE/UNITS/ACT_YEAR.

JOIN KEY: the deep tables key on ALT_KEY == PARCEL_KEY (plain int, verified).

NOTE: the NewPropSearch/FeatureServer/6 "Parcels" layer carries the same core
fields but NOT the value fields; the ESRI_PropSearch/6 layer carries both, so
the adapter uses ESRI_PropSearch/6 for everything.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from ..models.property import (
    BuildingDetail,
    BuildingFeature,
    LandRecord,
    PropertyRecord,
    SaleRecord,
    ValueSummary,
)

# Florida DOR use codes (single-digit / leading-significant form as published
# by Hernando's CER_DOR_CODE). Only the common residential + a few others are
# mapped; unknown codes fall through to "".
_DOR_DESC = {
    0: "Vacant Residential",
    1: "Single Family",
    2: "Mobile Home",
    3: "Multi-Family 10+ Units",
    4: "Condominium",
    5: "Cooperative",
    6: "Retirement Home",
    7: "Miscellaneous Residential",
    8: "Multi-Family less than 10 Units",
    9: "Residential Common Element",
    10: "Vacant Commercial",
    11: "Stores, One Story",
}

# Sale qualification (Florida DOR sales-qualification convention).
_QUAL_DESC = {"Q": "Qualified", "U": "Unqualified"}
# Vacant / Improved flag.
_VORI_DESC = {"V": "Vacant", "I": "Improved"}
# Common deed / instrument codes.
_INST_DESC = {
    "WD": "Warranty Deed",
    "QC": "Quit Claim Deed",
    "SW": "Special Warranty Deed",
    "CT": "Certificate of Title",
    "TX": "Tax Deed",
    "PR": "Personal Representative Deed",
    "TR": "Trustee Deed",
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


def _date_any(v) -> str:
    """Accept 'yyyy-mm-dd' (sales tables) or epoch-ms -> 'm/d/yyyy'."""
    if v in (None, ""):
        return ""
    if isinstance(v, (int, float)):
        return _epoch_to_mdy(v)
    s = _clean(v)
    m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        return f"{int(m.group(2))}/{int(m.group(3))}/{m.group(1)}"
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    return f"{int(m.group(1))}/{int(m.group(2))}/{m.group(3)}" if m else s


def _epoch_to_mdy(ms) -> str:
    try:
        ms = float(ms)
    except (TypeError, ValueError):
        return ""
    if ms <= 0 or not (-2.2e12 < ms < 4.2e12):
        return ""
    try:
        d = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    except (OSError, ValueError, OverflowError):
        return ""
    return f"{d.month}/{d.day}/{d.year}"


def _dor_desc(code) -> str:
    try:
        return _DOR_DESC.get(int(code), "")
    except (TypeError, ValueError):
        return ""


def _baths(bth) -> str:
    """BTH_ROOMS is a whole-bath count on Hernando's CAMA extract."""
    n = _num(bth)
    return n if n not in ("", "0") else ""


def _mail_csz(addr2: str, addr3: str, city: str, state: str, zipc: str) -> str:
    """Mailing CSZ. MAIL_ADDR2 already holds 'CITY ST ZIP' on most rows; fall
    back to assembling from MAIL_CITY / MAIL_STATE / MAIL_POSTALCODE."""
    city = _clean(city)
    state = _clean(state) or "FL"
    zipc = _clean(zipc)
    if city:
        return f"{city}, {state} {zipc}".strip().rstrip(",")
    # MAIL_ADDR2 like 'SPRING HILL FL 34609-2776'
    line = _clean(addr3) or _clean(addr2)
    m = re.match(r"^(.+?)\s+([A-Z]{2})\s+(\d{5}(?:-\d{4})?)\s*$", line)
    if m:
        return f"{m.group(1).strip()}, {m.group(2)} {m.group(3)}"
    return ""


def parse_hernando_record(
    parcel: dict,
    bldg: dict | None = None,
    sales: list[dict] | None = None,
    features: list[dict] | None = None,
    source_url: str = "",
) -> PropertyRecord:
    parcel = parcel or {}
    bldg = bldg or {}
    sales = sales or []
    features = features or []

    parcel_key = _clean(parcel.get("PARCEL_KEY"))
    parcel_number = _clean(parcel.get("PARCEL_NUMBER"))

    owner = _clean(parcel.get("OWNER_NAME"))
    owner2 = _clean(parcel.get("OWNER_NAME2"))
    if owner2:
        owner = f"{owner}, {owner2}" if owner else owner2

    # ── mailing ───────────────────────────────────────────────────────── #
    mail_addr = _clean(parcel.get("MAIL_ADDR1"))
    mail_csz = _mail_csz(
        parcel.get("MAIL_ADDR2"), parcel.get("MAIL_ADDR3"),
        parcel.get("MAIL_CITY"), parcel.get("MAIL_STATE"),
        parcel.get("MAIL_POSTALCODE"),
    )

    # ── situs ─────────────────────────────────────────────────────────── #
    site_address = _clean(parcel.get("SITUS_ADDRESS"))
    scity = _clean(parcel.get("SITUS_CITY"))
    szip = _clean(parcel.get("SITUS_ZIP5"))
    site_csz = f"{scity}, FL {szip}".strip().rstrip(",") if scity else ""

    dor = parcel.get("CER_DOR_CODE")
    use_code = _clean(dor)
    use_desc = _dor_desc(dor)

    # ── values (LAND + BLDG + FEAT = JUST) ────────────────────────────── #
    values = ValueSummary(
        total_building_value_certified=_money(parcel.get("CER_BLDG_VALUE")),
        total_building_value_progress="",
        extra_feature_value_certified=_money(parcel.get("CER_FEAT_VALUE")),
        extra_feature_value_progress="",
        land_value_market_certified=_money(parcel.get("CER_LAND_VALUE")),
        land_value_market_progress="",
        just_value_certified=_money(parcel.get("CER_JUST_VALUE")),
        just_value_progress="",
        assessed_value_certified=_money(parcel.get("CER_ASSESSED_CNTY")),
        assessed_value_progress="",
        taxable_value_certified=_money(parcel.get("CER_TAXABLE_CNTY")),
    )

    # ── building ──────────────────────────────────────────────────────── #
    year_built = _num(bldg.get("ACT_YEAR")) or _num(parcel.get("STRUCT1_ACT_YEAR"))
    living = _num(bldg.get("BASE_AREA")) or _num(parcel.get("STRUCT1_BASE_SQFT"))
    gross = _num(parcel.get("CER_STRU_SQFT"))
    buildings: list[BuildingDetail] = []
    if year_built or living or gross:
        buildings.append(BuildingDetail(
            building_number=1,
            site_address=site_address,
            building_type=use_desc,
            year_built=year_built,
            building_value=_money(parcel.get("CER_BLDG_VALUE")),
            stories=_num(bldg.get("STORIES")),
            bedrooms=_num(bldg.get("BED_ROOMS")),
            baths=_baths(bldg.get("BTH_ROOMS")),
            gross_area=gross,
            heated_area=living,
            effective_area=gross,
            exterior_wall="",   # ELEMENT codes: no published lookup
            roof_structure="",
            roofing_cover="",
            interior_wall="",
            flooring="",
            heating_fuel="",
            heating_type="",
            air_conditioning="",
        ))

    # ── land line ─────────────────────────────────────────────────────── #
    land: list[LandRecord] = []
    if parcel.get("LAND_SQFT") or parcel.get("CER_LAND_VALUE"):
        land.append(LandRecord(
            line="1",
            code=_clean(parcel.get("LAND_CODES")),
            use_description=use_desc,
            zoning="",
            front=_num(parcel.get("LAND_FRONT_FEET")),
            depth="",
            category="",
            land_units=_num(parcel.get("LAND_SQFT")),
            land_type="SF",
            land_value=_money(parcel.get("CER_LAND_VALUE")),
        ))

    # ── sales (union of post-2002 + 1965-2002, newest first) ──────────── #
    sale_recs: list[SaleRecord] = []
    for s in sales:
        book = _clean(s.get("OR_BOOK"))
        page = _clean(s.get("OR_PAGE"))
        bp = f"{book}/{page}" if (book or page) else ""
        inst = _clean(s.get("INST_CODE"))
        sale_recs.append(SaleRecord(
            book_page=bp,
            sale_date=_date_any(s.get("EFF_DAY")),
            sale_price=_money(s.get("SALE_PRICE")),
            deed_type=_INST_DESC.get(inst, inst),
            qualified=_QUAL_DESC.get(_clean(s.get("QUAL_CODE")), _clean(s.get("QUAL_CODE"))),
            vacant_improved=_VORI_DESC.get(_clean(s.get("VORI")), _clean(s.get("VORI"))),
        ))

    def _sale_key(r: SaleRecord):
        m = re.match(r"(\d+)/(\d+)/(\d+)", r.sale_date)
        return (int(m.group(3)), int(m.group(1)), int(m.group(2))) if m else (0, 0, 0)

    sale_recs.sort(key=_sale_key, reverse=True)

    # ── extra features ────────────────────────────────────────────────── #
    extra: list[BuildingFeature] = []
    for i, f in enumerate(features, start=1):
        ftype = _clean(f.get("TYPE"))
        units = _num(f.get("UNITS"))
        if not (ftype or units):
            continue
        extra.append(BuildingFeature(
            line=str(i),
            feature_code=ftype,
            description=ftype,
            building="1",
            length=_num(f.get("DIM_1")),
            width=_num(f.get("DIM_2")),
            total_units=units,
            value="",
        ))

    # ── legal ─────────────────────────────────────────────────────────── #
    legal = [_clean(parcel.get(f"LEGAL{i}"))
             for i in (1, 2, 3, 4) if _clean(parcel.get(f"LEGAL{i}"))]

    # official record book/page from latest legal/sale
    orbp = ""
    book = _clean(parcel.get("LSALE_ORBOOK"))
    page = _clean(parcel.get("LSALE_ORPAGE"))
    if book or page:
        orbp = f"{book}/{page}".strip("/")

    try:
        acres = float(parcel.get("ACRES") or parcel.get("LAND_ACRES") or 0)
    except (TypeError, ValueError):
        acres = 0
    total_area = _num(acres) if acres else ""

    return PropertyRecord(
        re_number=parcel_number or parcel_key,
        owner_name=owner,
        mailing_address=mail_addr,
        mailing_city_state_zip=mail_csz,
        site_address=site_address,
        site_city_state_zip=site_csz,
        tax_district=_clean(parcel.get("CER_LEVY_CODE")),
        property_use_code=use_code,
        property_use_desc=use_desc,
        num_buildings=_num(parcel.get("STRUCTURE_COUNT")) or str(len(buildings)),
        subdivision_code=_clean(parcel.get("CER_SUBDIVISION")),
        subdivision_name=_clean(parcel.get("CER_NEIGHBORHOOD")),
        total_area=total_area,
        legal_description=legal,
        official_record_book_page=orbp,
        tile_number=parcel_key,
        values=values,
        sales_history=sale_recs,
        extra_features=extra,
        land_records=land,
        buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )
