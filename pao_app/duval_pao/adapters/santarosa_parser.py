"""
Santa Rosa County PAO parser (parcelview.srcpa.gov Remix __remixContext)
========================================================================
Maps the Remix loader JSON (``loaderData['routes/_index']``) to a normalized
``PropertyRecord``. Pure JSON. Verified live June 2026. Very rich.

  parcelInformation : number, situs "STREET, CITY, ZIP", propertyUsage
      "SINGLE FAMILY (000100)", acreage, legalDescription, sectionTownshipRange.
  ownerInformation  : name, additionalName, address1/2, city, state, zip5, zip4.
  valuation.values[]: {taxYear, amount, valueType.description} — pick latest year;
      descriptions: Just (Market) Value, Co. Assessed Value, Co. Taxable Value,
      Land Value, Building Value, Extra Feature Value, Exempt Value, ...
  buildings.units[] : {stories, yearBuilt.actual, squareFeet.actual(gross)/
      heated(living), bedrooms, bathrooms, value, model.description}.
  buildings.components[]: {category.description (EXTERIOR WALL / ROOF COVER /
      ROOF STRUCTURE / INTERIOR WALL / FLOOR / FRAME / HEATING / AIR CONDITIONING
      / FOUNDATION), percentage, description}.
  land.segments[]   : {value, zoning, unit.{count,type,price}, useCode.label}.
  sales[]           : record.{date ISO, price, instrument, book, page,
      qualification U/Q, improved bool, grantor, grantee}.
  extraFeatures[]   : {code, label, quantity, yearBuilt, value, length, width}.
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
    if s in (None, "None"):
        return ""
    return re.sub(r"\s+", " ", str(s)).strip()


def _money(n) -> str:
    try:
        n = int(round(float(n)))
    except (TypeError, ValueError):
        return ""
    return f"${n:,}" if n else ""


def _num(n) -> str:
    if n in (None, "", 0, "0"):
        return "" if n in (None, "") else "0"
    try:
        f = float(n)
    except (TypeError, ValueError):
        return _clean(n)
    return str(int(f)) if f.is_integer() else str(f)


def _iso_mdy(s) -> str:
    s = _clean(s)
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    return f"{int(m.group(2))}/{int(m.group(3))}/{m.group(1)}" if m else s


def parse_santarosa_record(idx: dict, source_url: str = "") -> PropertyRecord:
    pi = idx.get("parcelInformation") or {}
    oi = idx.get("ownerInformation") or {}

    re_number = _clean(pi.get("number"))
    owner = _clean(oi.get("name"))
    add_owner = _clean(oi.get("additionalName"))
    if add_owner:
        owner = f"{owner}; {add_owner}" if owner else add_owner

    mail_address = " ".join(x for x in (_clean(oi.get("address1")),
                                        _clean(oi.get("address2"))) if x)
    mz = _clean(oi.get("zip5"))
    if _clean(oi.get("zip4")):
        mz = f"{mz}-{_clean(oi.get('zip4'))}"
    mcity = _clean(oi.get("city"))
    mstate = _clean(oi.get("state")) or "FL"
    mail_csz = f"{mcity}, {mstate} {mz}".strip().rstrip(",") if mcity else ""

    # situs "5169 OLD BERRYHILL RD, MILTON, 32570"
    situs = _clean(pi.get("situs"))
    site_address = site_csz = ""
    parts = [p.strip() for p in situs.split(",") if p.strip()]
    if parts:
        site_address = parts[0]
        if len(parts) >= 3:
            site_csz = f"{parts[1]}, FL {parts[2]}"
        elif len(parts) == 2:
            site_csz = f"{parts[1]}, FL"

    usage = _clean(pi.get("propertyUsage"))
    use_desc = use_code = ""
    um = re.match(r"^(.*?)\s*\((\d+)\)\s*$", usage)
    if um:
        use_desc = _clean(um.group(1))
        d = um.group(2)
        use_code = d[-4:] if len(d) >= 4 else d

    # ── values (latest taxYear) ────────────────────────────────────────── #
    vals = (idx.get("valuation") or {}).get("values") or []
    by_desc: dict[str, int] = {}
    if vals:
        ly = max(v.get("taxYear", 0) for v in vals)
        for v in vals:
            if v.get("taxYear") == ly:
                by_desc[_clean((v.get("valueType") or {}).get("description"))] = v.get("amount")
    values = ValueSummary(
        total_building_value_certified=_money(by_desc.get("Building Value")),
        total_building_value_progress="",
        extra_feature_value_certified=_money(by_desc.get("Extra Feature Value")),
        extra_feature_value_progress="",
        land_value_market_certified=_money(by_desc.get("Land Value")),
        land_value_market_progress="",
        just_value_certified=_money(by_desc.get("Just (Market) Value")),
        just_value_progress="",
        assessed_value_certified=_money(by_desc.get("Co. Assessed Value")),
        assessed_value_progress="",
        taxable_value_certified=_money(by_desc.get("Co. Taxable Value")),
    )

    # ── buildings + components ─────────────────────────────────────────── #
    bobj = idx.get("buildings") or {}
    # component category -> description (highest percentage wins)
    comp: dict[str, tuple[float, str]] = {}
    for c in bobj.get("components") or []:
        cat = _clean((c.get("category") or {}).get("description")).upper()
        pct = float(c.get("percentage") or 0)
        desc = _clean(c.get("description"))
        if cat and (cat not in comp or pct > comp[cat][0]):
            comp[cat] = (pct, desc)

    def cd(cat):
        return comp.get(cat, (0, ""))[1]

    buildings: list[BuildingDetail] = []
    for u in bobj.get("units") or []:
        sf = u.get("squareFeet") or {}
        yb = u.get("yearBuilt") or {}
        buildings.append(BuildingDetail(
            building_number=len(buildings) + 1, site_address=site_address,
            building_type=_clean((u.get("model") or {}).get("description"))
                          or _clean((u.get("useCode") or {}).get("label")),
            year_built=_num(yb.get("actual")),
            building_value=_money(u.get("value")),
            stories=_num(u.get("stories")),
            bedrooms=_num(u.get("bedrooms")),
            baths=_num(u.get("bathrooms")),
            gross_area=_num(sf.get("actual")),
            heated_area=_num(sf.get("heated")),
            effective_area=_num(sf.get("actual")),
            exterior_wall=cd("EXTERIOR WALL"),
            roof_structure=cd("ROOF STRUCTURE"),
            roofing_cover=cd("ROOF COVER"),
            interior_wall=cd("INTERIOR WALL"),
            flooring=cd("FLOOR"),
            heating_fuel="",
            heating_type=cd("HEATING"),
            air_conditioning=cd("AIR CONDITIONING"),
        ))

    # ── land ───────────────────────────────────────────────────────────── #
    land: list[LandRecord] = []
    for sg in (idx.get("land") or {}).get("segments") or []:
        unit = sg.get("unit") or {}
        land.append(LandRecord(
            line=str(len(land) + 1), code="",
            use_description=_clean((sg.get("useCode") or {}).get("label")),
            zoning=_clean((sg.get("zoning") or {}).get("description")
                          or (sg.get("zoning") or {}).get("code")),
            front=_num(sg.get("frontage")), depth=_num(sg.get("depthAmount")),
            category="", land_units=_num(unit.get("count")),
            land_type=_clean(unit.get("type")),
            land_value=_money(sg.get("value"))))

    # ── sales ──────────────────────────────────────────────────────────── #
    sales: list[SaleRecord] = []
    for s in idx.get("sales") or []:
        r = s.get("record") or {}
        book, page = _clean(r.get("book")), _clean(r.get("page"))
        sales.append(SaleRecord(
            book_page=f"{book}/{page}" if (book and page) else "",
            sale_date=_iso_mdy(r.get("date")),
            sale_price=_money(r.get("price")),
            deed_type=_clean(r.get("instrument")),
            qualified=_clean(r.get("qualification")),
            vacant_improved=("I" if r.get("improved") else "V")))

    # ── extra features ─────────────────────────────────────────────────── #
    feats: list[BuildingFeature] = []
    for x in idx.get("extraFeatures") or []:
        desc = _clean(x.get("label"))
        if not desc:
            continue
        feats.append(BuildingFeature(
            line=str(len(feats) + 1), feature_code=_clean(x.get("code")),
            description=desc, building="",
            length=_num(x.get("length")), width=_num(x.get("width")),
            total_units=_num(x.get("quantity")), value=_money(x.get("value"))))

    legal = _clean(pi.get("legalDescription"))

    return PropertyRecord(
        re_number=re_number, owner_name=owner,
        mailing_address=mail_address, mailing_city_state_zip=mail_csz,
        site_address=site_address, site_city_state_zip=site_csz,
        tax_district="",
        property_use_code=use_code, property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code="", subdivision_name="",
        total_area=_clean(pi.get("acreage")),
        legal_description=[legal] if legal else [],
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number=_clean(pi.get("sectionTownshipRange")),
        values=values, sales_history=sales, extra_features=feats,
        land_records=land, buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )


def extract_search_rows(payload) -> list[dict]:
    if isinstance(payload, dict):
        return payload.get("results") or payload.get("data") or []
    return payload if isinstance(payload, list) else []
