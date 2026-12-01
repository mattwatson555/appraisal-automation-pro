"""
Osceola County PAO parser (search.property-appraiser.org OData v4 JSON API)
===========================================================================
Assembles a normalized ``PropertyRecord`` from the OData entity sets keyed by
``strap``. Pure JSON. Verified live June 2026. Rich.

  ParcelMarket : Owners, Situs, MailAddr_1..3/mailCity/mailState/mailZip,
      situsCity/situsZip, dorCode/dorDesc (use), ayb/eyb (year), HeatedArea
      (living), grossBldArea (gross), numofbuildings, currJustValue/
      currassessedvalue/currTaxable, tot_lnd_val/tot_bld_val/tot_xf_val, Legals,
      totalAcres, subName, dsp_strap (dashed display).
  Bld          : Bedrooms, Bathrooms, HalfBathrooms, YearBuilt, BuildingSqFeet,
      HeatedSqFeet, BuildingValue. (RoofCover/ExteriorWall are usually NULL here.)
  struct_el    : rows {tp_dscr (ROOF COVER / ROOF STRUCTURE / EXTERIOR WALL /
      INTERIOR WALL / FLOOR COVERING / HEATING TYPE / FOUNDATION), cd_dscr}.
  sales        : dos (ISO), price, trans_dscr (deed), or_bk/or_pg, qu_flg (Q/U),
      vi (I/V), grantors, grantees.
  xfob         : l_dscr, units, yr_blt, asd_val.
  Lnd_c        : land_type, uts, unit_type, dpth, val.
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


def _iso_mdy(s) -> str:
    s = _clean(s)
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    return f"{int(m.group(2))}/{int(m.group(3))}/{m.group(1)}" if m else s


def _first(lst):
    return lst[0] if isinstance(lst, list) and lst else {}


def parse_osceola_record(data: dict, source_url: str = "") -> PropertyRecord:
    pm = _first(data.get("ParcelMarket"))
    bld = _first(data.get("Bld"))

    re_number = _clean(pm.get("dsp_strap")) or _clean(pm.get("strap"))
    strap = _clean(pm.get("strap"))
    owner = _clean(pm.get("Owners")).replace(";", "; ")

    situs = _clean(pm.get("Situs"))
    scity = _clean(pm.get("situsCity"))
    szip = _clean(pm.get("situsZip"))
    site_address = situs
    if scity and scity in situs:
        site_address = _clean(situs.split(scity)[0])
    site_csz = f"{scity}, FL {szip}".strip().rstrip() if scity else ""

    mail_address = " ".join(_clean(pm.get(f"MailAddr_{i}")) for i in (1, 2, 3)
                            if _clean(pm.get(f"MailAddr_{i}")))
    mcity = _clean(pm.get("mailCity"))
    mstate = _clean(pm.get("mailState")) or "FL"
    mzip = _clean(pm.get("mailZip"))
    mail_csz = f"{mcity}, {mstate} {mzip}".strip().rstrip(",") if mcity else ""

    use_code = _clean(pm.get("dorCode"))
    use_desc = _clean(pm.get("dorDesc"))

    # struct_el: category -> value
    se: dict[str, str] = {}
    for r in data.get("struct_el") or []:
        cat = _clean(r.get("tp_dscr")).upper()
        val = _clean(r.get("cd_dscr"))
        if cat and val and cat not in se:
            se[cat] = val

    def sc(*cats):
        for c in cats:
            if c in se:
                return se[c]
        return ""

    # ── building ──────────────────────────────────────────────────────── #
    buildings: list[BuildingDetail] = []
    if bld or pm.get("ayb"):
        full = bld.get("Bathrooms")
        half = bld.get("HalfBathrooms")
        try:
            baths_v = float(full or 0) + 0.5 * float(half or 0)
        except (TypeError, ValueError):
            baths_v = 0
        baths = (str(int(baths_v)) if baths_v and float(baths_v).is_integer()
                 else (str(baths_v) if baths_v else ""))
        buildings.append(BuildingDetail(
            building_number=1, site_address=site_address,
            building_type=use_desc,
            year_built=_num(bld.get("YearBuilt") or pm.get("ayb")),
            building_value=_money(bld.get("BuildingValue") or pm.get("tot_bld_val")),
            stories="",
            bedrooms=_num(bld.get("Bedrooms")),
            baths=baths,
            gross_area=_num(bld.get("BuildingSqFeet") or pm.get("grossBldArea")),
            heated_area=_num(bld.get("HeatedSqFeet") or pm.get("HeatedArea")),
            effective_area=_num(bld.get("BuildingSqFeet") or pm.get("grossBldArea")),
            exterior_wall=_clean(bld.get("ExteriorWall")) or sc("EXTERIOR WALL"),
            roof_structure=sc("ROOF STRUCTURE"),
            roofing_cover=_clean(bld.get("RoofCover")) or sc("ROOF COVER"),
            interior_wall=sc("INTERIOR WALL (PRIMARY INT WALL)", "INTERIOR WALL"),
            flooring=sc("FLOOR COVERING"),
            heating_fuel="",
            heating_type=sc("HEATING TYPE"),
            air_conditioning=sc("HEATING TYPE"),
        ))

    # ── values ─────────────────────────────────────────────────────────── #
    values = ValueSummary(
        total_building_value_certified=_money(pm.get("tot_bld_val")),
        total_building_value_progress="",
        extra_feature_value_certified=_money(pm.get("tot_xf_val")),
        extra_feature_value_progress="",
        land_value_market_certified=_money(pm.get("tot_lnd_val")),
        land_value_market_progress="",
        just_value_certified=_money(pm.get("currJustValue")), just_value_progress="",
        assessed_value_certified=_money(pm.get("currassessedvalue")),
        assessed_value_progress="",
        taxable_value_certified=_money(pm.get("currTaxable")),
    )

    # ── land ───────────────────────────────────────────────────────────── #
    land: list[LandRecord] = []
    for l in data.get("Lnd_c") or []:
        land.append(LandRecord(
            line=str(l.get("num") or (len(land) + 1)), code="",
            use_description=_clean(l.get("land_type")), zoning="",
            front="", depth=_num(l.get("dpth")), category="",
            land_units=_num(l.get("uts")), land_type=_clean(l.get("unit_type")),
            land_value=_money(l.get("val"))))

    # ── sales ──────────────────────────────────────────────────────────── #
    sales: list[SaleRecord] = []
    for sh in data.get("sales") or []:
        book, page = _clean(sh.get("or_bk")), _clean(sh.get("or_pg"))
        q = _clean(sh.get("qu_flg")).upper()
        vi = _clean(sh.get("vi")).upper()
        sales.append(SaleRecord(
            book_page=f"{book}/{page}" if (book and page) else "",
            sale_date=_iso_mdy(sh.get("dos")), sale_price=_money(sh.get("price")),
            deed_type=_clean(sh.get("trans_dscr")),
            qualified=("Q" if q.startswith("Q") else ("U" if q else "")),
            vacant_improved=("I" if vi.startswith("I") else ("V" if vi else ""))))

    # ── extra features ─────────────────────────────────────────────────── #
    feats: list[BuildingFeature] = []
    for x in data.get("xfob") or []:
        desc = _clean(x.get("l_dscr"))
        if not desc:
            continue
        feats.append(BuildingFeature(
            line=str(len(feats) + 1), feature_code="", description=desc,
            building="", length="", width="",
            total_units=_num(x.get("units")), value=_money(x.get("asd_val"))))

    legal = _clean(pm.get("Legals"))

    return PropertyRecord(
        re_number=re_number, owner_name=owner,
        mailing_address=mail_address, mailing_city_state_zip=mail_csz,
        site_address=site_address, site_city_state_zip=site_csz,
        tax_district=_clean(pm.get("jurisdesc")),
        property_use_code=use_code, property_use_desc=use_desc,
        num_buildings=_num(pm.get("numofbuildings")) or str(len(buildings)),
        subdivision_code="", subdivision_name=_clean(pm.get("subName")),
        total_area=_num(pm.get("totalAcres")),
        legal_description=[legal] if legal else [],
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number=strap,
        values=values, sales_history=sales, extra_features=feats,
        land_records=land, buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )
