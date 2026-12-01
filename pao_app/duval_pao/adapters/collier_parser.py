"""
Collier County parser (Collier County GIS Parcels FeatureServer)
================================================================
THINNEST county — county-GIS only. Collier's Property Appraiser site
(collierappraiser.com) puts an explicit anti-automation gate on its Real Property
search (it redirects automated access to Main_Search/Security/blocked.html), so
the CAMA data (values, building, sales) is NOT available to scrape. We do NOT
defeat that gate.

Instead this adapter uses the **official Collier County public GIS** parcels
layer, which legitimately publishes only: Folio/ParcelId, Owner, Site Address,
City, Zip, and (joined) Total Acres. Everything else — just/assessed/taxable
values, year built, beds/baths, sales — is left empty for **Zillow** to fill,
exactly as for the project's other thin counties (only thinner). Verified live
June 2026.
"""
from __future__ import annotations

from datetime import datetime

from ..models.property import PropertyRecord, ValueSummary


def _clean(s) -> str:
    return " ".join(str(s if s is not None else "").split()).strip()


def build_collier_record(attrs: dict, acres: str = "", source_url: str = "") -> PropertyRecord:
    folio = _clean(attrs.get("Folio") or attrs.get("ParcelId") or "")
    owner = _clean(attrs.get("OwnerLine1") or attrs.get("NAME1"))
    site = _clean(attrs.get("SiteStreetAddress"))
    city = _clean(attrs.get("SiteCity"))
    zc = _clean(attrs.get("SiteZipCode"))
    site_csz = f"{city}, FL {zc}".strip().rstrip() if city else ""

    return PropertyRecord(
        re_number=folio, owner_name=owner,
        mailing_address="", mailing_city_state_zip="",
        site_address=site, site_city_state_zip=site_csz,
        tax_district="",
        property_use_code="", property_use_desc="",
        num_buildings="0",
        subdivision_code="", subdivision_name="",
        total_area=f"{acres} AC" if acres else "",
        legal_description=[], official_record_book_page="",
        tile_number=folio,
        values=ValueSummary(
            total_building_value_certified="", total_building_value_progress="",
            extra_feature_value_certified="", extra_feature_value_progress="",
            land_value_market_certified="", land_value_market_progress="",
            just_value_certified="", just_value_progress="",
            assessed_value_certified="", assessed_value_progress="",
            taxable_value_certified=""),
        sales_history=[], extra_features=[], land_records=[], buildings=[],
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )
