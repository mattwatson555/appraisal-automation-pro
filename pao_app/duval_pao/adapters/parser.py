"""
Parser for Duval County PAO detail pages.
Handles: https://paopropertysearch.coj.net/Basic/Detail.aspx?RE=XXXXXXXXXX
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
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def _find_heading(soup, tag_names, pattern):
    """
    Robust heading finder — uses get_text() instead of string= parameter.
    string= only works when the tag has NO child elements; real PAO pages
    have anchor tags inside headings which breaks string= matching.
    """
    for tag_name in (tag_names if isinstance(tag_names, list) else [tag_names]):
        for tag in soup.find_all(tag_name):
            if re.search(pattern, tag.get_text(strip=True), re.I):
                return tag
    return None


def _table_to_dict(table: Tag) -> dict[str, str]:
    result = {}
    for row in table.find_all("tr"):
        cells = row.find_all(["td", "th"])
        if len(cells) >= 2:
            key = _clean(cells[0].get_text())
            val = _clean(cells[1].get_text())
            if key:
                result[key] = val
    return result


def _table_to_rows(table: Tag) -> list[list[str]]:
    rows = []
    for tr in table.find_all("tr"):
        cells = [_clean(td.get_text()) for td in tr.find_all(["td", "th"])]
        if any(cells):
            rows.append(cells)
    return rows


def parse_detail_page(html: str, source_url: str = "") -> PropertyRecord:
    soup = BeautifulSoup(html, "html.parser")

    # ── Owner & mailing address ──────────────────────────────────────── #
    owner_name = ""
    mailing_addr = ""
    mailing_csz = ""

    for h2 in soup.find_all("h2"):
        text = _clean(h2.get_text())
        if text and "Data Correction" not in text and len(text) > 3:
            # Strip any trailing "Data Correction" text
            owner_name = re.sub(r"\s*Data Correction.*", "", text).strip()
            break

    owner_h2 = soup.find("h2")
    if owner_h2:
        ol = owner_h2.find_next("ol")
        if ol:
            items = [_clean(li.get_text()) for li in ol.find_all("li")]
            if len(items) >= 1:
                mailing_addr = items[0]
            if len(items) >= 2:
                mailing_csz = items[-1]

    # ── Primary site address ─────────────────────────────────────────── #
    site_address = ""
    site_csz = ""
    site_h3 = _find_heading(soup, ["h3", "h4"], r"Primary Site Address")
    if site_h3:
        ol = site_h3.find_next("ol")
        if ol:
            items = [_clean(li.get_text()) for li in ol.find_all("li")]
            if items:
                # Strip trailing "Unit" or "Unit " left by PAO when unit is empty
                site_address = re.sub(r"\s+Unit\s*$", "", items[0], flags=re.I).strip()
            if len(items) >= 2:
                site_csz = items[-1]

    # ── Official Record & Tile ───────────────────────────────────────── #
    official_record = ""
    tile_number = ""
    for h2 in soup.find_all("h2"):
        txt = _clean(h2.get_text())
        if "Official Record" in txt:
            official_record = re.sub(r"Official Record Book/Page\s*", "", txt).strip()
        if re.match(r"Tile\s*#", txt):
            tile_number = re.sub(r"Tile\s*#\s*", "", txt).strip()

    # ── Property Detail table ────────────────────────────────────────── #
    re_number = ""
    tax_district = ""
    property_use_code = ""
    property_use_desc = ""
    num_buildings = ""
    subdivision_code = ""
    subdivision_name = ""
    total_area = ""

    # Try heading-based lookup first
    detail_h = _find_heading(soup, ["h3", "h4", "h2"], r"Property Detail")
    if detail_h:
        tbl = detail_h.find_next("table")
        if tbl:
            d = _table_to_dict(tbl)
            re_number = d.get("RE #", "")
            tax_district = d.get("Tax District", "")
            use_raw = d.get("Property Use", "")
            m = re.match(r"(\d+)\s+(.*)", use_raw)
            if m:
                property_use_code = m.group(1)
                property_use_desc = m.group(2)
            else:
                property_use_desc = use_raw
            num_buildings = d.get("# of Buildings", "")
            sub_raw = d.get("Subdivision", "")
            m2 = re.match(r"(\d+)\s+(.*)", sub_raw)
            if m2:
                subdivision_code = m2.group(1)
                subdivision_name = m2.group(2)
            else:
                subdivision_name = sub_raw
            total_area = d.get("Total Area", "")

    # Fallback: scan ALL tables for RE # key
    if not re_number:
        for tbl in soup.find_all("table"):
            d = _table_to_dict(tbl)
            if "RE #" in d:
                re_number = d.get("RE #", "")
                tax_district = tax_district or d.get("Tax District", "")
                if not property_use_desc:
                    use_raw = d.get("Property Use", "")
                    m = re.match(r"(\d+)\s+(.*)", use_raw)
                    if m:
                        property_use_code, property_use_desc = m.group(1), m.group(2)
                num_buildings = num_buildings or d.get("# of Buildings", "")
                if not subdivision_name:
                    sub_raw = d.get("Subdivision", "")
                    m2 = re.match(r"(\d+)\s+(.*)", sub_raw)
                    if m2:
                        subdivision_code, subdivision_name = m2.group(1), m2.group(2)
                total_area = total_area or d.get("Total Area", "")
                break

    # ── Value Summary ────────────────────────────────────────────────── #
    vs = ValueSummary(
        total_building_value_certified="", total_building_value_progress="",
        extra_feature_value_certified="", extra_feature_value_progress="",
        land_value_market_certified="",   land_value_market_progress="",
        just_value_certified="",          just_value_progress="",
        assessed_value_certified="",      assessed_value_progress="",
        taxable_value_certified="",
    )

    vs_h = _find_heading(soup, ["h3", "h4", "h2"], r"Value Summary")
    if vs_h:
        tbl = vs_h.find_next("table")
        if tbl:
            rows = _table_to_rows(tbl)
            for row in rows[1:]:
                if len(row) < 2:
                    continue
                label, cert = row[0], row[1]
                prog = row[2] if len(row) > 2 else ""
                if "Total Building" in label:
                    vs.total_building_value_certified = cert
                    vs.total_building_value_progress = prog
                elif "Extra Feature" in label:
                    vs.extra_feature_value_certified = cert
                    vs.extra_feature_value_progress = prog
                elif "Land Value (Market)" in label:
                    vs.land_value_market_certified = cert
                    vs.land_value_market_progress = prog
                elif "Just" in label and "Market" in label:
                    vs.just_value_certified = cert
                    vs.just_value_progress = prog
                elif "Assessed Value" in label:
                    vs.assessed_value_certified = cert
                    vs.assessed_value_progress = prog
                elif "Taxable Value" in label:
                    vs.taxable_value_certified = cert

    # Fallback: scan all tables for value keywords
    if not vs.just_value_certified:
        for tbl in soup.find_all("table"):
            rows = _table_to_rows(tbl)
            for row in rows:
                if not row: continue
                label = row[0] if row else ""
                cert  = row[1] if len(row) > 1 else ""
                prog  = row[2] if len(row) > 2 else ""
                if re.search(r"Just.*Market|Market.*Value", label, re.I):
                    vs.just_value_certified = vs.just_value_certified or cert
                    vs.just_value_progress  = vs.just_value_progress  or prog
                elif "Assessed Value" in label:
                    vs.assessed_value_certified = vs.assessed_value_certified or cert
                elif "Taxable Value" in label:
                    vs.taxable_value_certified  = vs.taxable_value_certified  or cert
                elif "Total Building" in label:
                    vs.total_building_value_certified = vs.total_building_value_certified or cert
                elif "Land Value (Market)" in label:
                    vs.land_value_market_certified    = vs.land_value_market_certified    or cert

    # ── Sales History ────────────────────────────────────────────────── #
    sales: list[SaleRecord] = []
    sales_h = _find_heading(soup, ["h2", "h3"], r"Sales History")
    if sales_h:
        tbl = sales_h.find_next("table")
        if tbl:
            for row in _table_to_rows(tbl)[1:]:
                if len(row) >= 6:
                    sales.append(SaleRecord(
                        book_page=row[0], sale_date=row[1], sale_price=row[2],
                        deed_type=row[3], qualified=row[4], vacant_improved=row[5]))

    # ── Extra Features ───────────────────────────────────────────────── #
    features: list[BuildingFeature] = []
    ef_h = _find_heading(soup, ["h2", "h3"], r"Extra Features")
    if ef_h:
        tbl = ef_h.find_next("table")
        if tbl:
            for row in _table_to_rows(tbl)[1:]:
                if len(row) >= 7:
                    features.append(BuildingFeature(
                        line=row[0], feature_code=row[1], description=row[2],
                        building=row[3], length=row[4], width=row[5],
                        total_units=row[6], value=row[7] if len(row) > 7 else ""))

    # ── Land & Legal ─────────────────────────────────────────────────── #
    land_records: list[LandRecord] = []
    legal_lines: list[str] = []

    land_h = _find_heading(soup, ["h2", "h3"], r"Land.*Legal|Land\s*&")
    if land_h:
        land_h3 = None
        for tag in land_h.find_all_next(["h3", "h4"]):
            if re.search(r"^Land$", tag.get_text(strip=True), re.I):
                land_h3 = tag
                break
        if land_h3:
            tbl = land_h3.find_next("table")
            if tbl:
                for row in _table_to_rows(tbl)[1:]:
                    if len(row) >= 9:
                        land_records.append(LandRecord(
                            line=row[0], code=row[1], use_description=row[2],
                            zoning=row[3], front=row[4], depth=row[5],
                            category=row[6], land_units=row[7],
                            land_type=row[8], land_value=row[9] if len(row) > 9 else ""))

        # Use find_all_next to search all subsequent elements after land_h
        legal_h3 = None
        for tag in land_h.find_all_next(["h3", "h4"]):
            if re.search(r"^Legal$", tag.get_text(strip=True), re.I):
                legal_h3 = tag
                break
        if legal_h3:
            tbl = legal_h3.find_next("table")
            if tbl:
                for row in _table_to_rows(tbl)[1:]:
                    if len(row) >= 2 and row[1]:
                        legal_lines.append(row[1])

    # ── Buildings ────────────────────────────────────────────────────── #
    buildings: list[BuildingDetail] = []
    buildings_h = _find_heading(soup, ["h2"], r"^Buildings")
    if buildings_h:
        for bldg_h3 in buildings_h.find_all_next(["h3"]):
            m = re.match(r"Building\s+(\d+)$", _clean(bldg_h3.get_text()), re.I)
            if not m:
                continue
            bldg_num = int(m.group(1))

            bsite_h4 = _find_heading(bldg_h3.find_next(), ["h4"], r"Building.*Site Address")
            bsite_addr = ""
            if bsite_h4:
                ol = bsite_h4.find_next("ol")
                if ol:
                    bsite_addr = " ".join(_clean(li.get_text()) for li in ol.find_all("li"))

            btype = year_built = bvalue = ""
            tbl1 = bldg_h3.find_next("table")
            if tbl1:
                d = _table_to_dict(tbl1)
                btype = d.get("Building Type", "")
                year_built = d.get("Year Built", "")
                bvalue = d.get("Building Value", "")

            gross_area = heated_area = eff_area = ""
            for tbl in bldg_h3.find_all_next("table"):
                headers = [_clean(th.get_text()) for th in tbl.find_all("th")]
                if "Gross Area" in headers:
                    for row in _table_to_rows(tbl):
                        if row and row[0].lower() == "total":
                            gross_area  = row[1] if len(row) > 1 else ""
                            heated_area = row[2] if len(row) > 2 else ""
                            eff_area    = row[3] if len(row) > 3 else ""
                    break

            elem = {}
            chars = {}
            for tbl in bldg_h3.find_all_next("table"):
                headers = [_clean(th.get_text()) for th in tbl.find_all("th")]
                if "Element" in headers and "Detail" in headers:
                    for row in _table_to_rows(tbl)[1:]:
                        if len(row) >= 3:
                            key, code, detail = row[0], row[1], row[2]
                            if code.strip():
                                elem.setdefault(key, detail)
                            else:
                                chars[key] = detail
                    break

            # Some PAO records put Stories/Bedrooms/Baths in the "chars"
            # (no-code) rows, others put them in "elem" (coded) rows under
            # the same key name. Check both, prefer chars, and strip any
            # leading code if we had to fall back to elem.
            def _pick_count(label: str) -> str:
                v = chars.get(label, "") or elem.get(label, "")
                # elem values look like "2 Bed" or "1 Story" — keep just the number
                m = re.match(r"^\s*([\d.]+)", v)
                return m.group(1) if m else v

            buildings.append(BuildingDetail(
                building_number=bldg_num, site_address=bsite_addr,
                building_type=btype, year_built=year_built, building_value=bvalue,
                stories=_pick_count("Stories"),
                bedrooms=_pick_count("Bedrooms"),
                baths=_pick_count("Baths"),
                gross_area=gross_area,
                heated_area=heated_area, effective_area=eff_area,
                exterior_wall=elem.get("Exterior Wall", ""),
                roof_structure=elem.get("Roof Struct", ""),
                roofing_cover=elem.get("Roofing Cover", ""),
                interior_wall=elem.get("Interior Wall", ""),
                flooring=elem.get("Int Flooring", ""),
                heating_fuel=elem.get("Heating Fuel", ""),
                heating_type=elem.get("Heating Type", ""),
                air_conditioning=elem.get("Air Cond", "")))

    return PropertyRecord(
        re_number=re_number, owner_name=owner_name,
        mailing_address=mailing_addr, mailing_city_state_zip=mailing_csz,
        site_address=site_address, site_city_state_zip=site_csz,
        tax_district=tax_district, property_use_code=property_use_code,
        property_use_desc=property_use_desc, num_buildings=num_buildings,
        subdivision_code=subdivision_code, subdivision_name=subdivision_name,
        total_area=total_area, legal_description=legal_lines,
        official_record_book_page=official_record, tile_number=tile_number,
        values=vs, sales_history=sales, extra_features=features,
        land_records=land_records, buildings=buildings,
        source_url=source_url, fetch_timestamp=datetime.now().isoformat())
