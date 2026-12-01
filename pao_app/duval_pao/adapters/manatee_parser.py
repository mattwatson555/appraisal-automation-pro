"""
Manatee County PAO parser (manateepao.gov)
==========================================
Hybrid: the detail page assembles itself from one HTML fragment
(`pao-model-owner.php`, POST) plus four JSON "datatable" endpoints
(GET ?parid=…): sales, value-history, buildings, land.

owner.php fragment — Bootstrap rows; each field is
  <div class="...text-sm-right">LABEL:</div><div class="col-sm ...">VALUE</div>
Labels seen: Parcel ID, Ownership, Owner Type, Mailing Address,
Situs Address, Jurisdiction, Tax District, Sec/Twp/Rge, Subdivision,
Short Description, Land Use, Land Size, Building Area, Living Units.
Owner cell mixes primary names with "AKA …" italics → keep non-AKA.

JSON endpoints share the shape {"cols":[{"title":..}], "rows":[[...]]}.
  sales      Sale Date / BOOK / PAGE / Instrument Type / Vacant-Improved /
             Qualification Code / Sale Price / Grantee / qual_desc /
             instr_desc / InstrNo
  value      Tax Year / Homestead / Land / Improvements / Just/Market /
             Non-School Assessed / School Assessed / County Taxable / …
             (row[0] = newest year)
  buildings  Type / Bldg / Classification / Yrblt / Effyr / Stories /
             UnRoof / LivBus / Rooms("3/2/1") / Const-ExtWall /
             RoofMaterial / RoofType
  land       Area / Type / ActFrontage / EffFrontage / Depth / Acreage /
             SqFootage / Units / Influences
"""
from __future__ import annotations

import json
import re
from datetime import datetime

from bs4 import BeautifulSoup

from ..models.property import (
    BuildingDetail,
    LandRecord,
    PropertyRecord,
    SaleRecord,
    ValueSummary,
)


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\u00a0", " ")).strip()


def _money(n) -> str:
    if n is None or n == "":
        return ""
    try:
        return f"${int(round(float(str(n).replace(',', '')))):,}"
    except (ValueError, TypeError):
        return str(n)


# ── owner.php fragment ──────────────────────────────────────────────────── #

def parse_owner_fragment(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    fields: dict[str, str] = {}
    for lab in soup.find_all("div", class_="text-sm-right"):
        label = _clean(lab.get_text()).rstrip(":").lower()
        if not label:
            continue
        val_div = lab.find_next_sibling("div")
        if val_div is None:
            continue
        # owner & multi-line cells: drop AKA italics, normalise <br> to ", "
        for br in val_div.find_all("br"):
            br.replace_with(" / ")
        if label == "ownership":
            for it in val_div.find_all("i"):
                it.decompose()  # remove "AKA …"
        # remove SR-only helper spans
        for sr in val_div.find_all("span", class_="pao-sr-only"):
            sr.decompose()
        for ft in val_div.find_all("a", string=re.compile(r"\[Full Description\]")):
            ft.decompose()
        txt = _clean(val_div.get_text(" ", strip=True))
        if label not in fields:
            fields[label] = txt
    return fields


def _split_csz(raw: str) -> tuple[str, str]:
    """'4515 BARRACUDA DR, BRADENTON, FL 34208-8481' → (addr, 'BRADENTON, FL …')
       Mailing form may have extra owner-name commas before the street."""
    raw = _clean(raw)
    m = re.search(r"(.+?),\s*([A-Za-z .'-]+),?\s+([A-Z]{2})\s+([\d-]{5,10})$", raw)
    if not m:
        m2 = re.search(r"(.+?)\s+([A-Z]{2})\s+([\d-]{5,10})$", raw)
        if m2:
            head = m2.group(1)
            parts = [p.strip() for p in head.split(",")]
            addr = parts[-1] if parts else head
            city = parts[-2] if len(parts) >= 2 else ""
            return addr, _clean(f"{city}, {m2.group(2)} {m2.group(3)}")
        return raw, ""
    addr = m.group(1).split(",")[-1].strip() if "," in m.group(1) else m.group(1)
    return _clean(addr), _clean(f"{m.group(2)}, {m.group(3)} {m.group(4)}")


# ── JSON datatable helpers ──────────────────────────────────────────────── #

def _load(payload) -> tuple[list[str], list[list]]:
    if isinstance(payload, str):
        payload = json.loads(payload) if payload.strip() else {}
    cols = [_clean(c.get("title", "")).lower() for c in payload.get("cols", [])]
    return cols, payload.get("rows", [])


def _idx(cols: list[str], *needles: str) -> int:
    for n in needles:
        for i, c in enumerate(cols):
            if c == n:
                return i
    for n in needles:
        for i, c in enumerate(cols):
            if n in c:
                return i
    return -1


def _cell(row: list, i: int) -> str:
    if 0 <= i < len(row) and row[i] is not None:
        return _clean(str(row[i]))
    return ""


def parse_sales(payload) -> list[SaleRecord]:
    cols, rows = _load(payload)
    di = _idx(cols, "sale date")
    bi, pi = _idx(cols, "book"), _idx(cols, "page")
    ii = _idx(cols, "instr_desc", "instrument type")
    vi = _idx(cols, "vacant / improved", "vacant")
    qi = _idx(cols, "qualification code")
    pri = _idx(cols, "sale price")
    out: list[SaleRecord] = []
    for r in rows:
        raw_date = _cell(r, di)
        date = raw_date.split(" ")[0] if raw_date else ""
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})", date)
        if m:
            date = f"{m.group(2)}/{m.group(3)}/{m.group(1)}"
        book, page = _cell(r, bi), _cell(r, pi)
        bp = f"{book}/{page}" if book and page and book != "00000000" else ""
        out.append(
            SaleRecord(
                book_page=bp,
                sale_date=date,
                sale_price=_money(r[pri]) if 0 <= pri < len(r) else "",
                deed_type=_cell(r, ii),
                qualified=_cell(r, qi),
                vacant_improved=_cell(r, vi)[:1],
            )
        )
    return out


def parse_value(payload) -> tuple[ValueSummary, str]:
    cols, rows = _load(payload)
    if not rows:
        return (
            ValueSummary("", "", "", "", "", "", "", "", "", "", ""),
            "",
        )
    r = rows[0]
    li = _idx(cols, "land value")
    ii = _idx(cols, "improvements value")
    ji = _idx(cols, "just/market value", "just")
    ai = _idx(cols, "non-school assessed value", "assessed")
    ti = _idx(cols, "county taxable value", "taxable")
    yi = _idx(cols, "tax year", "year")
    vs = ValueSummary(
        total_building_value_certified=_money(r[ii]) if 0 <= ii < len(r) else "",
        total_building_value_progress="",
        extra_feature_value_certified="",
        extra_feature_value_progress="",
        land_value_market_certified=_money(r[li]) if 0 <= li < len(r) else "",
        land_value_market_progress="",
        just_value_certified=_money(r[ji]) if 0 <= ji < len(r) else "",
        just_value_progress="",
        assessed_value_certified=_money(r[ai]) if 0 <= ai < len(r) else "",
        assessed_value_progress="",
        taxable_value_certified=_money(r[ti]) if 0 <= ti < len(r) else "",
    )
    return vs, _cell(r, yi)


def parse_buildings(payload, site_addr: str = "") -> list[BuildingDetail]:
    cols, rows = _load(payload)
    out: list[BuildingDetail] = []
    for r in rows:
        rooms = _cell(r, _idx(cols, "rooms"))
        beds = baths = ""
        if rooms:
            parts = (rooms.split("/") + ["", "", ""])[:3]
            beds = parts[0].strip()
            full, half = parts[1].strip(), parts[2].strip()
            if full or half:
                try:
                    bf = float(full or 0) + 0.5 * float(half or 0)
                    baths = str(int(bf)) if bf == int(bf) else str(bf)
                except ValueError:
                    baths = full
        out.append(
            BuildingDetail(
                building_number=int(_cell(r, _idx(cols, "bldg")) or len(out) + 1),
                site_address=site_addr,
                building_type=_cell(r, _idx(cols, "classification", "type")),
                year_built=_cell(r, _idx(cols, "yrblt")),
                building_value="",
                stories=_cell(r, _idx(cols, "stories")),
                bedrooms=beds,
                baths=baths,
                gross_area=_cell(r, _idx(cols, "unroof")),
                heated_area=_cell(r, _idx(cols, "livbus")),
                effective_area="",
                exterior_wall=_cell(r, _idx(cols, "const/extwall", "extwall")),
                roof_structure=_cell(r, _idx(cols, "rooftype")),
                roofing_cover=_cell(r, _idx(cols, "roofmaterial")),
                interior_wall="",
                flooring="",
                heating_fuel="",
                heating_type="",
                air_conditioning="",
            )
        )
    return out


def parse_land(payload) -> list[LandRecord]:
    cols, rows = _load(payload)
    out: list[LandRecord] = []
    for r in rows:
        out.append(
            LandRecord(
                line=_cell(r, _idx(cols, "area")) or str(len(out) + 1),
                code="",
                use_description="",
                zoning="",
                front=_cell(r, _idx(cols, "actfrontage", "frontage")),
                depth=_cell(r, _idx(cols, "depth")),
                category="",
                land_units=_cell(r, _idx(cols, "units")),
                land_type=_cell(r, _idx(cols, "type")),
                land_value="",
            )
        )
    return out


# ── top-level assembler ─────────────────────────────────────────────────── #

def parse_manatee_record(
    parid: str,
    owner_html: str,
    sales_json: str = "",
    value_json: str = "",
    buildings_json: str = "",
    land_json: str = "",
    source_url: str = "",
) -> PropertyRecord:
    f = parse_owner_fragment(owner_html)

    owner = f.get("ownership", "")
    owner = re.sub(r"\s*/\s*$", "", owner).strip(" ;/")

    site_addr, site_csz = _split_csz(f.get("situs address", ""))
    mail_addr, mail_csz = _split_csz(f.get("mailing address", ""))

    use_raw = f.get("land use", "")
    use_code = use_desc = ""
    m = re.match(r"^(\w+)\s*/?\s*(.*)$", use_raw)
    if m:
        use_code, use_desc = m.group(1), _clean(m.group(2))

    sub_raw = f.get("subdivision", "")
    sub_name = re.sub(r"\s*/?\s*PB\s.*$", "", sub_raw).strip(" /")

    tax_district = f.get("tax district", "")

    legal = f.get("short description", "")
    total_area = ""
    m = re.search(r"([\d.]+)\s*Acres", f.get("land size", ""))
    if m:
        total_area = m.group(1)

    values, _year = parse_value(value_json) if value_json else (
        ValueSummary("", "", "", "", "", "", "", "", "", "", ""), "")
    sales = parse_sales(sales_json) if sales_json else []
    buildings = parse_buildings(buildings_json, site_addr) if buildings_json else []
    land = parse_land(land_json) if land_json else []

    n_buildings = str(len(buildings))
    units = f.get("living units", "")
    if units.isdigit() and int(units) > len(buildings):
        n_buildings = units if buildings else n_buildings

    return PropertyRecord(
        re_number=parid,
        owner_name=owner,
        mailing_address=mail_addr,
        mailing_city_state_zip=mail_csz,
        site_address=site_addr,
        site_city_state_zip=site_csz,
        tax_district=tax_district,
        property_use_code=use_code,
        property_use_desc=use_desc,
        num_buildings=n_buildings,
        subdivision_code="",
        subdivision_name=sub_name,
        total_area=total_area,
        legal_description=[legal] if legal else [],
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number=f.get("sec/twp/rge", ""),
        values=values,
        sales_history=sales,
        extra_features=[],
        land_records=land,
        buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )


# ── search-results JSON ─────────────────────────────────────────────────── #

def parse_search_results(payload, cap: int = 20) -> list[tuple[str, str, str]]:
    """→ list of (parid, owners, situs) tuples."""
    cols, rows = _load(payload)
    pi = _idx(cols, "parcel id")
    oi = _idx(cols, "owner(s)", "owner")
    si = _idx(cols, "situs address", "situs")
    out = []
    for r in rows[:cap]:
        out.append((_cell(r, pi),
                    _cell(r, oi).strip(";"),
                    _cell(r, si).strip(";")))
    return out
