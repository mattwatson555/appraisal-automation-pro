"""
Broward County PAO parser (web.bcpa.net page-method JSON)
=========================================================
Maps the ``parcelInfo`` object (from getParcelInformation) to a normalized
``PropertyRecord``. Pure JSON. Verified live June 2026.

Broward exposes owner/situs/mailing, useCode, actualAge (year built), beds,
baths, bldgUnderAirFootage (living), bldgTotSqFootage (gross), bldgValue/
landValue/justValue, sohValue (assessed/SOH), taxableAmountCounty, and a full
sales history in PARALLEL arrays saleDate1..5 / stampAmount1..5 (= price) /
deedType1..5 / bookAndPageOrCin1..5 / saleVerification1..5. It does NOT expose
exterior wall, roof, stories, or extra features.
"""
from __future__ import annotations

import re
from datetime import datetime

from ..models.property import (
    BuildingDetail,
    PropertyRecord,
    SaleRecord,
    ValueSummary,
)


def _clean(s) -> str:
    return re.sub(r"\s+", " ", str(s if s is not None else "")).strip().strip(",").strip()


def _money(s) -> str:
    n = re.sub(r"[^\d]", "", (str(s) or "").split(".")[0])
    try:
        n = int(n or 0)
    except ValueError:
        return ""
    return f"${n:,}" if n else ""


def _digits(s) -> str:
    return re.sub(r"\D", "", str(s or ""))


def parse_broward_record(pi: dict, source_url: str = "") -> PropertyRecord:
    re_number = _clean(pi.get("folioNumber"))

    owner = "; ".join(_clean(pi.get(k)) for k in ("ownerName1", "ownerName2")
                      if _clean(pi.get(k)))

    site_address = _clean(pi.get("situsAddress1") or pi.get("situsNoUnit"))
    scity = _clean(pi.get("situsCity"))
    szip = _clean(pi.get("situsZipCode"))
    site_csz = f"{scity}, FL {szip}".strip().rstrip() if scity else ""

    mail_address = _clean(pi.get("mailingAddress1"))
    mail_csz = _clean(pi.get("mailingAddress2"))

    use_raw = _clean(pi.get("useCode"))
    um = re.match(r"^([\w-]+)\s+(.+)$", use_raw)
    use_code, use_desc = (um.group(1), _clean(um.group(2))) if um else (use_raw, "")

    # ── building ──────────────────────────────────────────────────────── #
    buildings: list[BuildingDetail] = []
    if pi.get("actualAge") or pi.get("bldgUnderAirFootage"):
        buildings.append(BuildingDetail(
            building_number=1, site_address=site_address,
            building_type=use_desc,
            year_built=_digits(pi.get("actualAge")),
            building_value=_money(pi.get("bldgValue")),
            stories="",
            bedrooms=_digits(pi.get("beds")),
            baths=_clean(pi.get("baths")),
            gross_area=_digits(pi.get("bldgTotSqFootage")),
            heated_area=_digits(pi.get("bldgUnderAirFootage")),
            effective_area=_digits(pi.get("bldgTotSqFootage")),
            exterior_wall="", roof_structure="", roofing_cover="",
            interior_wall="", flooring="", heating_fuel="", heating_type="",
            air_conditioning=""))

    # ── values ─────────────────────────────────────────────────────────── #
    values = ValueSummary(
        total_building_value_certified=_money(pi.get("bldgValue")),
        total_building_value_progress="",
        extra_feature_value_certified="", extra_feature_value_progress="",
        land_value_market_certified=_money(pi.get("landValue")),
        land_value_market_progress="",
        just_value_certified=_money(pi.get("justValue")), just_value_progress="",
        assessed_value_certified=_money(pi.get("sohValue")), assessed_value_progress="",
        taxable_value_certified=_money(pi.get("taxableAmountCounty")),
    )

    # ── sales (parallel arrays 1..5) ───────────────────────────────────── #
    sales: list[SaleRecord] = []
    for i in range(1, 6):
        date = _clean(pi.get(f"saleDate{i}"))
        price = pi.get(f"stampAmount{i}")
        if not (date or price):
            continue
        q = _clean(pi.get(f"saleVerification{i}"))
        sales.append(SaleRecord(
            book_page=_clean(pi.get(f"bookAndPageOrCin{i}")),
            sale_date=date, sale_price=_money(price),
            deed_type=_clean(pi.get(f"deedType{i}")),
            qualified=("Q" if "qualif" in q.lower() and "non" not in q.lower() else ""),
            vacant_improved=""))

    legal = _clean(pi.get("legal"))

    return PropertyRecord(
        re_number=re_number, owner_name=owner,
        mailing_address=mail_address, mailing_city_state_zip=mail_csz,
        site_address=site_address, site_city_state_zip=site_csz,
        tax_district=_clean(pi.get("millageCode")),
        property_use_code=use_code, property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code="", subdivision_name=_clean(pi.get("neighborhood")),
        total_area="",
        legal_description=[legal] if legal else [],
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number=re_number,
        values=values, sales_history=sales, extra_features=[],
        land_records=[], buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )
