"""
Generates a MISMO 2.6 GSE-compatible XML file from a PropertyRecord.
Appraise-It Pro can open this directly via File > Open or Home > Import MISMO XML.

Field mapping reference:
  PAO field              → MISMO element
  ─────────────────────────────────────────────────
  site_address           → SUBJECT_PROPERTY/ADDRESS/AddressLineText
  city                   → SUBJECT_PROPERTY/ADDRESS/CityName
  state                  → SUBJECT_PROPERTY/ADDRESS/StateCode
  zip                    → SUBJECT_PROPERTY/ADDRESS/PostalCode
  year_built             → PROPERTY_DETAIL/PropertyStructureBuiltYear
  just_value             → PROPERTY_VALUATION/PropertyValuationAmount
  bedrooms               → PROPERTY_IMPROVEMENT/BedroomCount
  baths                  → PROPERTY_IMPROVEMENT/FullBathroomCount
  heated_area            → PROPERTY_IMPROVEMENT/GrossLivingAreaSquareFeetCount
  legal_description      → PROPERTY_LEGAL/LegalDescriptionText
  owner_name             → PARTY[PropertyOwner]/FullName
  total_area (sqft)      → PROPERTY_SITE/SiteAreaSquareFeetCount
  subdivision            → PROPERTY_DETAIL/SubdivisionName
  property_use           → PROPERTY_DETAIL/PropertyUsageType
  sales history          → COMPARABLE_SALE entries
"""
from __future__ import annotations
import re
from xml.etree.ElementTree import Element, SubElement, tostring
from xml.dom.minidom import parseString
from datetime import datetime

from .models.property import PropertyRecord
from . import uad_mapping as uad


def _clean_dollar(value: str) -> str:
    """'$118,333.00' → '118333.00'"""
    return re.sub(r"[^\d.]", "", value) if value else "0.00"


def _parse_address(full_address: str) -> tuple[str, str, str, str]:
    """
    '937 ETHAN ALLEN ST'  → street='937 ETHAN ALLEN ST', city='', state='', zip=''
    'Jacksonville FL 32208-' → street='', city='Jacksonville', state='FL', zip='32208'
    """
    m = re.match(r"^(.*?),?\s+([A-Z]{2})\s+(\d{5})", full_address)
    if m:
        return "", m.group(1).strip(), m.group(2), m.group(3)
    return full_address, "", "", ""


def generate_mismo_xml(rec: PropertyRecord, county=None) -> str:
    """
    Returns a MISMO 2.6 XML string pre-filled with property data from PAO.
    """
    # Parse city/state/zip from site_city_state_zip
    csz = rec.site_city_state_zip  # e.g. "Jacksonville FL 32208-"
    city, state, zipcode = "", "FL", ""
    m = re.match(r"(.+?)\s+([A-Z]{2})\s+([\d\-]+)", csz)
    if m:
        city    = m.group(1).strip()
        state   = m.group(2)
        zipcode = m.group(3).replace("-", "")[:5]

    # Building info
    b = rec.buildings[0] if rec.buildings else None
    year_built   = b.year_built if b else ""
    bedrooms     = uad.format_count(b.bedrooms) if b else ""
    # FullBathroomCount is whole baths only (2.5 -> 2).
    baths        = uad.format_count(b.baths).split(".")[0] if b else ""
    heated_area  = b.heated_area               if b else ""
    gross_area   = b.gross_area                if b else ""

    # Land
    land = rec.land_records[0] if rec.land_records else None
    # total_area is acres for most counties — normalize to square feet.
    county_code = (getattr(county, "code", None)
                   or getattr(county, "county_code", None) or "")
    site_sqft  = uad.site_area_sqft(rec.total_area, county_code)
    zoning     = land.zoning if land else ""

    # Values
    just_value = _clean_dollar(rec.values.just_value_certified)
    assessed   = _clean_dollar(rec.values.assessed_value_certified)

    # Legal
    legal_text = " ".join(rec.legal_description)

    # Root
    root = Element("PROPERTY_APPRAISAL_REPORT")
    root.set("xmlns",    "http://www.mismo.org/residential/2009/schemas")
    root.set("xmlns:xsi","http://www.w3.org/2001/XMLSchema-instance")
    root.set("MISMOReferenceModelIdentifier", "2.6")

    # ── Header ──────────────────────────────────────────────────────────
    header = SubElement(root, "REPORT_HEADER")
    SubElement(header, "ReportDate").text = datetime.now().strftime("%Y-%m-%d")
    SubElement(header, "ReportTypeDescription").text = "Uniform Residential Appraisal Report"
    SubElement(header, "EffectiveDate").text = datetime.now().strftime("%Y-%m-%d")
    SubElement(header, "SourceSystem").text = "Appraisal Automation Professional"

    # ── Subject Property ────────────────────────────────────────────────
    subject = SubElement(root, "SUBJECT_PROPERTY")

    addr = SubElement(subject, "ADDRESS")
    SubElement(addr, "AddressLineText").text  = rec.site_address
    SubElement(addr, "CityName").text         = city
    SubElement(addr, "StateCode").text        = state
    SubElement(addr, "PostalCode").text       = zipcode
    SubElement(addr, "CountyName").text       = "Duval"

    prop_detail = SubElement(subject, "PROPERTY_DETAIL")
    SubElement(prop_detail, "ParcelIdentificationNumber").text = rec.re_number
    SubElement(prop_detail, "TaxYear").text                    = datetime.now().strftime("%Y")
    SubElement(prop_detail, "RealEstateTaxesAmount").text      = _clean_dollar(
        rec.values.taxable_value_certified)
    SubElement(prop_detail, "AssessedValueAmount").text        = assessed
    SubElement(prop_detail, "SubdivisionName").text            = rec.subdivision_name
    SubElement(prop_detail, "LegalDescriptionText").text       = legal_text
    if year_built:
        SubElement(prop_detail, "PropertyStructureBuiltYear").text = year_built
    if zoning:
        SubElement(prop_detail, "ZoningClassificationDescription").text = zoning
    SubElement(prop_detail, "PropertyUsageType").text          = rec.property_use_desc or "PrimaryResidence"

    # Site
    site = SubElement(subject, "PROPERTY_SITE")
    if site_sqft:
        SubElement(site, "SiteAreaSquareFeetCount").text = site_sqft
    if land:
        SubElement(site, "SiteZoningComplianceType").text = "LegalConforming"
        SubElement(site, "LandUseDescription").text       = land.use_description

    # Improvements
    if b:
        impr = SubElement(subject, "PROPERTY_IMPROVEMENTS")
        SubElement(impr, "PropertyStructureBuiltYear").text           = year_built
        SubElement(impr, "GrossLivingAreaSquareFeetCount").text       = heated_area
        SubElement(impr, "GrossAreaSquareFeetCount").text             = gross_area
        SubElement(impr, "BedroomCount").text                         = bedrooms
        SubElement(impr, "FullBathroomCount").text                    = baths
        SubElement(impr, "RoomCount").text                            = bedrooms
        SubElement(impr, "PropertyExteriorWallMaterialType").text     = b.exterior_wall
        SubElement(impr, "RoofMaterialDescription").text              = b.roofing_cover
        SubElement(impr, "HeatingSystemDescription").text             = b.heating_type
        SubElement(impr, "CoolingSystemDescription").text             = b.air_conditioning
        SubElement(impr, "BuildingStructureType").text                = b.building_type

    # Valuation
    valuation = SubElement(subject, "PROPERTY_VALUATIONS")
    pv = SubElement(valuation, "PROPERTY_VALUATION")
    pvd = SubElement(pv, "PROPERTY_VALUATION_DETAIL")
    SubElement(pvd, "PropertyValuationAmount").text              = just_value
    SubElement(pvd, "PropertyValuationMethodType").text          = "SalesComparisonApproach"
    SubElement(pvd, "PropertyValuationEffectiveDate").text       = datetime.now().strftime("%Y-%m-%d")
    SubElement(pvd, "AppraisedValueAmount").text                 = just_value

    # ── Owner ────────────────────────────────────────────────────────────
    if rec.owner_name:
        parties = SubElement(root, "PARTIES")
        party   = SubElement(parties, "PARTY")
        ind     = SubElement(party, "INDIVIDUAL")
        n       = SubElement(ind, "n")
        SubElement(n, "FullName").text = rec.owner_name
        maddr   = SubElement(party, "ADDRESSES")
        ma      = SubElement(maddr, "ADDRESS")
        SubElement(ma, "AddressLineText").text = rec.mailing_address
        SubElement(ma, "AddressType").text     = "Mailing"
        csz_raw = rec.mailing_city_state_zip
        m2 = re.match(r"(.+?),?\s+([A-Z]{2})\s+([\d\-]+)", csz_raw)
        if m2:
            SubElement(ma, "CityName").text   = m2.group(1).strip()
            SubElement(ma, "StateCode").text  = m2.group(2)
            SubElement(ma, "PostalCode").text = m2.group(3)[:5]
        roles = SubElement(party, "ROLES")
        role  = SubElement(roles, "ROLE")
        SubElement(role, "ROLE_DETAIL").text  = ""
        SubElement(SubElement(role, "ROLE_DETAIL"), "PartyRoleType").text = "PropertyOwner"

    # ── Sales History (as comparables reference) ─────────────────────────
    if rec.sales_history:
        sales_section = SubElement(root, "SALES_HISTORY")
        for i, sale in enumerate(rec.sales_history[:6], 1):
            se = SubElement(sales_section, "SALE_TRANSACTION")
            se.set("SequenceNumber", str(i))
            SubElement(se, "SaleDate").text          = sale.sale_date
            SubElement(se, "SalePriceAmount").text   = _clean_dollar(sale.sale_price)
            SubElement(se, "DeedInstrumentType").text= sale.deed_type
            SubElement(se, "SaleQualifiedType").text = sale.qualified
            SubElement(se, "BookPageReference").text = sale.book_page

    # ── Extra Features ───────────────────────────────────────────────────
    if rec.extra_features:
        features = SubElement(root, "PROPERTY_FEATURES")
        for feat in rec.extra_features:
            fe = SubElement(features, "FEATURE")
            SubElement(fe, "FeatureCode").text       = feat.feature_code
            SubElement(fe, "FeatureDescription").text= feat.description
            SubElement(fe, "FeatureValue").text      = _clean_dollar(feat.value)

    # ── Source metadata ─────────────────────────────────────────────────
    meta = SubElement(root, "DATA_SOURCE")
    SubElement(meta, "SourceName").text      = "Duval County Property Appraiser"
    SubElement(meta, "SourceURL").text       = rec.source_url
    SubElement(meta, "RetrievedDateTime").text = rec.fetch_timestamp

    # Pretty-print
    raw = tostring(root, encoding="unicode")
    dom = parseString(raw)
    return dom.toprettyxml(indent="  ", encoding=None)


def save_mismo_xml(rec: PropertyRecord, output_path: str, county=None) -> str:
    """Save MISMO XML to a file and return the path."""
    xml_str = generate_mismo_xml(rec, county=county)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(xml_str)
    return output_path
