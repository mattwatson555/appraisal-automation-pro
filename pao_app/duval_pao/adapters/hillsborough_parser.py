"""
Hillsborough County PAO parser (gis.hcpafl.org CommonServices JSON API)
=======================================================================
Maps the ``ParcelData`` JSON object to a normalized ``PropertyRecord``.
Pure JSON — no HTML. Verified live June 2026.

ParcelData shape (the fields we use):
  owner            "LAST FIRST; LAST FIRST; "  (semicolon-separated)
  siteAddress      "7006 JONES RD, ODESSA"     (street, CITY — no state/zip)
  mailingAddress   {addr1, addr2, city, state, zip}
  landUse          {code "0100", description "SINGLE FAMILY R"}
  acreage          1.03 ; subdivision {code,description} ; taxDist {code,description}
  shortLegal / fullLegal
  buildings[]      first entry may be a {noData:true} placeholder — skip it.
                   real card: yearBuilt, bedrooms, bathrooms, heatedArea,
                   grossArea, stories, units, value, type{code,description},
                   constructionInfo[] {element{code,description},
                   constructionDetail{code,description}}  (EW/RS/RC/IW/IF/AC…),
                   subAreaInfo[] {areaType, grossArea, heatedArea}.
  valueSummary[]   per district {taxDist, marketVal, assessedVal, exemptions,
                   taxableVal} — marketVal/assessedVal uniform; taxableVal
                   varies (schools vs county).
  landLines[]      {value, acres, frontage, depth, units, landType{}, landUse{}, zone}
  salesHistory[]   {saleDate YYYY-MM-DD, salePrice, deedType, book, page, docnum,
                   qualified "Qualified|Unqualified", vacOrImp "Improved|Vacant"}
  extraFeatures[]  {code, description, units, length, width, year, featureValue}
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
    """Float -> trimmed string: 4.0 -> '4', 2.5 -> '2.5'."""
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


def _constr_map(building: dict) -> dict:
    """element description (lower) -> first constructionDetail description."""
    out: dict[str, str] = {}
    for ci in building.get("constructionInfo") or []:
        el = (ci.get("element") or {}).get("description") or ""
        det = (ci.get("constructionDetail") or {}).get("description") or ""
        key = _clean(el).lower()
        if key and key not in out and det:
            out[key] = _clean(det)
    return out


def _split_site(site: str) -> tuple[str, str]:
    """'7006 JONES RD, ODESSA' -> ('7006 JONES RD', 'ODESSA')."""
    site = _clean(site)
    if "," in site:
        street, city = site.rsplit(",", 1)
        return _clean(street), _clean(city)
    return site, ""


def _county_taxable(value_summary: list) -> tuple[str, str, str]:
    """(just, assessed, county-taxable) from the valueSummary rows."""
    if not value_summary:
        return "", "", ""
    just = _money(value_summary[0].get("marketVal"))
    assessed = _money(value_summary[0].get("assessedVal"))
    # county taxable = a non-school district row (max exemptions); fall back to first
    nonschool = [v for v in value_summary
                 if "school" not in _clean(v.get("taxDist")).lower()]
    pick = max(nonschool or value_summary,
               key=lambda v: v.get("exemptions") or 0)
    return just, assessed, _money(pick.get("taxableVal"))


def parse_hillsborough_record(data: dict, folio: str = "",
                              source_url: str = "") -> PropertyRecord:
    owner = _clean(data.get("owner")).rstrip(";").strip().rstrip(";").strip()

    site_address, site_city = _split_site(data.get("siteAddress"))

    mail = data.get("mailingAddress") or {}
    mail_addr = " ".join(x for x in (_clean(mail.get("addr1")),
                                     _clean(mail.get("addr2"))) if x)
    mail_city = _clean(mail.get("city"))
    mail_state = _clean(mail.get("state")) or "FL"
    mail_zip = _clean(mail.get("zip"))
    mail_csz = f"{mail_city}, {mail_state} {mail_zip}".strip().rstrip(",")
    # borrow the zip for the site CSZ when the mailing address is the home
    site_zip = mail_zip if (mail_city and site_city and
                            mail_city.upper() == site_city.upper()) else ""
    site_csz = f"{site_city}, FL {site_zip}".strip().rstrip() if site_city else ""
    site_csz = _clean(site_csz)

    lu = data.get("landUse") or {}
    use_code = _clean(lu.get("code"))
    use_desc = _clean(lu.get("description"))

    sub = data.get("subdivision") or {}
    taxdist = data.get("taxDist") or {}

    # ── buildings ──────────────────────────────────────────────────────── #
    buildings: list[BuildingDetail] = []
    bldg_total = 0
    for b in data.get("buildings") or []:
        if b.get("noData"):
            continue
        cm = _constr_map(b)
        try:
            bldg_total += int(round(float(b.get("value") or 0)))
        except (TypeError, ValueError):
            pass
        buildings.append(BuildingDetail(
            building_number=int(b.get("cardNumber") or (len(buildings) + 1)),
            site_address=site_address,
            building_type=_clean((b.get("type") or {}).get("description")),
            year_built=_num(b.get("yearBuilt")),
            building_value=_money(b.get("value")),
            stories=_num(b.get("stories")),
            bedrooms=_num(b.get("bedrooms")),
            baths=_num(b.get("bathrooms")),
            gross_area=_num(b.get("grossArea")),
            heated_area=_num(b.get("heatedArea")),
            effective_area=_num(b.get("grossArea")),
            exterior_wall=cm.get("exterior wall", ""),
            roof_structure=cm.get("roof structure", ""),
            roofing_cover=cm.get("roof cover", ""),
            interior_wall=cm.get("interior walls", ""),
            flooring=cm.get("interior flooring", ""),
            heating_fuel="",
            heating_type=cm.get("heat/ac", ""),
            air_conditioning=cm.get("heat/ac", ""),
        ))

    # ── land ───────────────────────────────────────────────────────────── #
    land: list[LandRecord] = []
    land_total = 0
    for l in data.get("landLines") or []:
        try:
            land_total += int(round(float(l.get("value") or 0)))
        except (TypeError, ValueError):
            pass
        lt = l.get("landType") or {}
        luse = l.get("landUse") or {}
        land.append(LandRecord(
            line=str(l.get("item") or (len(land) + 1)),
            code=_clean(luse.get("code")),
            use_description=_clean(luse.get("description")),
            zoning=_clean(l.get("zone")),
            front=_num(l.get("frontage")),
            depth=_num(l.get("depth")),
            category=_clean(lt.get("description")),
            land_units=_num(l.get("units")),
            land_type=_clean(lt.get("code")),
            land_value=_money(l.get("value")),
        ))

    # ── extra features ─────────────────────────────────────────────────── #
    feats: list[BuildingFeature] = []
    feat_total = 0
    for x in data.get("extraFeatures") or []:
        try:
            feat_total += int(round(float(x.get("featureValue") or 0)))
        except (TypeError, ValueError):
            pass
        feats.append(BuildingFeature(
            line=str(x.get("sequence") or (len(feats) + 1)),
            feature_code=_clean(x.get("code")),
            description=_clean(x.get("description")),
            building=_clean(x.get("building")),
            length=_clean(x.get("length")),
            width=_clean(x.get("width")),
            total_units=_clean(x.get("units")),
            value=_money(x.get("featureValue")),
        ))

    # ── sales ──────────────────────────────────────────────────────────── #
    sales: list[SaleRecord] = []
    for sh in data.get("salesHistory") or []:
        book, page = _clean(sh.get("book")), _clean(sh.get("page"))
        bp = f"{book}/{page}" if (book and page) else _clean(sh.get("docnum"))
        q = _clean(sh.get("qualified"))
        vi = _clean(sh.get("vacOrImp"))
        sales.append(SaleRecord(
            book_page=bp,
            sale_date=_iso_to_mdy(sh.get("saleDate")),
            sale_price=_money(sh.get("salePrice")),
            deed_type=_clean(sh.get("deedType")),
            qualified=("Q" if q.lower().startswith("q") else ("U" if q else "")),
            vacant_improved=("I" if vi.lower().startswith("i")
                             else ("V" if vi else "")),
        ))

    just, assessed, taxable = _county_taxable(data.get("valueSummary") or [])
    values = ValueSummary(
        total_building_value_certified=_money(bldg_total),
        total_building_value_progress="",
        extra_feature_value_certified=_money(feat_total),
        extra_feature_value_progress="",
        land_value_market_certified=_money(land_total),
        land_value_market_progress="",
        just_value_certified=just, just_value_progress="",
        assessed_value_certified=assessed, assessed_value_progress="",
        taxable_value_certified=taxable,
    )

    legal_raw = _clean(data.get("fullLegal") or data.get("shortLegal"))
    pin = _clean(data.get("pin"))

    return PropertyRecord(
        re_number=_clean(folio) or pin,
        owner_name=owner,
        mailing_address=mail_addr,
        mailing_city_state_zip=mail_csz,
        site_address=site_address,
        site_city_state_zip=site_csz,
        tax_district=_clean(taxdist.get("description")),
        property_use_code=use_code,
        property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code=_clean(sub.get("code")),
        subdivision_name=_clean(sub.get("description")),
        total_area=_num(data.get("acreage")),
        legal_description=[legal_raw] if legal_raw else [],
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number=pin,
        values=values,
        sales_history=sales,
        extra_features=feats,
        land_records=land,
        buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )
