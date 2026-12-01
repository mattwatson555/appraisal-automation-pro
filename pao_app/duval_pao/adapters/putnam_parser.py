"""
Putnam County PAO parser (apps.putnam-fl.com/pa/property)
=========================================================
Parses the server-rendered detail page produced by the GrizzlyLogic-style
PHP app (``main.php``). Plain HTTP — no Playwright.

Page anatomy (verified live June 2026):
  "Certified Parcel Details" card  — always rendered; a stack of
      col-4 ``font-weight-bold`` label  +  col-8 value rows:
        Parcel / Owner / VID / Staff Area / 911 Address (site, street on one
        line + "CITY ZIP" on the next) / Mailing Address (street + "CITY FL
        ZIP") / Subdivision / Owner Id / Parcels / Description (= legal).
  #details-Value   — "Taxing Authorities" grid; the County row carries
        Assessed Value (= just/market), Assessed / Limited (= assessed),
        Minus (-) Exemptions, Taxable Value.
  #details-Land    — Land grid; "Just Value" column per line summed to the
        land market value; "Land Use" = "NNN - Description".
  #details-Sales   — Sales grid: Book / Page, Instrument (= deed type),
        Sale Date (ISO), QSCD (qualification code + V/I flag), Price.
  #details-Improvements — per-building label/value tables (Actual Year Built,
        Bed / Bath "3.0 / 2.0", Exterior Walls, Roof Framing, Roof Cover,
        Floor Finish, Heating & Air, Depreciated Replacement Cost = building
        value) + an "Area and Additions" table (Base SF = living area; the
        sum of every line's Square Feet = gross under-roof area).
  #details-Features — "Outbuildings and Extra Features" grid (Code,
        Description, Units, Length, Width, Sq. Footage, Rate, Amount).

Coded values render as "NN - Description"; the parser keeps the text after
the dash. Putnam does not publish a DOR use code, so property_use_desc is
taken from the building type and property_use_code is left blank (Zillow /
the appraiser fill it).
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
    return re.sub(r"\s+", " ", (s or "").replace(" ", " ")).strip()


def _money_to_int(s: str) -> int:
    try:
        return int(re.sub(r"[^\d]", "", s) or 0)
    except ValueError:
        return 0


def _money(n: int) -> str:
    return f"${n:,}" if n else ""


def _after_dash(s: str) -> str:
    """'07 - Common Brick' -> 'Common Brick'; passthrough when no code."""
    s = _clean(s)
    m = re.match(r"^[\w./]+\s*-\s*(.+)$", s)
    return m.group(1).strip() if m else s


def _iso_to_mdy(s: str) -> str:
    s = _clean(s)
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        y, mo, d = m.groups()
        return f"{int(mo)}/{int(d)}/{y}"
    return s


# ── generic table helpers (header-driven) ───────────────────────────────── #

def _grid(tbl) -> tuple[list[str], list[list[str]]]:
    hdr = [_clean(th.get_text(" ", strip=True)).lower() for th in tbl.find_all("th")]
    rows = []
    for tr in tbl.find_all("tr"):
        tds = tr.find_all("td")
        if tds:
            rows.append([_clean(td.get_text(" ", strip=True)) for td in tds])
    return hdr, rows


def _col(hdr: list[str], row: list[str], *needles: str) -> str:
    for n in needles:                       # exact header match first
        for i, h in enumerate(hdr):
            if h == n and i < len(row):
                return row[i]
    for n in needles:                       # then substring
        for i, h in enumerate(hdr):
            if n in h and i < len(row):
                return row[i]
    return ""


def _find_table(scope, *needles: str):
    if scope is None:
        return None
    for tbl in scope.find_all("table"):
        hdr = " | ".join(_clean(th.get_text()).lower() for th in tbl.find_all("th"))
        if hdr and all(n in hdr for n in needles):
            return tbl
    return None


# ── summary card (label / value pairs) ──────────────────────────────────── #

def _summary_card(soup):
    for hdr in soup.select(".card-header"):
        if _clean(hdr.get_text()).startswith("Parcel:"):
            return hdr.find_parent(class_="card")
    return None


def _summary_pairs(card) -> dict:
    """label(lower, no colon) -> value-column element, for the detailed
    ``col-4 font-weight-bold`` rows (skips the compact col-lg-6 duplicates)."""
    out: dict[str, object] = {}
    if card is None:
        return out
    body = card.find(class_="card-body") or card
    for row in body.select("div.row"):
        cols = row.find_all("div", recursive=False)
        if len(cols) != 2:
            continue
        cls = cols[0].get("class") or []
        if "font-weight-bold" not in cls:
            continue
        label = _clean(cols[0].get_text(" ", strip=True)).rstrip(":").lower()
        if label and label not in out:
            out[label] = cols[1]
    return out


def _cell_lines(el) -> list[str]:
    if el is None:
        return []
    return [_clean(x) for x in el.get_text("\n").split("\n") if _clean(x)]


def _fmt_csz(raw: str) -> str:
    """'PALATKA 32177' or 'PALATKA FL 32177' -> 'PALATKA, FL 32177'."""
    raw = _clean(raw)
    m = re.match(r"^(.*?)\s+([A-Z]{2})\s+(\d{5}(?:-\d{4})?)$", raw)
    if m:
        return f"{m.group(1).strip()}, {m.group(2)} {m.group(3)}"
    m = re.match(r"^(.*?)\s+(\d{5}(?:-\d{4})?)$", raw)
    if m:
        return f"{m.group(1).strip()}, FL {m.group(2)}"
    return raw


# ── values ───────────────────────────────────────────────────────────────── #

def _parse_values(soup, land_total: int) -> ValueSummary:
    just = assessed = taxable = ""
    vt = _find_table(soup.find(id="details-Value"), "taxable value", "assessed")
    if vt is not None:
        hdr, rows = _grid(vt)
        if rows:
            r = rows[0]                       # County row (representative)
            just = _col(hdr, r, "assessed value")
            assessed = _col(hdr, r, "assessed / limited") or just
            taxable = _col(hdr, r, "taxable value")
    just_i = _money_to_int(just)
    bldg = just_i - land_total if (just_i and land_total and just_i > land_total) else 0
    return ValueSummary(
        total_building_value_certified=_money(bldg),
        total_building_value_progress="",
        extra_feature_value_certified="", extra_feature_value_progress="",
        land_value_market_certified=_money(land_total),
        land_value_market_progress="",
        just_value_certified=_money(just_i), just_value_progress="",
        assessed_value_certified=_money(_money_to_int(assessed)),
        assessed_value_progress="",
        taxable_value_certified=_money(_money_to_int(taxable)),
    )


# ── land ─────────────────────────────────────────────────────────────────── #

def _parse_land(soup) -> tuple[list[LandRecord], int]:
    land: list[LandRecord] = []
    total = 0
    lt = _find_table(soup.find(id="details-Land"), "land use", "just value")
    if lt is None:
        return land, total
    hdr, rows = _grid(lt)
    for r in rows:
        line = _col(hdr, r, "line")
        use = _col(hdr, r, "land use")
        if not (line.isdigit() and use):
            continue
        val = _col(hdr, r, "just value")
        total += _money_to_int(val)
        code, desc = "", use
        m = re.match(r"^(\S+)\s*-\s*(.+)$", use)
        if m:
            code, desc = m.group(1), m.group(2)
        land.append(LandRecord(
            line=line, code=code, use_description=desc, zoning="",
            front="", depth=_col(hdr, r, "depth (feet)", "depth"),
            category="", land_units=_col(hdr, r, "units"),
            land_type="", land_value=_money(_money_to_int(val))))
    return land, total


# ── sales ────────────────────────────────────────────────────────────────── #

def _split_qscd(qscd: str) -> tuple[str, str]:
    """'01 I' -> ('01','I'); 'V' -> ('','V'); '' -> ('','')."""
    toks = _clean(qscd).split()
    vi = ""
    if toks and toks[-1] in ("V", "I"):
        vi = toks.pop()
    return " ".join(toks), vi


def _parse_sales(soup) -> list[SaleRecord]:
    sales: list[SaleRecord] = []
    st = _find_table(soup.find(id="details-Sales"), "sale date", "price")
    if st is None:
        return sales
    hdr, rows = _grid(st)
    for r in rows:
        date = _col(hdr, r, "sale date")
        if not re.match(r"\d{4}-\d{2}-\d{2}", date):
            continue
        qual, vi = _split_qscd(_col(hdr, r, "qscd"))
        bp = _clean(_col(hdr, r, "book / page", "book/page")).replace(" ", "")
        sales.append(SaleRecord(
            book_page=bp, sale_date=_iso_to_mdy(date),
            sale_price=_col(hdr, r, "price"),
            deed_type=_col(hdr, r, "instrument"),
            qualified=qual, vacant_improved=vi))
    return sales


# ── buildings ──────────────────────────────────────────────────────────────#

def _building_kv(scope) -> dict:
    """Every 2-cell label/value table row inside the Improvements section."""
    kv: dict[str, str] = {}
    for tbl in scope.find_all("table"):
        for tr in tbl.find_all("tr"):
            cells = tr.find_all(["th", "td"])
            if len(cells) == 2:
                lab = _clean(cells[0].get_text()).rstrip(":").lower()
                val = _clean(cells[1].get_text())
                if lab and lab not in kv:
                    kv[lab] = val
    return kv


def _parse_buildings(soup) -> tuple[list[BuildingDetail], int]:
    imp = soup.find(id="details-Improvements")
    if imp is None:
        return [], 0
    # building count from the "N of M | year | type" header(s)
    types: list[str] = []
    nbuild = 0
    for hdr in imp.select(".card-header"):
        m = re.match(r"^\s*(\d+)\s+of\s+(\d+)\s*\|\s*\d{4}\s*\|\s*(.+)$",
                     _clean(hdr.get_text()))
        if m:
            nbuild = max(nbuild, int(m.group(2)))
            types.append(_clean(m.group(3)))
    if nbuild == 0:
        txt = _clean(imp.get_text(" ", strip=True))
        if "No Improvements" in txt or not txt:
            return [], 0

    kv = _building_kv(imp)
    if not kv:
        return [], nbuild

    # Area and Additions: Base SF = living; sum of every Square Feet = gross
    living = gross = 0
    at = _find_table(imp, "square feet")
    if at is not None:
        hdr, rows = _grid(at)
        for r in rows:
            sf = _money_to_int(_col(hdr, r, "square feet"))
            gross += sf
            if _clean(r[0]).lower().startswith("base"):
                living = sf

    beds = baths = ""
    bb = kv.get("bed / bath", "")
    m = re.match(r"\s*([\d.]+)\s*/\s*([\d.]+)", bb)
    if m:
        beds = str(int(float(m.group(1)))) if float(m.group(1)).is_integer() else m.group(1)
        baths = m.group(2).rstrip("0").rstrip(".") if "." in m.group(2) else m.group(2)

    btype = types[0] if types else ""
    b = BuildingDetail(
        building_number=1,
        site_address="",
        building_type=btype,
        year_built=kv.get("actual year built", ""),
        building_value=_money(_money_to_int(kv.get("depreciated replacement cost", ""))),
        stories="",
        bedrooms=beds,
        baths=baths,
        gross_area=str(gross) if gross else "",
        heated_area=str(living) if living else "",
        effective_area=str(gross) if gross else "",
        exterior_wall=_after_dash(kv.get("exterior walls", "")),
        roof_structure=_after_dash(kv.get("roof framing", "")),
        roofing_cover=_after_dash(kv.get("roof cover", "")),
        interior_wall=_after_dash(kv.get("interior finish", "")),
        flooring=_after_dash(kv.get("floor finish", "")),
        heating_fuel="",
        heating_type=_after_dash(kv.get("heating & air", "")),
        air_conditioning=_after_dash(kv.get("heating & air", "")),
    )
    return [b], (nbuild or 1)


# ── extra features ──────────────────────────────────────────────────────── #

def _parse_features(soup) -> list[BuildingFeature]:
    feats: list[BuildingFeature] = []
    ft = _find_table(soup.find(id="details-Features"), "description", "amount")
    if ft is None:
        return feats
    hdr, rows = _grid(ft)
    for r in rows:
        desc = _col(hdr, r, "description")
        if not desc:
            continue
        feats.append(BuildingFeature(
            line=str(len(feats) + 1),
            feature_code=_col(hdr, r, "code"),
            description=desc, building="",
            length=_col(hdr, r, "length"), width=_col(hdr, r, "width"),
            total_units=_col(hdr, r, "sq. footage", "units"),
            value=_money(_money_to_int(_col(hdr, r, "amount")))))
    return feats


# ── top-level ──────────────────────────────────────────────────────────────#

def parse_putnam_record(html: str, source_url: str = "") -> PropertyRecord:
    soup = BeautifulSoup(html, "html.parser")
    pairs = _summary_pairs(_summary_card(soup))

    def txt(label: str) -> str:
        return _clean(pairs[label].get_text(" ", strip=True)) if label in pairs else ""

    re_number = txt("parcel")
    owner = txt("owner")
    subdivision = txt("subdivision")
    legal_raw = txt("description")

    site_lines = _cell_lines(pairs.get("911 address"))
    site_address = site_lines[0] if site_lines else ""
    site_csz = _fmt_csz(site_lines[1]) if len(site_lines) > 1 else ""
    if site_address.lower() in ("unassigned location", "no information is available."):
        site_address = ""

    mail_lines = _cell_lines(pairs.get("mailing address"))
    mail_address = mail_lines[0] if mail_lines else ""
    mail_csz = _fmt_csz(mail_lines[1]) if len(mail_lines) > 1 else ""

    land, land_total = _parse_land(soup)
    values = _parse_values(soup, land_total)
    sales = _parse_sales(soup)
    buildings, num_buildings = _parse_buildings(soup)
    feats = _parse_features(soup)

    legal = [legal_raw] if legal_raw else []
    use_desc = buildings[0].building_type if buildings else ""

    return PropertyRecord(
        re_number=re_number,
        owner_name=owner,
        mailing_address=mail_address,
        mailing_city_state_zip=mail_csz,
        site_address=site_address,
        site_city_state_zip=site_csz,
        tax_district="",
        property_use_code="",
        property_use_desc=use_desc,
        num_buildings=str(num_buildings),
        subdivision_code="",
        subdivision_name=subdivision,
        total_area="",
        legal_description=legal,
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


# ── search-results helpers (pure, unit-testable) ────────────────────────── #

def extract_result_parcels(html: str, cap: int = 12) -> list[tuple[str, str]]:
    """(parcel_pid, parcel_number) pairs from a Search.parcelSearch results
    page (``div.result-card`` cards)."""
    soup = BeautifulSoup(html, "html.parser")
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for c in soup.select("div.result-card[data-parcel-number]"):
        pid = _clean(c.get("data-parcel-pid") or "")
        parcel = _clean(c.get("data-parcel-number") or "")
        if parcel and parcel not in seen:
            seen.add(parcel)
            out.append((pid, parcel))
        if len(out) >= cap:
            break
    return out
