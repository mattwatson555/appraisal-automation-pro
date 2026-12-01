"""
Brevard County (bcpao.us) JSON parser
=====================================
Maps Brevard's Property Search API JSON to PropertyRecord.

Two payload shapes:
  - DETAIL  /api/v1/account/{account}?activeonly=true  -> full record
  - SUMMARY /api/v1/search?...                          -> list of summaries
    (used as a fallback record when the detail fetch is unavailable)

Detail notes:
  - valueSummary[0] holds 3 roll years: unsuffixed = current, "1" = prior,
    "2" = two back. No land/building value split is published — only
    market / assessed / taxable (+ school variants & exemptions).
  - salesHistory: ISO datetimes; qualified bool -> Q/U;
    vacantOrImproved: true=Vacant, false=Improved, null=unknown.
  - buildings[].constructionInfo: element labels EXTERIOR WALL / FRAME /
    ROOF / ROOF STRUCTURE. No beds/baths (Zillow covers those).
  - totalBaseArea ~ heated/base, totalSubArea ~ gross.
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


def _money(v) -> str:
    if v is None or v == "":
        return ""
    if isinstance(v, str):
        return v.strip()
    try:
        return "${:,.0f}".format(float(v))
    except (TypeError, ValueError):
        return str(v)


def _s(v) -> str:
    return ("" if v is None else str(v)).strip()


def _iso_to_us(date: str) -> str:
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", date or "")
    if not m:
        return _s(date)
    y, mo, d = m.groups()
    return f"{int(mo)}/{int(d)}/{y}"


def _split_site(site: str, mail_city: str = "") -> tuple[str, str]:
    """'600 LUCAS PL MERRITT ISLAND FL 32953' -> street, 'CITY FL zip'."""
    site = _s(site)
    if not site:
        return "", ""
    if mail_city:
        idx = site.upper().rfind(" " + mail_city.upper() + " ")
        if idx > 0:
            return site[:idx].strip(), site[idx + 1:].strip()
    m = re.search(r"^(.*\S)\s+([A-Z][A-Za-z]*)\s+(FL)\s+(\d{5})(-\d+)?\s*$", site)
    if m:
        return m.group(1).strip(), f"{m.group(2)} FL {m.group(4)}"
    m2 = re.search(r"\s+FL\s*(\d{5})?\s*$", site)
    if m2:
        return site[:m2.start()].strip(), site[m2.start():].strip()
    return site, ""


def parse_brevard_detail(data: dict, source_url: str = "") -> PropertyRecord:
    mail = data.get("mailingAddress") or {}
    mail_city = _s(mail.get("city"))
    site_addr, site_csz = _split_site(_s(data.get("siteAddress")), mail_city)

    owners = data.get("ownerNames") or []
    owner = ", ".join(_s(o.get("ownerName")) for o in owners if _s(o.get("ownerName"))) \
        or _s(data.get("owner")).replace("; ", ", ")

    mail_addr = " ".join(x for x in (_s(mail.get("addr1")), _s(mail.get("addr2"))) if x)
    mail_csz = " ".join(x for x in (mail_city, _s(mail.get("state")), _s(mail.get("zip"))) if x)
    if mail_city and "," not in mail_csz:
        mail_csz = mail_csz.replace(f"{mail_city} ", f"{mail_city}, ", 1)

    use = data.get("propertyUse") or {}
    millage = data.get("millage") or {}

    vs = (data.get("valueSummary") or [{}])[0]
    values = ValueSummary(
        total_building_value_certified="",
        total_building_value_progress="",
        extra_feature_value_certified="",
        extra_feature_value_progress="",
        land_value_market_certified="",
        land_value_market_progress="",
        just_value_certified=_money(vs.get("marketVal")) or _s(data.get("marketValue")),
        just_value_progress="",
        assessed_value_certified=_money(vs.get("assessedVal")),
        assessed_value_progress="",
        taxable_value_certified=_money(vs.get("taxableVal")),
    )

    sales: list[SaleRecord] = []
    for s in data.get("salesHistory") or []:
        book, page = _s(s.get("book")), _s(s.get("page"))
        vi = s.get("vacantOrImproved")
        sales.append(
            SaleRecord(
                book_page=f"{book}/{page}" if (book or page) else "",
                sale_date=_iso_to_us(_s(s.get("saleDate"))),
                sale_price=_money(s.get("salePrice")),
                deed_type=_s(s.get("deedCode")),
                qualified="Q" if s.get("qualified") else ("U" if s.get("qualified") is False else ""),
                vacant_improved="" if vi is None else ("V" if vi else "I"),
            )
        )

    buildings: list[BuildingDetail] = []
    feats: list[BuildingFeature] = []
    for b in data.get("buildings") or []:
        con = {_s(c.get("code")).upper(): _s(c.get("description"))
               for c in (b.get("constructionInfo") or [])}
        floors = _s(b.get("floors")).lstrip("0") or _s(b.get("floors"))
        buildings.append(
            BuildingDetail(
                building_number=int(b.get("bldgSequence") or len(buildings) + 1),
                site_address=site_addr,
                building_type=_s((b.get("bldgUse") or {}).get("description")),
                year_built=_s(b.get("yearBuilt")),
                building_value="",
                stories=floors,
                bedrooms="",
                baths="",
                gross_area=_s(b.get("totalSubArea")),
                heated_area=_s(b.get("totalBaseArea")),
                effective_area="",
                exterior_wall=con.get("EXTERIOR WALL", ""),
                roof_structure=con.get("ROOF STRUCTURE", ""),
                roofing_cover=con.get("ROOF", ""),
                interior_wall="",
                flooring="",
                heating_fuel="",
                heating_type="",
                air_conditioning="",
            )
        )
        for x in b.get("extraFeatureInfo") or []:
            feats.append(
                BuildingFeature(
                    line=str(len(feats) + 1),
                    feature_code="",
                    description=_s(x.get("description")),
                    building=str(b.get("bldgSequence") or ""),
                    length="", width="",
                    total_units=_s(x.get("units")),
                    value="",
                )
            )
    for x in data.get("addlXFeatures") or []:
        feats.append(
            BuildingFeature(
                line=str(len(feats) + 1),
                feature_code="",
                description=_s(x.get("description")),
                building="",
                length="", width="",
                total_units=_s(x.get("units")),
                value="",
            )
        )

    land: list[LandRecord] = []
    for i, l in enumerate(data.get("landInfo") or []):
        sc = l.get("siteCode") or {}
        land.append(
            LandRecord(
                line=str(i + 1),
                code=_s(sc.get("code")),
                use_description=_s(sc.get("description")),
                zoning="",
                front="", depth="",
                category="",
                land_units=_s(l.get("acreage")),
                land_type="AC",
                land_value="",
            )
        )

    legal = _s(data.get("legalDescription"))

    return PropertyRecord(
        re_number=_s(data.get("parcelID")),
        owner_name=owner,
        mailing_address=mail_addr,
        mailing_city_state_zip=mail_csz,
        site_address=site_addr,
        site_city_state_zip=site_csz,
        tax_district=_s(millage.get("description")),
        property_use_code=_s(use.get("code")),
        property_use_desc=_s(use.get("description")),
        num_buildings=str(len(buildings)),
        subdivision_code="",
        subdivision_name=_s(data.get("subdivisionName")),
        total_area=_s(data.get("acreage")),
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


def parse_brevard_summary(item: dict, source_url: str = "") -> PropertyRecord:
    """Build a usable (partial) record from a search-summary row."""
    mail_city = ""
    m4 = _s(item.get("mailFormatted4"))
    mm = re.match(r"(.+?)\s+FL\s+\d{5}", m4)
    if mm:
        mail_city = mm.group(1).strip()
    site_addr, site_csz = _split_site(_s(item.get("siteAddress")), mail_city)

    sale_date = _iso_to_us(_s(item.get("saleDate")))
    book, page = _s(item.get("officialBook")), _s(item.get("officialPage"))
    sales = []
    if sale_date or book or page or item.get("salePrice"):
        sales.append(
            SaleRecord(
                book_page=f"{book}/{page}" if (book or page) else "",
                sale_date=sale_date,
                sale_price=_money(item.get("salePrice")),
                deed_type="",
                qualified="",
                vacant_improved="",
            )
        )

    year_built = _s(item.get("yearBuilt"))
    buildings = []
    if year_built:
        buildings.append(
            BuildingDetail(
                building_number=1,
                site_address=site_addr,
                building_type=_s(item.get("landUseCode")),
                year_built=year_built,
                building_value="",
                stories="", bedrooms="", baths="",
                gross_area=_s(item.get("totalSubArea") or ""),
                heated_area=_s(item.get("totalBaseArea") or ""),
                effective_area="",
                exterior_wall="", roof_structure="", roofing_cover="",
                interior_wall="", flooring="",
                heating_fuel="", heating_type="", air_conditioning="",
            )
        )

    mail_lines = [x for x in (_s(item.get("mailFormatted3")), m4) if x]

    return PropertyRecord(
        re_number=_s(item.get("parcelID")),
        owner_name=_s(item.get("owners")).replace("; ", ", "),
        mailing_address=mail_lines[0] if mail_lines else "",
        mailing_city_state_zip=mail_lines[1] if len(mail_lines) > 1 else "",
        site_address=site_addr,
        site_city_state_zip=site_csz,
        tax_district=_s(item.get("taxingDistrict")),
        property_use_code="",
        property_use_desc=_s(item.get("landUseCode")),
        num_buildings=str(len(buildings)),
        subdivision_code="",
        subdivision_name=_s(item.get("subdivisionName")),
        total_area=_s(item.get("acreage")),
        legal_description=[],
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number="",
        values=ValueSummary(
            total_building_value_certified="", total_building_value_progress="",
            extra_feature_value_certified="", extra_feature_value_progress="",
            land_value_market_certified="", land_value_market_progress="",
            just_value_certified=_money(item.get("marketValue")),
            just_value_progress="",
            assessed_value_certified="", assessed_value_progress="",
            taxable_value_certified="",
        ),
        sales_history=sales,
        extra_features=[],
        land_records=[],
        buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )
