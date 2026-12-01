"""
Tyler iasWorld / Akanda "Datalet" parser
========================================
Parses the record Summary page (mode=profileall — also the default
Datalet.aspx view) of Tyler Technologies' iasWorld public-access sites
(`/_web/search/commonsearch.aspx` + `/_web/datalets/Datalet.aspx`).
First county: Citrus (citruspa.org).

Markup is class-driven and stable across Tyler deployments:
  td.DataletHeaderTop      "Altkey: 1121493"
  td.DataletHeaderBottom   [Parcel ID: ..., OWNER, "STREET , CITY, ZIP"]
  section tables           label rows: td.DataletSideHeading + td.DataletData
                           grids: header row of td.DataletTopHeading
Key tables (located by id or by content, since the main profile table's id
is county-branded):
  profile        (has "PC Code")        Mailing Address     All Owners
  Value History and Tax Amount          Sales               Land & Agricultural
  Residential (repeats per building)    Miscellaneous Improvements
Residential carries PAO bedrooms/baths: "Bedrooms/Full Baths/Half Baths" =
"2/1/" -> beds 2, baths 1 (+0.5 per half bath).
"""
from __future__ import annotations

import re
from datetime import datetime

from bs4 import BeautifulSoup

from ..models.property import (
    BuildingDetail,
    BuildingFeature,
    LandRecord,
    PropertyRecord,
    SaleRecord,
    ValueSummary,
)


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\u00a0", " ")).strip()


def _after_dash(s: str) -> str:
    """'18 - METAL SIDING WD FRAME' -> 'METAL SIDING WD FRAME'."""
    s = _clean(s)
    m = re.match(r"^[\w./]+\s*-\s*(.+)$", s)
    return m.group(1).strip() if m else s


def _side_pairs(tbl) -> dict[str, str]:
    out: dict[str, str] = {}
    for tr in tbl.find_all("tr"):
        sh = tr.find("td", class_="DataletSideHeading")
        dd = tr.find("td", class_="DataletData")
        if sh is None or dd is None:
            continue
        k = _clean(sh.get_text(" ", strip=True)).lower()
        if k:
            out.setdefault(k, _clean(dd.get_text(" ", strip=True)))
    return out


def _grid(tbl) -> tuple[list[str], list[list[str]]]:
    hdr = [_clean(td.get_text(" ", strip=True)).lower()
           for td in tbl.find_all("td", class_="DataletTopHeading")]
    rows = []
    for tr in tbl.find_all("tr"):
        cells = tr.find_all("td", class_="DataletData")
        if cells:
            rows.append([_clean(c.get_text(" ", strip=True)) for c in cells])
    return hdr, rows


def _col(hdr: list[str], row: list[str], *needles: str) -> str:
    # exact header match wins (single-letter columns like "l"/"w" would
    # otherwise substring-match "line"/"width"-bearing headers)
    for n in needles:
        for i, h in enumerate(hdr):
            if h == n and i < len(row):
                return row[i]
    for n in needles:
        for i, h in enumerate(hdr):
            if n in h and i < len(row):
                return row[i]
    return ""


def _find_table_by_id(soup, *patterns: str):
    """Locate a section table by regex match on its id (anchored patterns
    keep e.g. 'Sales' from matching unrelated ids)."""
    for tbl in soup.find_all("table", id=True):
        tid = _clean(tbl.get("id", "")).lower()
        if any(re.search(p, tid) for p in patterns):
            return tbl
    return None


def _find_profile_table(soup):
    for tbl in soup.find_all("table"):
        sh = tbl.find("td", class_="DataletSideHeading")
        if sh is not None and "pc code" in _clean(sh.get_text()).lower():
            return tbl
    return None


def parse_tyler_record(html: str, source_url: str = "") -> PropertyRecord:
    soup = BeautifulSoup(html, "html.parser")

    # Header strip
    pin = altkey = owner_hdr = site_raw = ""
    top = soup.find("td", class_="DataletHeaderTop")
    if top is not None:
        m = re.search(r"Altkey:\s*(\S+)", top.get_text(" ", strip=True))
        if m:
            altkey = m.group(1)
    bottoms = [_clean(td.get_text(" ", strip=True))
               for td in soup.find_all("td", class_="DataletHeaderBottom")]
    for b in bottoms:
        if b.lower().startswith("parcel id:"):
            pin = b.split(":", 1)[1].strip()
        elif re.search(r" , .+,\s*\d{5}", b):
            site_raw = b
        elif b and not owner_hdr and not b.lower().startswith("parcel"):
            owner_hdr = b

    site_addr, site_csz = site_raw, ""
    m = re.match(r"^(.*?)\s+,\s+(.+?),\s*(\d{5})$", site_raw)
    if m:
        site_addr = m.group(1).strip()
        site_csz = f"{m.group(2).strip()}, FL {m.group(3)}"

    # Profile
    profile = _side_pairs(_find_profile_table(soup) or soup.new_tag("table"))
    use_raw = profile.get("pc code", "")
    use_code, use_desc = "", use_raw
    m = re.match(r"^(\w+)\s*-\s*(.+)$", use_raw)
    if m:
        use_code, use_desc = m.group(1), _clean(m.group(2))
    sub_raw = profile.get("subdivision", "")
    sub_code, sub_name = "", sub_raw
    m = re.match(r"^(\w+)\s*-\s*(.+)$", sub_raw)
    if m:
        sub_code, sub_name = m.group(1), _clean(m.group(2))
    legal = profile.get("short legal", "")

    n_bldgs = ""
    m = re.findall(r"(\d+)", profile.get("bldg counts", ""))
    if m:
        n_bldgs = str(sum(int(x) for x in m))

    # Mailing
    mail_addr = mail_csz = ""
    mt = _find_table_by_id(soup, r"^mailing address$")
    if mt is not None:
        pairs_rows = []
        for tr in mt.find_all("tr"):
            sh = tr.find("td", class_="DataletSideHeading")
            dd = tr.find("td", class_="DataletData")
            if dd is None:
                continue
            pairs_rows.append((_clean(sh.get_text()) if sh else "",
                               _clean(dd.get_text(" ", strip=True))))
        vals = [v for k, v in pairs_rows if k.lower() == "mailing address"]
        mail_addr = vals[0] if vals else ""
        started = False
        for k, v in pairs_rows:
            if k.lower() == "mailing address":
                started = True
                continue
            if started and v:
                mail_csz = v  # last non-empty continuation line wins
        m = re.match(r"^(.+?)\s+([A-Z]{2})\s+([\d-]{5,10})$", mail_csz)
        if m:
            mail_csz = f"{m.group(1)}, {m.group(2)} {m.group(3)}"

    # Owners
    owner = owner_hdr
    ot = _find_table_by_id(soup, r"^all owners$")
    if ot is not None:
        _, rows = _grid(ot)
        names = []
        for r in rows:
            if r and r[0] and r[0] not in names:
                names.append(r[0])
        if names:
            owner = ", ".join(names)

    # Values (first data row = latest year)
    values = ValueSummary(
        total_building_value_certified="", total_building_value_progress="",
        extra_feature_value_certified="", extra_feature_value_progress="",
        land_value_market_certified="", land_value_market_progress="",
        just_value_certified="", just_value_progress="",
        assessed_value_certified="", assessed_value_progress="",
        taxable_value_certified="",
    )
    vt = _find_table_by_id(soup, r"^value history")
    if vt is None:
        for tbl in soup.find_all("table"):
            hdr, _ = _grid(tbl)
            if "land value" in hdr and "just value" in hdr:
                vt = tbl
                break
    if vt is not None:
        hdr, rows = _grid(vt)
        if rows:
            r0 = rows[0]
            values = ValueSummary(
                total_building_value_certified=_col(hdr, r0, "impr value", "improvement"),
                total_building_value_progress="",
                extra_feature_value_certified="",
                extra_feature_value_progress="",
                land_value_market_certified=_col(hdr, r0, "land value"),
                land_value_market_progress="",
                just_value_certified=_col(hdr, r0, "just value"),
                just_value_progress="",
                assessed_value_certified=_col(hdr, r0, "assessed"),
                assessed_value_progress="",
                taxable_value_certified=_col(hdr, r0, "taxable"),
            )

    # Sales
    sales: list[SaleRecord] = []
    st = _find_table_by_id(soup, r"^sales$")
    if st is not None:
        hdr, rows = _grid(st)
        for r in rows:
            date = _col(hdr, r, "sale date")
            if not re.match(r"\d{1,2}/\d{1,2}/\d{4}", date):
                continue
            sales.append(
                SaleRecord(
                    book_page=_col(hdr, r, "book/page", "book"),
                    sale_date=date,
                    sale_price=_col(hdr, r, "sale price"),
                    deed_type=_after_dash(_col(hdr, r, "instr")),
                    qualified=_col(hdr, r, "qual"),
                    vacant_improved=_col(hdr, r, "v/i")[:1],
                )
            )

    # Land
    land: list[LandRecord] = []
    lt = _find_table_by_id(soup, r"^land( |&|$)")
    if lt is not None:
        hdr, rows = _grid(lt)
        for r in rows:
            lu = _col(hdr, r, "land use")
            if not lu:
                continue
            code, desc = "", lu
            m = re.match(r"^(\w+)\s*-\s*(.+)$", lu)
            if m:
                code, desc = m.group(1), _clean(m.group(2))
            land.append(
                LandRecord(
                    line=_col(hdr, r, "line") or str(len(land) + 1),
                    code=code,
                    use_description=desc,
                    zoning=_col(hdr, r, "zoning"),
                    front=_col(hdr, r, "front"),
                    depth=_col(hdr, r, "depth"),
                    category="",
                    land_units=_col(hdr, r, "units"),
                    land_type=_after_dash(_col(hdr, r, "type")),
                    land_value=_col(hdr, r, "just value", "value"),
                )
            )

    # Buildings (Residential table repeats per building)
    buildings: list[BuildingDetail] = []
    for rt in soup.find_all("table", id=True):
        if _clean(rt.get("id", "")).lower() != "residential":
            continue
        p = _side_pairs(rt)
        if not p.get("year built") and not p.get("class"):
            continue
        beds = baths = ""
        bb = p.get("bedrooms/full baths/half baths", "")
        if bb:
            parts = (bb.split("/") + ["", "", ""])[:3]
            beds = parts[0].strip()
            full, half = parts[1].strip(), parts[2].strip()
            if full or half:
                try:
                    baths_f = float(full or 0) + 0.5 * float(half or 0)
                    baths = str(int(baths_f)) if baths_f == int(baths_f) else str(baths_f)
                except ValueError:
                    baths = full
        buildings.append(
            BuildingDetail(
                building_number=int(p.get("bldg number") or len(buildings) + 1),
                site_address=site_addr,
                building_type=_after_dash(p.get("class", "")),
                year_built=p.get("year built", ""),
                building_value=p.get("rcnld", "").strip(),
                stories=p.get("stories", ""),
                bedrooms=beds,
                baths=baths,
                gross_area=p.get("total under roof", ""),
                heated_area=p.get("total fla", ""),
                effective_area="",
                exterior_wall=_after_dash(p.get("exterior wall", "")),
                roof_structure=_after_dash(p.get("roof frame", "")),
                roofing_cover=_after_dash(p.get("roof cover", "")),
                interior_wall="",
                flooring=_after_dash(p.get("floor system", "")),
                heating_fuel=_after_dash(p.get("fuel", "")),
                heating_type=_after_dash(p.get("hvac", "")),
                air_conditioning="",
            )
        )

    # Misc improvements -> extra features
    feats: list[BuildingFeature] = []
    xt = _find_table_by_id(soup, r"^miscellaneous improvements$")
    if xt is not None:
        hdr, rows = _grid(xt)
        for r in rows:
            desc = _col(hdr, r, "description")
            if not desc:
                continue
            feats.append(
                BuildingFeature(
                    line=_col(hdr, r, "line") or str(len(feats) + 1),
                    feature_code="",
                    description=desc,
                    building=_col(hdr, r, "building"),
                    length=_col(hdr, r, "l"),
                    width=_col(hdr, r, "w"),
                    total_units=_col(hdr, r, "area") or _col(hdr, r, "units"),
                    value=_col(hdr, r, "value"),
                )
            )

    if not n_bldgs:
        n_bldgs = str(len(buildings))

    return PropertyRecord(
        re_number=pin,
        owner_name=owner,
        mailing_address=mail_addr,
        mailing_city_state_zip=mail_csz,
        site_address=site_addr,
        site_city_state_zip=site_csz,
        tax_district=profile.get("tax district", ""),
        property_use_code=use_code,
        property_use_desc=use_desc,
        num_buildings=n_bldgs,
        subdivision_code=sub_code,
        subdivision_name=sub_name,
        total_area=profile.get("est. parcel acres", ""),
        legal_description=[legal] if legal else [],
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number=altkey,
        values=values,
        sales_history=sales,
        extra_features=feats,
        land_records=land,
        buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )


# ── Search-results helper (pure, unit-testable) ─────────────────────────── #

_ROW_ONCLICK_RE = re.compile(r"selectSearchRow\('[^']*[?&]idx=(\d+)'\)")


def extract_result_indexes(html: str, cap: int = 12) -> list[int]:
    """Pull the datalet idx values from a Tyler search-results page."""
    out: list[int] = []
    for m in _ROW_ONCLICK_RE.finditer(html):
        i = int(m.group(1))
        if i not in out:
            out.append(i)
        if len(out) >= cap:
            break
    return out
