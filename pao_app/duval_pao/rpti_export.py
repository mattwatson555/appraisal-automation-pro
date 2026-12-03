"""
Generates a native Appraise-It Pro .rpti file from a PropertyRecord.

The .rpti format (from api.sfrep.com/rpti) is a ZIP containing:
  Report.xml  — AIXML 1.5 data
  Rtf/        — RTF files for extended text fields
  Pdf/        — PDF attachments
  Images/     — image attachments

Field-routing rules (obeyed throughout this file):
  1. County (PAO) data is source of truth. It is NEVER overwritten.
  2. Zillow fills fields the county leaves blank, or fields the county
     doesn't track at all (HOA, appliances, fireplaces, flood, etc.).
  3. Subjective / judgment fields are left blank for the appraiser:
       - Effective Age
       - Quality of Construction (Q-ratings)
       - Condition (C-ratings)
       - View / Location ratings
       - Adjustments
       - Reconciliation / final value opinion
  4. The one special case: the county publishes taxable VALUE, not annual
     TAXES PAID. The FNMA R.E. Taxes $ field wants taxes paid. So Zillow's
     tax_annual_amount (from taxHistory) is the authoritative source for
     that specific field. The county's taxable value goes to TaxableValueAmount.

Field IDs marked [CONFIRMED] come from SFREP official samples. [GUESS] IDs
should be verified against Appraise-It Pro's Field Details Pane — see
FIELD_ID_GUIDE.md.
"""
from __future__ import annotations
import io
import re
import zipfile
from datetime import datetime
from xml.etree.ElementTree import Element, SubElement, tostring
from xml.dom.minidom import parseString

from .models.property import PropertyRecord
from . import uad_mapping as uad

# ZillowData and FloodData are optional — imported lazily to avoid cycles


# ── Helpers ──────────────────────────────────────────────────────────────── #

def _clean_dollar(value: str) -> str:
    """'$118,333.00' → '118333.00'"""
    return re.sub(r"[^\d.]", "", value) if value else ""


def _tf(parent: Element, field_id: str, data: str,
        comp_type: str = "", base_comp_index: int = 0) -> None:
    """Add a TextField element, skipping empty values."""
    if data is None:
        return
    s = str(data).strip()
    if not s or s.lower() in ("none", "null"):
        return
    el = SubElement(parent, "TextField")
    el.set("Id", field_id)
    if comp_type:
        el.set("CompType", comp_type)
        el.set("BaseCompIndex", str(base_comp_index))
    el.set("Data", s)


def _cb(parent: Element, field_id: str, checked: bool) -> None:
    """Add a CheckBoxField element."""
    el = SubElement(parent, "CheckBoxField")
    el.set("Id", field_id)
    el.set("Data", "true" if checked else "false")


def _parse_csz(csz: str) -> tuple[str, str, str]:
    """'Jacksonville FL 32208-' → ('Jacksonville', 'FL', '32208')"""
    m = re.match(r"(.+?),?\s+([A-Z]{2})\s+([\d\-]+)", csz)
    if m:
        return m.group(1).strip(), m.group(2), m.group(3).replace("-", "")[:5]
    return csz, "", ""


def _make_rtf(text: str) -> bytes:
    """Wrap plain text in minimal valid RTF format."""
    safe = text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
    # RTF ignores raw newlines, so multi-line legals would run together
    # ("LOT 5BLOCK 3"). Emit an explicit paragraph break instead.
    safe = safe.replace("\r\n", "\n").replace("\n", "\\par ")
    rtf = "{\\rtf1\\ansi\\deff0 {\\fonttbl{\\f0 Arial;}}{\\f0\\fs20 " + safe + "}}"
    return rtf.encode("ascii", errors="replace")


def _county_or_zillow(county_val, zillow_val) -> str:
    """
    County-wins helper. Returns county_val if present, else zillow_val, else "".
    Treats None, empty, and "None" strings as blank.
    """
    if county_val:
        s = str(county_val).strip()
        if s and s.lower() != "none":
            return s
    if zillow_val:
        s = str(zillow_val).strip()
        if s and s.lower() != "none":
            return s
    return ""


def _is_blank(v) -> bool:
    if v is None:
        return True
    s = str(v).strip()
    return not s or s.lower() in ("none", "null")


# ── Main report builder ──────────────────────────────────────────────────── #

def generate_report_xml(rec: PropertyRecord, zillow=None, flood=None, county=None) -> Element:
    """
    Build the AIXML 1.5 Report.xml content.
    Form ID FNMA-1004-0911 = Uniform Residential Appraisal Report (March 2005).

    county: optional CountyConfig or adapter supplying State / County names.
            Falls back to FL / Duval when not provided (legacy behavior).
    zillow: optional ZillowData — fills gaps, never overwrites PAO.
    flood:  optional FloodData  — populates FEMA fields (always Zillow-or-FEMA
            territory; PAO doesn't publish this).
    """
    # County-driven defaults for the State and County fields. Accepts either a
    # CountyConfig or a live adapter — both expose .state and .county_name.
    _default_state  = getattr(county, "state", None) or "FL"
    _default_county = getattr(county, "county_name", None) or "Duval"
    # CountyConfig exposes .code, a live adapter exposes .county_code.
    _county_code = (getattr(county, "code", None)
                    or getattr(county, "county_code", None) or "")

    v = rec.values
    b = rec.buildings[0] if rec.buildings else None
    l = rec.land_records[0] if rec.land_records else None

    z_ok = zillow is not None and not getattr(zillow, "error", "")
    f_ok = flood  is not None and not getattr(flood, "error", "")

    # ── Root ──────────────────────────────────────────────────────────── #
    root = Element("Report")
    root.set("xmlns:xsd", "http://www.w3.org/2001/XMLSchema")
    root.set("xmlns:xsi", "http://www.w3.org/2001/XMLSchema-instance")

    app = SubElement(root, "Application")
    app.set("VendorName",     "Appraisal Automation Professional")
    app.set("ProductName",    "Appraisal Automation Professional")
    app.set("ProductVersion", "1.1.0")
    app.set("AixmlVersion",   "1.5")

    # Geocoding — include lat/lon when Zillow or FEMA provides them
    geo = SubElement(root, "Geocoding")
    addr_geo = SubElement(geo, "Address")
    addr_geo.set("Street",    rec.site_address or rec.mailing_address or "")
    addr_geo.set("Source",    "")
    addr_geo.set("Precision", "")
    lat = ""
    lon = ""
    if z_ok and zillow.latitude and zillow.longitude:
        lat, lon = zillow.latitude, zillow.longitude
    elif f_ok and flood.latitude and flood.longitude:
        lat, lon = flood.latitude, flood.longitude
    if lat:
        addr_geo.set("Latitude",  lat)
    if lon:
        addr_geo.set("Longitude", lon)

    forms = SubElement(root, "Forms")

    # ── FNMA-1004-0911 ────────────────────────────────────────────────── #
    form = SubElement(forms, "Form")
    form.set("Id", "FNMA-1004-0911")
    fields = SubElement(form, "Fields")

    # ── Subject identification ────────────────────────────────────────── #
    site_street = (rec.site_address or "").strip()
    if not site_street:
        site_street = (rec.mailing_address or "").strip()
    city, state, zipcode = _parse_csz(rec.site_city_state_zip)
    if not city:
        city, state, zipcode = _parse_csz(rec.mailing_city_state_zip)

    _tf(fields, "StreetAddress",    site_street)
    _tf(fields, "City",             city)
    _tf(fields, "State",            state or _default_state)
    _tf(fields, "ZipCode",          zipcode)
    _tf(fields, "County",           _default_county)
    _tf(fields, "OwnerName",        rec.owner_name)
    _tf(fields, "BorrowerName",     rec.owner_name)
    _tf(fields, "FileNumber",       rec.re_number)
    _tf(fields, "SecondLineAddress",
        (city + ", " + (state or _default_state) + " " + zipcode).strip())

    # ── Objective checkboxes derivable from PAO/Zillow facts ──────────── #
    # These are facts, not appraiser judgment, so safe to auto-fill:

    # Occupant detection: infer from whether the owner's mailing address
    # matches the site address. The PAO page structure varies:
    #   - Some pages list a separate mailing address (different from site)
    #   - Some pages omit a separate site section entirely; the only address
    #     on file is the mailing address, which implies owner-occupancy
    # We use the same "site_street falls back to mailing_address" pattern
    # the rest of the code uses, so properties where PAO omits the site
    # block still get the Owner checkbox ticked.
    def _norm_addr(a):
        return re.sub(r"\s+", " ", (a or "").strip().upper().rstrip(","))
    n_site_addr = _norm_addr(rec.site_address)
    n_mail_addr = _norm_addr(rec.mailing_address)
    n_site_csz  = _norm_addr(rec.site_city_state_zip)
    n_mail_csz  = _norm_addr(rec.mailing_city_state_zip)

    if not n_site_addr and n_mail_addr:
        # PAO gave only a mailing address (no separate site) → owner-occupied.
        # This is the implicit-owner case the v55 fix didn't cover.
        _cb(fields, "OccupantOwnerCheckBox", True)    # CONFIRMED ✓
    elif n_site_addr:
        site_full = f"{n_site_addr} {n_site_csz}".strip()
        mail_full = f"{n_mail_addr} {n_mail_csz}".strip()
        if not mail_full or mail_full == site_full:
            _cb(fields, "OccupantOwnerCheckBox", True)    # CONFIRMED ✓
        else:
            # Owner mails elsewhere → subject is likely tenant-occupied.
            # Can't confidently distinguish tenant vs vacant, lean tenant.
            _cb(fields, "OccupantTenantCheckBox", True)   # CONFIRMED ✓

    # Appraised Value Date = today's date (appraiser can change if needed)
    _tf(fields, "AppraisedValueDate",
        datetime.now().strftime("%m/%d/%Y"))          # CONFIRMED ✓

    # Units count — the 1004 is for 1-unit properties. Tick when PAO
    # property-use description clearly says single family.
    pud = (rec.property_use_desc or "").upper()
    if "SINGLE FAMILY" in pud or "SFR" in pud:
        _cb(fields, "UnitsCountOneCheckBox", True)    # CONFIRMED ✓

    # Property Type Detached — Zillow home_type == "SINGLE_FAMILY" means
    # free-standing single-family (as opposed to townhouse/condo).
    if z_ok and zillow.home_type:
        ht = zillow.home_type.upper().replace(" ", "_")
        if ht == "SINGLE_FAMILY":
            _cb(fields, "PropertyTypeDetachedCheckBox", True)  # CONFIRMED ✓
        elif ht in ("TOWNHOUSE", "CONDO", "MULTI_FAMILY"):
            _cb(fields, "PropertyTypeAttachedCheckBox", True)  # CONFIRMED ✓

    # Property Type Existing — if year built exists and is at least 1 year
    # prior to today, it's an existing structure (not proposed / under construction).
    _yb = ""
    if rec.buildings and rec.buildings[0].year_built:
        _yb = rec.buildings[0].year_built
    elif z_ok and zillow.year_built:
        _yb = zillow.year_built
    if _yb.isdigit() and int(_yb) < datetime.now().year:
        _cb(fields, "PropertyTypeExistingCheckBox", True)  # CONFIRMED ✓

    # ── Legal & parcel ────────────────────────────────────────────────── #
    legal_text = " ".join(rec.legal_description)
    if legal_text.strip():
        legal_el = SubElement(fields, "TextField")
        legal_el.set("Id", "LegalDescription")
        legal_el.set("Data", legal_text[:100])
        ext = SubElement(legal_el, "ExtendedComment")
        ext.set("Title", "Legal Description")
        ext.set("Data", "legal.rtf")
    _tf(fields, "NeighborhoodName",      rec.subdivision_name)
    _tf(fields, "AssessorsParcelNumber", rec.re_number)
    _tf(fields, "MapReference",          rec.re_number)

    # ── R.E. Taxes: the corrected mapping ─────────────────────────────── #
    # County publishes taxable VALUE; Zillow taxHistory has taxes PAID.
    # The FNMA "R.E. Taxes $" field wants taxes paid.
    # NOTE: the 1004 does NOT have separate TaxableValue/AssessedValue fields.
    # PAO's taxable_value_certified and assessed_value_certified are appended
    # to the DataSources audit note below so the appraiser can see them.
    if z_ok and zillow.tax_annual_amount:
        _tf(fields, "RealEstateTaxAmount", _clean_dollar(zillow.tax_annual_amount))
    # If Zillow provided a tax year, use it. Don't fall back to the current
    # year — that's misleading when we don't actually have tax data.
    # The appraiser will enter the correct year alongside the amount.
    if z_ok and zillow.tax_year:
        _tf(fields, "RealEstateTaxYear", zillow.tax_year)  # CONFIRMED ✓

    # ── Site ──────────────────────────────────────────────────────────── #
    _tf(fields, "SpecificZoningClassification", l.zoning if l else "")

    # Site area — county total_area wins; Zillow lot_size fallback (numeric only)
    # Counties disagree on units here (Duval/Lee/Miami-Dade publish square
    # feet, most others publish acres), so normalize to square feet first.
    site_area = uad.site_area_sqft(rec.total_area, _county_code)
    if _is_blank(site_area) and z_ok and zillow.lot_size:
        # zillow.lot_size is e.g. "5641 sqft" — extract number when unit is sqft
        m = re.match(r"([\d,]+)\s*(sqft|sq ft|square feet)?", zillow.lot_size, re.I)
        if m and (m.group(2) or "sqft") in ("sqft", "sq ft", "square feet"):
            site_area = m.group(1).replace(",", "")
    if site_area:
        _tf(fields, "Dimensions", f"{site_area} sq ft")   # CONFIRMED ✓
        _tf(fields, "Area",       site_area)              # CONFIRMED ✓
        # NOTE: SiteArea / SiteAreaUnits don't exist on the 1004 — Dimensions
        # and Area are the two fields the form has.

    # ── FEMA flood section ───────────────────────────────────────────── #
    # PAO doesn't publish flood data; Zillow can, FEMA NFHL is authoritative.
    flood_zone = ""
    flood_sfha = ""
    fema_map   = ""
    fema_date  = ""
    if f_ok:
        flood_zone = flood.flood_zone
        flood_sfha = flood.flood_hazard_area
        fema_map   = flood.fema_map_number
        fema_date  = flood.fema_map_date

    if flood_zone:
        _tf(fields, "NFIPFloodZoneIdentifier", flood_zone)    # CONFIRMED ✓
    if flood_sfha:
        # Appraise-It Pro uses two checkboxes (not a text field) for SFHA Yes/No
        _cb(fields, "NFIPSpecialFloodHazardAreaYesCheckBox", flood_sfha == "Yes")  # CONFIRMED ✓
        _cb(fields, "NFIPSpecialFloodHazardAreaNoCheckBox",  flood_sfha == "No")   # CONFIRMED ✓
    if fema_map:
        _tf(fields, "NFIPMapNumber", fema_map)                # CONFIRMED ✓
    if fema_date:
        _tf(fields, "NFIPMapPanelEffectiveDate", fema_date)   # CONFIRMED ✓

    # Census Tract — populated as a side-effect of the FEMA geocoding call
    if f_ok and flood.census_tract:
        _tf(fields, "CensusTract", flood.census_tract)        # CONFIRMED ✓

    # ── Improvements ──────────────────────────────────────────────────── #
    if b:
        # Actual Age — derived from year built (objective, safe to compute)
        year_built = _county_or_zillow(b.year_built, zillow.year_built if z_ok else "")
        if year_built and year_built.isdigit():
            _tf(fields, "YearBuiltDescription", year_built)
            actual_age = str(datetime.now().year - int(year_built))
            _tf(fields, "ActualAgeDescription", actual_age)      # CONFIRMED ✓
        # EffectiveAge is DELIBERATELY not populated — appraiser judgment.

        # GLA
        gla = _county_or_zillow(b.heated_area, zillow.living_area if z_ok else "")
        _tf(fields, "GrossLivingArea", gla)
        # Cost Approach repeats the same GLA in its own field
        _tf(fields, "CostApproachGrossLivingArea", gla)     # CONFIRMED ✓

        # Stories — county first, Zillow second, no default fallback
        stories = _county_or_zillow(
            uad.format_count(b.stories),
            (zillow.stories if z_ok else ""))
        _tf(fields, "StoriesCount", stories)

        # Design / style
        design = _county_or_zillow(b.building_type,
                                   zillow.architectural_style if z_ok else "")
        if _is_blank(design) and z_ok and zillow.home_type:
            design = zillow.home_type.replace("_", " ").title()
        _tf(fields, "DesignDescription", design)

        # Room counts — county first. Only RoomCountBedrooms/Bathrooms exist
        # on this form version; AboveGrade* and Total* are UAD 3.6 fields.
        beds = _county_or_zillow(
            uad.format_count(b.bedrooms),
            (zillow.bedrooms if z_ok else ""))
        # Keep half baths ("2.5"); split(".")[0] used to truncate them to "2".
        baths = _county_or_zillow(
            uad.format_count(b.baths),
            (zillow.bathrooms if z_ok else ""))
        _tf(fields, "RoomCountBedrooms",  beds)   # CONFIRMED ✓
        _tf(fields, "RoomCountBathrooms", baths)  # CONFIRMED ✓

        # Materials — county wins, Zillow fills
        _tf(fields, "ExteriorWalls",  b.exterior_wall)     # CONFIRMED ✓
        _tf(fields, "ExteriorRoofSurface",                  # CONFIRMED ✓ (was RoofSurface)
            _county_or_zillow(b.roofing_cover,
                              uad.map_roof_material(zillow.roof_type) if z_ok else ""))
        _tf(fields, "InteriorFloors",
            _county_or_zillow(b.flooring,
                              uad.map_flooring(zillow.flooring) if z_ok else ""))
        _tf(fields, "InteriorWalls", b.interior_wall)

        # Heating — CONFIRMED: three separate checkboxes (FWA / HWBB / Radiant),
        # NOT a text field. PAO's raw "4 Forced-Ducted" gets mapped to FWA.
        heating_type = b.heating_type
        heating_fuel = b.heating_fuel
        if z_ok:
            if _is_blank(heating_type):
                heating_type = uad.map_heating_type(zillow.heating)
            if _is_blank(heating_fuel):
                heating_fuel = uad.map_heating_fuel(zillow.heating)
        # Run PAO heating thru the mapper too — "4 Forced-Ducted" → "FWA"
        mapped_heat = uad.map_heating_type(heating_type) if heating_type else ""
        _cb(fields, "HeatingTypeFWACheckBox",     mapped_heat == "FWA")          # CONFIRMED ✓
        _cb(fields, "HeatingTypeHWBBCheckBox",    mapped_heat == "HWBB")         # CONFIRMED ✓
        _cb(fields, "HeatingTypeRadiantCheckBox", mapped_heat == "Radiant")      # CONFIRMED ✓
        # Anything else (Heat Pump, Baseboard, Wall Furnace, unknowns) → "Other"
        is_other_heat = bool(heating_type) and mapped_heat not in ("FWA", "HWBB", "Radiant", "")
        _cb(fields, "HeatingTypeOtherCheckBox", is_other_heat)                   # CONFIRMED ✓
        if is_other_heat:
            _tf(fields, "HeatingTypeOtherDescription", mapped_heat)              # CONFIRMED ✓
        # HeatingFuel — still GUESS; keep as text field for now
        _tf(fields, "HeatingFuel", heating_fuel)

        # Cooling — CONFIRMED: Central Air Yes / Individual / Other checkboxes
        cooling = b.air_conditioning
        if _is_blank(cooling) and z_ok:
            cooling = uad.map_cooling_type(zillow.cooling)
        mapped_cool = uad.map_cooling_type(cooling) if cooling else ""
        is_central    = mapped_cool.startswith("Central")
        is_individual = mapped_cool == "Individual"
        is_other      = bool(cooling) and not is_central and not is_individual and mapped_cool != "None"
        _cb(fields, "CoolingTypeCentralAirYesCheckBox", is_central)     # CONFIRMED ✓
        _cb(fields, "CoolingTypeIndividualCheckBox",    is_individual)  # CONFIRMED ✓
        _cb(fields, "CoolingTypeOtherCheckBox",         is_other)       # CONFIRMED ✓
        if is_other:
            _tf(fields, "CoolingTypeOtherDescription", cooling)         # CONFIRMED ✓

        # Foundation — CONFIRMED IDs (added 'CheckBox' suffix)
        if z_ok:
            fnd = uad.map_foundation(zillow.foundation)
            _cb(fields, "FoundationConcreteSlabCheckBox",    fnd["ConcreteSlab"])    # CONFIRMED ✓
            _cb(fields, "FoundationCrawlSpaceCheckBox",      fnd["CrawlSpace"])      # CONFIRMED ✓
            _cb(fields, "FoundationFullBasementCheckBox",    fnd["FullBasement"])    # CONFIRMED ✓
            _cb(fields, "FoundationPartialBasementCheckBox", fnd["PartialBasement"]) # CONFIRMED ✓

        # Appliances — CONFIRMED IDs (plural 'Appliances' + 'CheckBox' suffix)
        if z_ok:
            ap = uad.map_appliances(zillow.appliances)
            _cb(fields, "AppliancesRefrigeratorCheckBox", ap["Refrigerator"])  # CONFIRMED ✓
            _cb(fields, "AppliancesRangeOvenCheckBox",    ap["RangeOven"])     # CONFIRMED ✓
            _cb(fields, "AppliancesDishwasherCheckBox",   ap["Dishwasher"])    # CONFIRMED ✓
            _cb(fields, "AppliancesDisposalCheckBox",     ap["Disposal"])      # CONFIRMED ✓
            _cb(fields, "AppliancesMicrowaveCheckBox",    ap["Microwave"])     # CONFIRMED ✓
            _cb(fields, "AppliancesWasherDryerCheckBox",  ap["WasherDryer"])   # CONFIRMED ✓

        # ── Amenities — PAO extra features + Zillow merged ──────────────── #
        # Independent of Zillow: the county's extra-features list often has
        # fireplaces, decks, patios, porches, pools, and fences as separate
        # value-bearing improvements. Scanning that list gives us coverage
        # even when Zillow serves a degraded "lite" response without resoFacts.
        def _pao_match(*keywords):
            kws = [k.lower() for k in keywords]
            for ef in (rec.extra_features or []):
                desc = (ef.description or "").lower()
                if any(k in desc for k in kws):
                    return True
            return False

        pao_fireplace_count = sum(
            1 for ef in (rec.extra_features or [])
            if "fireplace" in (ef.description or "").lower())
        pao_has_deck     = _pao_match("deck")
        pao_has_patio    = _pao_match("patio")
        pao_has_porch    = _pao_match("porch", "stoop")
        pao_has_pool     = _pao_match("pool")
        pao_has_fence    = _pao_match("fence")
        pao_has_woodstove = _pao_match("woodstove", "wood stove", "wood-burning stove")

        # Zillow amenities (may be empty if resoFacts was missing)
        am = uad.map_amenities(zillow) if z_ok else {
            "fireplace_count": "", "has_patio_deck": False, "has_pool": False,
            "has_fence": False, "has_porch": False, "has_woodstove": False,
        }

        # OR-merge: either source can tick the checkbox. County and Zillow
        # both serve as authoritative sources for these facts.
        merged_fireplace_count = ""
        try:
            zc = int(am.get("fireplace_count") or 0)
        except Exception:
            zc = 0
        max_fp = max(zc, pao_fireplace_count)
        if max_fp > 0:
            merged_fireplace_count = str(max_fp)

        merged_patio_deck = bool(am.get("has_patio_deck")) or pao_has_deck or pao_has_patio
        merged_pool       = bool(am.get("has_pool"))       or pao_has_pool
        merged_fence      = bool(am.get("has_fence"))      or pao_has_fence
        merged_porch      = bool(am.get("has_porch"))      or pao_has_porch
        merged_woodstove  = bool(am.get("has_woodstove"))  or pao_has_woodstove
        merged_fireplace  = max_fp > 0

        if merged_fireplace_count:
            _tf(fields, "AmenitiesFireplaceCount", merged_fireplace_count)     # CONFIRMED ✓
        _cb(fields, "AmenitiesFireplaceCheckBox",  merged_fireplace)            # CONFIRMED ✓
        _cb(fields, "AmenitiesPatioDeckCheckBox",  merged_patio_deck)           # CONFIRMED ✓
        _cb(fields, "AmenitiesPoolCheckBox",       merged_pool)                 # CONFIRMED ✓
        _cb(fields, "AmenitiesFenceYesCheckBox",   merged_fence)                # CONFIRMED ✓
        if z_ok and zillow.fencing:
            _tf(fields, "AmenitiesFenceDescription", ", ".join(zillow.fencing))  # CONFIRMED ✓
        _cb(fields, "AmenitiesPorchCheckBox",      merged_porch)                # CONFIRMED ✓
        _cb(fields, "AmenitiesWoodstoveCheckBox",  merged_woodstove)            # CONFIRMED ✓

        # Car Storage — CONFIRMED grouped checkbox + cars-count pattern
        if z_ok:
            g = uad.map_garage(zillow)
            garage_n  = g["garage_count"]   # "" or "0" or digit
            carport_n = g["carport_count"]
            dway_surf = g["driveway_surface"]
            dway_n    = g["driveway_count"]

            has_garage   = bool(garage_n)  and garage_n  != "0"
            has_carport  = bool(carport_n) and carport_n != "0"
            has_driveway = bool(dway_surf or dway_n)

            # "None" wins only when truly nothing is present
            none_state   = not (has_garage or has_carport or has_driveway)
            _cb(fields, "CarStorageNoneCheckBox",     none_state)  # CONFIRMED ✓

            _cb(fields, "CarStorageGarageCheckBox",   has_garage)  # CONFIRMED ✓
            if has_garage:
                _tf(fields, "CarStorageGarageCarsCount", garage_n) # CONFIRMED ✓

            _cb(fields, "CarStorageCarportCheckBox",  has_carport) # CONFIRMED ✓
            if has_carport:
                _tf(fields, "CarStorageCarportCarsCount", carport_n) # CONFIRMED ✓

            _cb(fields, "CarStorageDrivewayCheckBox", has_driveway) # CONFIRMED ✓
            if dway_n:
                _tf(fields, "CarStorageDrivewayCarsCount", dway_n)  # CONFIRMED ✓
            if dway_surf:
                _tf(fields, "CarStorageDrivewaySurface",   dway_surf) # CONFIRMED ✓

            _cb(fields, "CarStorageAttachedCheckBox", g["attached"])  # CONFIRMED ✓
            _cb(fields, "CarStorageDetachedCheckBox", g["detached"])  # CONFIRMED ✓
            _cb(fields, "CarStorageBuiltInCheckBox",  g["built_in"])  # CONFIRMED ✓

        # Additional features — PAO extra features get listed here
        if rec.extra_features:
            feat_text = "; ".join(f"{f.description} ({f.value})" for f in rec.extra_features)
            _tf(fields, "AdditionalFeaturesDescription", feat_text)

    # ── Improvements path when PAO has no building record ────────────── #
    elif z_ok:
        # No building from county — fall back to pure Zillow for basics
        if zillow.year_built:
            _tf(fields, "YearBuiltDescription", zillow.year_built)
            if zillow.year_built.isdigit():
                _tf(fields, "ActualAgeDescription",
                    str(datetime.now().year - int(zillow.year_built)))
        _tf(fields, "GrossLivingArea",   zillow.living_area)
        _tf(fields, "RoomCountBedrooms", zillow.bedrooms)
        _tf(fields, "RoomCountBathrooms", zillow.bathrooms)
        _tf(fields, "StoriesCount",      zillow.stories)
        _tf(fields, "DesignDescription",
            zillow.architectural_style or (zillow.home_type or "").replace("_", " ").title())

    # ── HOA — the 1004 doesn't have HOA fields (those are PUD-only). ─── #
    # HOA amount and frequency will be added to the DataSources audit note
    # so the appraiser can see them without a form-field home.
    # (If/when user needs the PUD addendum, we'd switch to
    #  PUDCommonElementsLeasedHOA* field IDs then.)

    # ── Offered-for-sale (prior 12 months) — CONFIRMED ───────────────── #
    # The 1004 only has the Yes/No checkboxes and a "DataSources" text
    # field — no separate offering price/date/status/days fields. Pack
    # all the listing-related Zillow info into CurrentPriorListingDataSources.
    listing_note_parts = []
    if z_ok and zillow.price_history:
        was_offered, offer_price, offer_date = uad.offered_in_last_12_months(
            zillow.price_history)
        if was_offered == "Yes":
            _cb(fields, "CurrentPriorListingYesCheckBox", True)
            _cb(fields, "CurrentPriorListingNoCheckBox",  False)
            if offer_price or offer_date:
                listing_note_parts.append(
                    f"Listed for sale {offer_date} at {offer_price}".strip())
        elif was_offered == "No":
            _cb(fields, "CurrentPriorListingYesCheckBox", False)
            _cb(fields, "CurrentPriorListingNoCheckBox",  True)

    # ── Current listing status — rolled into the same DataSources note ─ #
    if z_ok:
        if zillow.listing_status:
            listing_note_parts.append(f"Status: {zillow.listing_status}")
        if zillow.listing_price:
            listing_note_parts.append(f"List price: {zillow.listing_price}")
        if zillow.days_on_zillow:
            listing_note_parts.append(f"Days on Zillow: {zillow.days_on_zillow}")
    if listing_note_parts:
        _tf(fields, "CurrentPriorListingDataSources",   # CONFIRMED ✓
            " | ".join(listing_note_parts))

    # ── Prior Sale/Transfer — county first, Zillow fallback ──────────── #
    # Use the most recent sale by date — county sites don't all list
    # newest-first. Fall back to the first row when no date parses.
    dated_sales = [(uad.parse_sale_date(s.sale_date), s) for s in rec.sales_history]
    dated_sales = [(d, s) for d, s in dated_sales if d is not None]
    latest_sale = (max(dated_sales, key=lambda t: t[0])[1] if dated_sales
                   else (rec.sales_history[0] if rec.sales_history else None))
    prior_date  = latest_sale.sale_date  if latest_sale else ""
    prior_price = latest_sale.sale_price if latest_sale else ""
    if _is_blank(prior_date) and z_ok and zillow.last_sold_date:
        prior_date = zillow.last_sold_date
    if _is_blank(prior_price) and z_ok and zillow.last_sold_price:
        prior_price = zillow.last_sold_price
    _tf(fields, "TransferDate",        prior_date)
    _tf(fields, "TransferPriceAmount", _clean_dollar(prior_price))

    # Prior transfers within 3 years (subject) — the form asks this explicitly.
    # We can answer objectively from PAO's sales_history dates.
    # Only answer when at least one sale date actually parsed — otherwise an
    # unrecognized date format would silently tick "No".
    if dated_sales:
        now = datetime.now()
        within_3y = any((now - d).days <= 3 * 365 for d, _s in dated_sales)
        _cb(fields, "TransfersWithin3YearsYesCheckBox",  within_3y)   # CONFIRMED ✓
        _cb(fields, "TransfersWithin3YearsNoCheckBox",  not within_3y) # CONFIRMED ✓
    # else: no parseable sales data — leave both unchecked for appraiser to verify

    # ── Income Approach — CONFIRMED ──────────────────────────────────── #
    if z_ok and zillow.rent_zestimate:
        rent = _clean_dollar(zillow.rent_zestimate.replace("/mo", ""))
        _tf(fields, "EstimatedMonthlyMarketRentAmount", rent)    # CONFIRMED ✓

    # ── Audit trail: DataSources ─────────────────────────────────────── #
    # Catch-all for info that doesn't have a dedicated form field on the
    # 1004-0911: county assessed/taxable values, HOA dues, Zestimate, FEMA
    # summary, source URLs. Appraiser can glance at this field for context.
    notes = []
    # PAO tax-roll values (1004 has no dedicated fields for these).
    # Note: PAO parser returns these strings already formatted with "$",
    # so we pass them through verbatim — no extra "$" prefix.
    def _money(v: str) -> str:
        s = str(v or "").strip()
        return s if (s.startswith("$") or not s) else f"${s}"
    if v.assessed_value_certified:
        notes.append(f"PAO Assessed: {_money(v.assessed_value_certified)}")
    if v.taxable_value_certified:
        notes.append(f"PAO Taxable: {_money(v.taxable_value_certified)}")
    if z_ok:
        if zillow.zestimate:
            zn = f"Zestimate: {zillow.zestimate}"
            if zillow.zestimate_low and zillow.zestimate_high:
                zn += f" (range {zillow.zestimate_low}-{zillow.zestimate_high})"
            notes.append(zn)
        if zillow.rent_zestimate:
            notes.append(f"Rent Zestimate: {zillow.rent_zestimate}")
        if zillow.tax_annual_amount:
            yr = f" ({zillow.tax_year})" if zillow.tax_year else ""
            notes.append(f"Annual Taxes: {zillow.tax_annual_amount}{yr}")
        else:
            notes.append("⚠ Zillow tax data unavailable — enter R.E. Taxes manually")
        # HOA (no dedicated field on 1004 — goes in note)
        if zillow.hoa_fee:
            freq = uad.map_hoa_frequency(zillow.hoa_frequency)
            hoa_note = f"HOA: {zillow.hoa_fee}"
            if freq: hoa_note += f" {freq}"
            notes.append(hoa_note)
        if zillow.last_sold_price:
            if zillow.last_sold_date:
                notes.append(f"Last Sale: {zillow.last_sold_price} ({zillow.last_sold_date})")
            else:
                notes.append(f"Last Sale: {zillow.last_sold_price}")
        if zillow.zillow_url:
            notes.append(f"Zillow: {zillow.zillow_url}")
    if f_ok:
        fz = f"FEMA Zone {flood.flood_zone} (SFHA: {flood.flood_hazard_area})"
        if flood.fema_map_number:
            fz += f", Panel {flood.fema_map_number}"
        if flood.fema_map_date:
            fz += f" eff {flood.fema_map_date}"
        notes.append(fz)
    if notes:
        _tf(fields, "DataSources", " | ".join(notes))    # CONFIRMED ✓

    return root


def generate_rpti(rec: PropertyRecord, zillow=None, flood=None, county=None) -> bytes:
    """
    Build and return the .rpti file as bytes (a ZIP file in memory).
    zillow: optional ZillowData — fills county gaps, never overwrites.
    flood:  optional FloodData  — FEMA flood zone data.
    """
    report_xml_root = generate_report_xml(rec, zillow=zillow, flood=flood, county=county)

    raw = tostring(report_xml_root, encoding="unicode")
    dom = parseString(raw)
    xml_str = dom.toprettyxml(indent="  ", encoding=None)
    xml_str = xml_str.replace(
        '<?xml version="1.0" ?>',
        '<?xml version="1.0" encoding="utf-8"?>'
    )
    xml_bytes = xml_str.encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Report.xml", xml_bytes)
        zf.writestr("Pdf/.keep",    b"")
        zf.writestr("Images/.keep", b"")
        if rec.legal_description:
            legal_full = "\n".join(rec.legal_description)
            zf.writestr("Rtf/legal.rtf", _make_rtf(legal_full))
        else:
            zf.writestr("Rtf/.keep", b"")
    return buf.getvalue()


def save_rpti(rec: PropertyRecord, output_path: str,
              zillow=None, flood=None, county=None) -> str:
    """Save the .rpti file and return the path."""
    data = generate_rpti(rec, zillow=zillow, flood=flood, county=county)
    with open(output_path, "wb") as f:
        f.write(data)
    return output_path
