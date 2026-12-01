"""
Parser for Schneider Corp / qPublic "Beacon" property datasheets.

qPublic hosts ~30+ Florida counties (and many out of state). They all share the
same datasheet structure: the page is a stack of ``.module`` blocks, each with a
``.module-header .title`` label and a ``.module-content`` body. This parser maps
that structure into the normalized PropertyRecord, so every qPublic county can
reuse it — only the per-county endpoint IDs (AppID / LayerID / PageID) differ,
which live in the county adapter, not here.

Modules we read (titles are matched case-insensitively):
    Parcel Summary    -> ids, address, use code, tax district, acreage, legal
    Owner Information  -> owner name + mailing address (free text)
    Land Information   -> land rows
    Buildings          -> per-building characteristics (two tables per building)
    Valuation          -> multi-year value matrix (newest column wins)
    Yard Items         -> extra features

Worked reference sample: Clay County parcel 38-06-26-017620-000-00.
"""
from __future__ import annotations

import re
from datetime import datetime

from bs4 import BeautifulSoup, Tag

from ..models.property import (
    BuildingDetail, BuildingFeature, LandRecord,
    PropertyRecord, SaleRecord, ValueSummary,
)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def _module_content(soup: BeautifulSoup, title) -> Tag | None:
    """
    Return the .module-content body for the module whose title matches.
    ``title`` may be a single string or a list of acceptable aliases
    (qPublic county templates name the same module differently, e.g.
    "Parcel Summary" vs "Summary", "Buildings" vs "Building Information").
    """
    titles = [title] if isinstance(title, str) else list(title)
    targets = [t.lower() for t in titles]
    # Exact match first (in alias priority order).
    for tgt in targets:
        for hdr in soup.find_all(class_="title"):
            if _clean(hdr.get_text()).lower() == tgt:
                mc = hdr.find_next(class_="module-content")
                if mc:
                    return mc
    # Then loose contains-match (qPublic occasionally appends counts/years).
    for tgt in targets:
        for hdr in soup.find_all(class_="title"):
            if tgt in _clean(hdr.get_text()).lower():
                mc = hdr.find_next(class_="module-content")
                if mc:
                    return mc
    return None


def _kv_pairs(mc: Tag) -> dict[str, str]:
    """Two-column label/value tables -> dict. Used by Parcel Summary & Buildings."""
    out: dict[str, str] = {}
    if not mc:
        return out
    for tbl in mc.find_all("table"):
        for tr in tbl.find_all("tr"):
            cells = tr.find_all(["td", "th"])
            if len(cells) >= 2:
                k = _clean(cells[0].get_text())
                v = _clean(cells[1].get_text())
                if k:
                    out.setdefault(k, v)
    return out


def _norm_key(s: str) -> str:
    """Normalize a label for fuzzy matching: lowercase, strip non-alphanumerics."""
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _kv_get(pairs: dict[str, str], *aliases: str, default: str = "") -> str:
    """
    Look up a value by trying several label aliases against a kv-pairs dict.
    Matching is normalized (case/space/punctuation-insensitive), so
    'Year Built', 'Actual Year Built', and 'ActualYearBuilt' all resolve.
    Exact-ish alias match wins; falls back to substring match.
    """
    norm_pairs = {_norm_key(k): v for k, v in pairs.items()}
    # Exact normalized match in alias order.
    for a in aliases:
        na = _norm_key(a)
        if na in norm_pairs and norm_pairs[na] != "":
            return norm_pairs[na]
    # Substring match (alias contained in a key or vice-versa).
    for a in aliases:
        na = _norm_key(a)
        for k, v in norm_pairs.items():
            if v and (na in k or k in na):
                return v
    return default


def _split_use_code(raw: str) -> tuple[str, str]:
    """'COUNTY - IMP (8600)' -> ('8600', 'COUNTY - IMP'). Returns (code, desc)."""
    raw = _clean(raw)
    m = re.match(r"(.*?)\s*\((\d+)\)\s*$", raw)
    if m:
        return m.group(2), m.group(1).strip()
    # Or 'NNNN Description' style
    m = re.match(r"(\d+)\s+(.*)", raw)
    if m:
        return m.group(1), m.group(2).strip()
    return "", raw


def _parse_location(raw: str) -> tuple[str, str]:
    """
    'Location Address' value is one blob like
    '825 N ORANGE Ave Green Cove Springs 32043'. Split into
    (street, city_state_zip). We can't perfectly tokenize city vs street,
    so we keep the street as the leading run and city/zip as the trailing run.
    Strategy: trailing 5-digit zip anchors the split; everything from the last
    comma-free city run to the zip is city; the rest is street.
    Because qPublic doesn't comma-separate, we use a heuristic: zip = last
    5-digit group; the 1-3 capitalized words before it = city.
    """
    raw = _clean(raw)
    if not raw:
        return "", ""
    zm = re.search(r"\b(\d{5})(?:-\d{4})?\s*$", raw)
    if not zm:
        return raw, ""
    zip_code = zm.group(1)
    before = raw[:zm.start()].strip()
    # City = trailing run of word tokens that are not numeric and look like a place.
    # Heuristic: take last up-to-3 words as city (Green Cove Springs = 3 words).
    toks = before.split()
    # Walk from the end collecting alpha tokens for the city (cap at 3).
    city_toks: list[str] = []
    while toks and len(city_toks) < 3 and toks[-1].isalpha():
        city_toks.insert(0, toks.pop())
    city = " ".join(city_toks)
    street = " ".join(toks)
    csz = f"{city} FL {zip_code}".strip()
    return street, csz


def _extract_summary_address(mc: Tag, ps: dict[str, str]) -> tuple[str, str]:
    """
    Pull (site_street, site_city_state_zip) from the Summary module, handling
    the qPublic address layouts:
      (a) <br> inside the value cell: street<br>city zip  (St. Johns, Alachua)
      (b) street + a following blank-label row carrying 'CITY ZIP-'  (Levy)
      (c) single blob on one row  (Clay, Flagler)
    """
    street = ""
    city_zip = ""
    if mc:
        rows = []
        for tbl in mc.find_all("table"):
            rows.extend(tbl.find_all("tr"))
        for i, tr in enumerate(rows):
            cells = tr.find_all(["td", "th"])
            if len(cells) >= 2 and re.search(r"location\s*addr|situs|property\s*address"
                                             r"|site\s*(?:address|location)",
                                             _clean(cells[0].get_text()), re.I):
                # Format (a): split the value cell on <br> into lines.
                lines = _lines_from_cell(cells[1])
                if len(lines) >= 2:
                    street = lines[0]
                    city_zip = lines[-1]
                else:
                    street = _clean(cells[1].get_text(" "))
                    # Format (b): city/zip on the next blank-label row.
                    if i + 1 < len(rows):
                        nxt = [_clean(c.get_text()) for c in rows[i + 1].find_all(["td", "th"])]
                        if len(nxt) >= 2 and not nxt[0] and re.search(r"\d{5}", nxt[1]):
                            city_zip = nxt[1]
                break

    if street and not city_zip:
        # Sumter-style layouts carry City / Zip as separate Summary rows.
        cty = _kv_get(ps, "City")
        zp = _kv_get(ps, "Zip", "Zip Code")
        if cty or zp:
            city_zip = _clean(f"{cty} FL {zp}") if (cty and zp) else _clean(cty or zp)

    if street and city_zip:
        m = re.search(r"(.*?)\s*(\d{5})(?:-\d{0,4})?\s*$", city_zip)
        if m:
            city = m.group(1).strip().rstrip(",").strip()
            zipc = m.group(2)
            # City may already include ', FL' — don't double the state.
            sm = re.search(r"(.*?)[,\s]+([A-Z]{2})\s*$", city)
            if sm:
                return street, f"{sm.group(1).strip()}, {sm.group(2)} {zipc}".strip()
            return street, f"{city} FL {zipc}".strip()
        return street, city_zip

    # Format (c): single-blob value -> split via _split_mailing (handles
    # 'STREET CITY, ST ZIP' robustly), else _parse_location fallback.
    blob = _kv_get(ps, "Location Address", "Location Address(es)",
                   "Situs Address", "Property Address", "Physical Address",
                   "Location Addr", "Site Address", "Site Location")
    if blob:
        st, csz = _split_mailing(blob)
        if csz:
            return st, csz
        return _parse_location(blob)
    return (street, "")


def _mailing_lines(owner_mc: Tag) -> list[str]:
    """
    Return the mailing address as separate lines, splitting on <br>.
    Handles the Levy layout where the value cell is
    '12850 WHIDDON AVE<br>CEDAR KEY, FL 32625<br>'. Looks first for a row
    labeled 'Mailing Address', then for a span id containing 'Address'.
    """
    # 1) Row labeled "Mailing Address" -> its value cell.
    for tr in owner_mc.find_all("tr"):
        cells = tr.find_all(["td", "th"])
        if len(cells) >= 2 and re.search(r"mailing\s*address|mail\s*address",
                                         _clean(cells[0].get_text()), re.I):
            return _lines_from_cell(cells[1])
    # 2) A span whose id mentions an owner address block.
    span = owner_mc.find(id=lambda v: v and "address" in v.lower())
    if span:
        return _lines_from_cell(span)
    return []


def _lines_from_cell(cell: Tag) -> list[str]:
    for br in cell.find_all("br"):
        br.replace_with("\n")
    return [_clean(x) for x in cell.get_text("\n").split("\n") if _clean(x)]


def _split_mailing(blob: str) -> tuple[str, str]:
    """
    Split a one-line mailing address into (street, city_state_zip).
    '12850 WHIDDON AVE CEDAR KEY, FL 32625' -> ('12850 WHIDDON AVE', 'CEDAR KEY, FL 32625')
    Strategy: find 'ST ZIP' at the end; the city is the run of words immediately
    before the state (bounded by a comma if present), and the street is the rest.
    """
    blob = _clean(blob)
    if not blob:
        return "", ""

    # Locate the state + zip tail: 'FL 32625'.
    m = re.search(r"\b([A-Z]{2})\s+(\d{5}(?:-\d{4})?)\s*$", blob)
    if not m:
        return blob, ""
    state, zipc = m.group(1), m.group(2)
    # head = 'STREET... CITY' possibly ending in a comma (the comma separates
    # city from state in the source, so drop it).
    head = blob[:m.start()].rstrip().rstrip(",").rstrip()

    # City = trailing run of 1-3 word tokens; street = the remainder. A street
    # suffix (AVE/ST/RD...) marks the end of the street, so stop the city run
    # before pulling one in.
    STREET_TYPES = {"AVE", "ST", "RD", "DR", "LN", "BLVD", "CT", "WAY", "PL",
                    "TER", "CIR", "HWY", "PKWY", "TRL", "LOOP", "PT", "RUN",
                    "PASS", "ROW", "WALK", "PATH", "PIKE", "BND", "XING"}
    toks = head.split()
    city_toks: list[str] = []
    while toks and len(city_toks) < 3:
        t = toks[-1]
        if not t.replace("-", "").replace(".", "").isalpha():
            break
        if t.upper().rstrip(".") in STREET_TYPES:
            break
        city_toks.insert(0, toks.pop())
    city = " ".join(city_toks)
    street = " ".join(toks)
    csz = f"{city}, {state} {zipc}".strip()
    return street, csz


def _money_first_col(mc: Tag, *label_aliases: str) -> str:
    """
    Valuation matrix: rows are [symbol, label, value1, value2, ...]. Return the
    first value column (newest) for the row whose label matches any alias.
    Matching is normalized (case/space/punctuation-insensitive), so
    'Just Market Value' matches 'Just (Market) Value', and 'Land Value' matches
    'Market Land Value'. Aliases are tried in order; first hit wins.
    """
    if not mc:
        return ""
    norm_aliases = [_norm_key(a) for a in label_aliases]
    # Collect all (normalized_label -> first_value) rows once.
    rows: list[tuple[str, str]] = []
    for tbl in mc.find_all("table"):
        for tr in tbl.find_all("tr"):
            cells = [_clean(c.get_text()) for c in tr.find_all(["td", "th"])]
            if not cells:
                continue
            label = ""
            value_cells: list[str] = []
            for i, c in enumerate(cells):
                if c in ("+", "-", "="):
                    continue
                if not label:
                    label = c
                    value_cells = cells[i + 1:]
                    break
            if not label:
                continue
            val = ""
            for v in value_cells:
                if re.search(r"[\d(]", v):
                    val = v
                    break
            rows.append((_norm_key(label), val))
    # Exact normalized alias match first.
    for na in norm_aliases:
        for lab, val in rows:
            if lab == na and val:
                return val
    # Then substring match.
    for na in norm_aliases:
        for lab, val in rows:
            if val and (na in lab or lab in na):
                return val
    return ""


def parse_qpublic_datasheet(html: str, source_url: str = "") -> PropertyRecord:
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "noscript"]):
        t.decompose()

    # ── Parcel Summary ───────────────────────────────────────────────── #
    summary_mc = _module_content(soup, ["Parcel Summary", "Summary"])
    ps = _kv_pairs(summary_mc)
    re_number = _kv_get(ps, "Parcel ID", "ParcelID", "Parcel Number", "PIN")
    use_raw = _kv_get(ps, "Property Use Code", "LandUse", "Land Use", "Property Use",
                      "Property Usage", "Use Code", "DOR Code")
    use_code, use_desc = _split_use_code(use_raw)
    tax_district = _kv_get(ps, "Tax District", "Taxing District", "Tax Area",
                           "Millage Group", "Tax Jurisdiction")
    acreage = _kv_get(ps, "Acreage", "Acres", "Total Acres")
    subdivision = _kv_get(ps, "SubdivisionName", "Subdivision Name", "Subdivision")
    if subdivision.upper() in ("N/A", "NA", "NONE"):
        subdivision = ""

    # Address: two formats seen across qPublic counties —
    #   (a) Clay: single blob 'STREET City Zip' on the Location Address row
    #   (b) Levy: street on the labeled row, 'City Zip-' on a following blank row
    site_address, site_csz = _extract_summary_address(summary_mc, ps)

    # Legal / brief tax description — strip trailing parenthetical disclaimer.
    legal_raw = _kv_get(ps, "Brief Tax Description*", "Brief Tax Description",
                        "Legal Description*", "Legal Description", "Brief Legal",
                        "Brief Description")
    legal_raw = re.sub(r"\(Note:.*?\)\s*$", "", legal_raw).strip()
    legal_lines = [legal_raw] if legal_raw else []

    # ── Owner Information ─────────────────────────────────────────────── #
    owner_name = ""
    mailing_addr = ""
    mailing_csz = ""
    owner_mc = _module_content(soup, ["Owner Information", "Owners", "Owner",
                                      "Owner(s)", "Mailing Address"])
    if owner_mc:
        # Format 0 (Flagler): div-block layout with labeled spans —
        # ...PrimaryOwnerName...lblSearch = name, ...PrimaryOwnerAddress... = the
        # mailing block (may include a co-owner line before the street).
        name_span = owner_mc.find(
            id=lambda v: v and "ownername" in v.lower() and "title" not in v.lower())
        if name_span:
            owner_name = _clean(name_span.get_text())
        addr_span = owner_mc.find(
            id=lambda v: v and "owneraddress" in v.lower() and "title" not in v.lower())
        if addr_span:
            alines = _lines_from_cell(addr_span)
            # The last line is city/state/zip; the line above it is the street;
            # anything before that (e.g. '& Joni H&W') is co-owner text — fold
            # it into the owner name rather than the mailing street.
            if alines:
                if re.search(r"\d{5}", alines[-1]):
                    mailing_csz = alines[-1]
                    rest = alines[:-1]
                else:
                    rest = alines
                if rest:
                    mailing_addr = rest[-1]
                    extra = [x for x in rest[:-1] if x]
                    if extra and owner_name:
                        owner_name = owner_name + " " + " ".join(extra)

        # Format 1 (Levy): a two-column table with Owner Name / Mailing Address.
        if not owner_name or not mailing_addr:
            op = _kv_pairs(owner_mc)
            if not owner_name:
                owner_name = _kv_get(op, "Owner Name", "Owner", "Name", "Current Owner")
            if not mailing_addr:
                mail_lines = _mailing_lines(owner_mc)
                if mail_lines:
                    mailing_addr = mail_lines[0]
                    if len(mail_lines) >= 2:
                        mailing_csz = mailing_csz or mail_lines[-1]
                    elif "," in mailing_addr:
                        mailing_addr, mailing_csz = _split_mailing(mailing_addr)

        # Format 2 (Clay): stable id-suffix spans for the mailing block.
        if not owner_name:
            name_link = owner_mc.find(id=lambda v: v and v.endswith("lnkSearch"))
            owner_name = _clean(name_link.get_text()) if name_link else ""
        if not mailing_addr:
            def _by_id_suffix(suffix: str) -> str:
                el = owner_mc.find(id=lambda v: v and v.endswith(suffix))
                return _clean(el.get_text()) if el else ""
            a1 = _by_id_suffix("lblAddress1")
            a2 = _by_id_suffix("lblAddress2")
            mailing_addr = " ".join(p for p in (a1, a2) if p)
            mailing_csz = mailing_csz or _by_id_suffix("lblCityStateZip")

        # Format 2.5 (Taylor): lstOwners table with labeled-suffix spans —
        # ...lblOwnerFirstName... = name, ...sprAddress1/2... = street / city-zip.
        if not owner_name:
            fn = owner_mc.find(id=lambda v: v and "lblownerfirstname" in v.lower())
            if fn:
                owner_name = _clean(fn.get_text())
        if not mailing_csz:
            a2 = owner_mc.find(id=lambda v: v and "spraddress2" in v.lower())
            if a2:
                mailing_csz = _clean(a2.get_text())
                if not mailing_addr:
                    a1 = owner_mc.find(id=lambda v: v and "spraddress1" in v.lower())
                    if a1:
                        mailing_addr = _clean(a1.get_text())

        # Format 3 (fallback): split the module text on <br>.
        if not owner_name or not mailing_addr:
            for br in owner_mc.find_all("br"):
                br.replace_with("\n")
            lines = [_clean(x) for x in owner_mc.get_text("\n").split("\n") if _clean(x)]
            if not owner_name and lines:
                owner_name = lines[0]
            if not mailing_addr and len(lines) >= 2:
                mailing_addr = lines[1]
            if not mailing_csz and len(lines) >= 3:
                mailing_csz = lines[-1]

    # ── Land Information ─────────────────────────────────────────────── #
    land_records: list[LandRecord] = []
    land_mc = _module_content(soup, ["Land Information", "Land Line", "Land"])
    if land_mc:
        for tbl in land_mc.find_all("table"):
            rows = [[_clean(c.get_text()) for c in tr.find_all(["td", "th"])]
                    for tr in tbl.find_all("tr")]
            rows = [r for r in rows if any(r)]
            if len(rows) >= 2:
                hdr = rows[0]
                for r in rows[1:]:
                    g = dict(zip(hdr, r))
                    gg = {_norm_key(k): v for k, v in g.items()}
                    def pick(*names, default=""):
                        for n in names:
                            nn = _norm_key(n)
                            if nn in gg and gg[nn]:
                                return gg[nn]
                        return default
                    land_records.append(LandRecord(
                        line=str(len(land_records) + 1),
                        code="",
                        use_description=pick("Land Use", "Use Description", "Use"),
                        zoning=pick("Zoning"),
                        front=pick("Frontage", "Front"),
                        depth=pick("Depth"),
                        category=pick("Land Type", "Category", "Class"),
                        land_units=pick("Number of Units", "Total Land Units",
                                        "Units", "Land Units"),
                        land_type=pick("Unit Type", "Type"),
                        land_value=pick("Land Value", "Value")))

    # ── Buildings ────────────────────────────────────────────────────── #
    # Each building spans two adjacent kv-tables. We walk all tables in the
    # Buildings module and start a new building whenever we hit a "Building" key.
    buildings: list[BuildingDetail] = []
    bld_mc = _module_content(soup, ["Buildings", "Building Information", "Building"])
    if bld_mc:
        merged: dict[str, str] = {}
        bld_num = 0

        def _flush():
            nonlocal merged, bld_num
            if not merged:
                return
            stories = _clean(_kv_get(merged, "Stories", "Number of Stories"))
            m = re.match(r"([\d.]+)", stories)
            stories_num = m.group(1) if m else stories
            # Baths: single 'Baths' field (Levy), Full/Half pair (Clay), or
            # 'Bathrooms' + 'Half Bathrooms' (Gadsden) — combine when a half
            # count accompanies the base count. The half lookup must be an
            # EXACT normalized match: substring matching would let 'Half Baths'
            # capture the plain 'Baths' value.
            _nm = {_norm_key(k): v for k, v in merged.items()}
            half = _nm.get("halfbathrooms") or _nm.get("halfbaths") or ""
            base = _kv_get(merged, "Baths", "Bathrooms", "Total Baths",
                           "Full Bathrooms", "Full Baths")
            baths = _combine_baths(base, half) if half else base
            heat_type = _kv_get(merged, "Heating Type", "Heat Type", "Heat")
            buildings.append(BuildingDetail(
                building_number=bld_num,
                site_address="",
                building_type=_kv_get(merged, "Building Type", "Use", "Type",
                                      "Improvement Type"),
                year_built=_kv_get(merged, "Year Built", "Actual Year Built",
                                   "Yr Built"),
                building_value="",
                stories=stories_num,
                bedrooms=_kv_get(merged, "Bedrooms", "Beds", "Bed Rooms"),
                baths=baths,
                gross_area=_kv_get(merged, "Gross Sq Ft", "Actual Area",
                                   "Gross Area", "Total Area"),
                heated_area=_kv_get(merged, "Finished Sq Ft", "Conditioned Area",
                                    "Heated Area", "Living Area",
                                    "Base (Heated/Cooled) Area", "Finished Area"),
                effective_area="",
                exterior_wall=_kv_get(merged, "Exterior Walls", "Exterior Wall",
                                      "Ext Wall"),
                roof_structure=_kv_get(merged, "Roof Type", "Roof Structure",
                                       "Roof Framing"),
                roofing_cover=_kv_get(merged, "Roof Coverage", "Roof Cover",
                                      "Roof Covering", "Roofing", "Roof Material"),
                interior_wall=_kv_get(merged, "Interior Walls", "Interior Wall",
                                      "Int Wall"),
                flooring=_kv_get(merged, "Flooring Type", "Floor Cover",
                                 "Flooring"),
                heating_fuel=_kv_get(merged, "Heat", "Heating Fuel", "Fuel"),
                heating_type=heat_type,
                air_conditioning=_kv_get(merged, "Air Conditioning", "AC",
                                         "Cooling Type", "HVAC", "HC&V",
                                         default=heat_type)))
            merged = {}

        for tbl in bld_mc.find_all("table"):
            # Skip sub-area breakdown tables: they have a header row with 2+
            # data columns (e.g. Description / Conditioned Area / Actual Area)
            # rather than label/value pairs. Detect 3+ column data rows.
            sample_rows = [tr.find_all(["td", "th"]) for tr in tbl.find_all("tr")]
            max_cols = max((len(r) for r in sample_rows), default=0)
            if max_cols >= 3:
                continue
            pairs = {}
            for tr in tbl.find_all("tr"):
                cells = tr.find_all(["td", "th"])
                if len(cells) >= 2:
                    k = _clean(cells[0].get_text())
                    v = _clean(cells[1].get_text())
                    if k:
                        pairs[k] = v
            trig = next((v for k, v in pairs.items()
                         if _norm_key(k) in ("building", "buildingid",
                                             "buildingnumber", "card", "buildingno")), "")
            if trig and trig.isdigit():
                _flush()
                bld_num = int(trig)
            merged.update(pairs)
        _flush()

    # ── Valuation (newest column) ────────────────────────────────────── #
    val_mc = _module_content(soup, ["Valuation", "Value Summary", "Values"])
    vs = ValueSummary(
        total_building_value_certified=_money_first_col(
            val_mc, "Building Value", "Improvement Value"),
        total_building_value_progress="",
        extra_feature_value_certified=_money_first_col(
            val_mc, "Extra Features Value", "Extra Feature Value", "XF Value"),
        extra_feature_value_progress="",
        land_value_market_certified=_money_first_col(
            val_mc, "Market Land Value", "Land Value", "Land Market Value"),
        land_value_market_progress="",
        just_value_certified=_money_first_col(
            val_mc, "Just (Market) Value", "Just Market Value", "Just Value",
            "Market Value"),
        just_value_progress="",
        assessed_value_certified=_money_first_col(
            val_mc, "Total Assessed Value", "Assessed Value"),
        assessed_value_progress="",
        taxable_value_certified=_money_first_col(
            val_mc, "Taxable Value", "County Taxable Value"),
    )

    # ── Extra Features / Yard Items ──────────────────────────────────── #
    features: list[BuildingFeature] = []
    yard_mc = _module_content(soup, ["Yard Items", "Extra Features", "Extra Feature", "Yard Item"])
    if yard_mc:
        for tbl in yard_mc.find_all("table"):
            rows = [[_clean(c.get_text()) for c in tr.find_all(["td", "th"])]
                    for tr in tbl.find_all("tr")]
            rows = [r for r in rows if any(r)]
            if len(rows) >= 2:
                hdr = rows[0]
                for r in rows[1:]:
                    g = dict(zip(hdr, r))
                    gg = {_norm_key(k): v for k, v in g.items()}
                    def pick(*names, default=""):
                        for n in names:
                            nn = _norm_key(n)
                            if nn in gg and gg[nn]:
                                return gg[nn]
                        return default
                    code = pick("Description", "Code Description", "Code")
                    features.append(BuildingFeature(
                        line=str(len(features) + 1),
                        feature_code=code,
                        description=pick("Full Description", "Description",
                                         "Code Description", default=code),
                        building=pick("BLD", "Building"),
                        length=pick("Length"), width=pick("Width"),
                        total_units=pick("Units", "Quantity", "Total Units"),
                        value=pick("Value")))

    # ── Sales History ────────────────────────────────────────────────── #
    sales: list[SaleRecord] = []
    sales_mc = _module_content(soup, ["Sales", "Sales History", "Sale History"])
    if sales_mc:
        for tbl in sales_mc.find_all("table"):
            rows = [[_clean(c.get_text()) for c in tr.find_all(["td", "th"])]
                    for tr in tbl.find_all("tr")]
            rows = [r for r in rows if any(r)]
            if len(rows) >= 2:
                hdr = rows[0]
                for r in rows[1:]:
                    g = dict(zip(hdr, r))
                    gg = {_norm_key(k): v for k, v in g.items()}
                    def pick(*names, default=""):
                        for n in names:
                            nn = _norm_key(n)
                            if nn in gg and gg[nn]:
                                return gg[nn]
                        return default
                    # Book/Page may be combined or split into separate columns.
                    bp = pick("Book/Page", "Deed Book/Page", "OR Book/Page")
                    if not bp:
                        bk = re.sub(r"\s*opens in a new tab", "", pick("Book"))
                        pg = re.sub(r"\s*opens in a new tab", "", pick("Page"))
                        bp = f"{bk}/{pg}".strip("/") if (bk or pg) else ""
                    sales.append(SaleRecord(
                        book_page=bp,
                        sale_date=pick("Sale Date", "Date"),
                        sale_price=pick("Sale Price", "Price", "Amount"),
                        deed_type=pick("Deed Type", "Instrument Type", "Instrument",
                                       "Type"),
                        qualified=pick("Qualification", "Qualified", "Qual"),
                        vacant_improved=pick("Vacant/Improved", "V/I", "Improved")))

    return PropertyRecord(
        re_number=re_number, owner_name=owner_name,
        mailing_address=mailing_addr, mailing_city_state_zip=mailing_csz,
        site_address=site_address, site_city_state_zip=site_csz,
        tax_district=tax_district, property_use_code=use_code,
        property_use_desc=use_desc, num_buildings=str(len(buildings)),
        subdivision_code="", subdivision_name=subdivision,
        total_area=acreage, legal_description=legal_lines,
        official_record_book_page="", tile_number="",
        values=vs, sales_history=sales, extra_features=features,
        land_records=land_records, buildings=buildings,
        source_url=source_url, fetch_timestamp=datetime.now().isoformat())


def _combine_baths(full: str, half: str) -> str:
    """Render bath count like Duval ('2.1' = 2 full, 1 half) when both present."""
    full = _clean(full)
    half = _clean(half)
    if full and half and half != "0":
        return f"{full}.{half}"
    return full or ""
