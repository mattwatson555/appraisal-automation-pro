"""
Escambia County PAO parser (escpa.org/CAMA/Detail_a.aspx)
=========================================================
Parses the IIS / ASP.NET WebForms detail page (~35 KB). Plain HTTP, no cookies.
Verified live June 2026.

NOTE: the public detail URL is ``Detail_a.aspx?s=<16-char parcel>`` —
``Detail.aspx`` 404s.

Page anatomy (label-then-next-line on the flattened get_text):
  General Information — "Parcel ID:", "Account:", "Owners:",
    "Mail:" (2 lines: street, then CITY STATE ZIP), "Situs:" (site address +
    trailing zip), "Use Code:" (human DOR text, no numeric code published).
  Assessments table — Year | Land | Imprv | Total | Cap Val. Top data row is the
    latest certified year (2025): Land=land_value, Total=just_value,
    Cap Val=assessed_value. taxable = Total - exemptions ("Certified Roll
    Exemptions" section; "None" => 0 exemption).
  Sales Data table — Sale Date | Book | Page | Value | Type | Multi Parcel.
  Legal Description — single free-text block.
  Extra Features — simple newline list of feature names.
  Buildings — "Address:..., Improvement Type: X, Year Built: YYYY, ...".
  Structural Elements — dash-separated KEY - VALUE pairs (EXTERIOR WALL,
    ROOF COVER, ROOF FRAMING, NO. STORIES, HEAT/AIR, FOUNDATION,
    STRUCTURAL FRAME, FLOOR COVER, INTERIOR WALL, ...).
  Areas — header "Areas - NNNN Total SF" = gross_sf; sub-row "BASE AREA" value =
    living_sf.

There is NO bedroom or bathroom count anywhere on the page (the only counts are
NO. PLUMBING FIXTURES / DWELLING UNITS), so beds/baths are left "".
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


def _clean(s) -> str:
    s = str(s if s is not None else "").replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


def _money_to_int(s) -> int:
    try:
        return int(re.sub(r"[^\d]", "", (str(s) or "").split(".")[0]) or 0)
    except ValueError:
        return 0


def _money(n: int) -> str:
    return f"${n:,}" if n else ""


def _norm_csz(raw: str) -> str:
    """'DEFUNIAK SPRINGS, FL  32435' -> 'DEFUNIAK SPRINGS, FL 32435'."""
    raw = _clean(raw)
    m = re.match(r"^(.*?)[ ,]+([A-Z]{2})[ ,]+(\d{5}(?:-\d{4})?)$", raw)
    if m:
        return f"{m.group(1).strip().rstrip(',')}, {m.group(2)} {m.group(3)}"
    return raw


def _lines(soup) -> list[str]:
    """Flattened, non-empty visible text lines of the page."""
    return [_clean(x) for x in soup.get_text("\n").split("\n") if _clean(x)]


def _after(lines: list[str], label: str, n: int = 1) -> list[str]:
    """Return the n lines following the first line equal to (or ending with)
    ``label``."""
    for i, l in enumerate(lines):
        if l == label or l.endswith(label):
            return [lines[i + k] for k in range(1, n + 1) if i + k < len(lines)]
    return []


def _rows(tbl):
    out = []
    for tr in tbl.find_all("tr"):
        c = [_clean(x.get_text(" ", strip=True)) for x in tr.find_all(["td", "th"])]
        if any(c):
            out.append(c)
    return out


def _find(soup, pred):
    for tbl in soup.find_all("table"):
        if pred(tbl):
            return tbl
    return None


# ── assessments / values ────────────────────────────────────────────────── #

def _parse_values(soup, exemptions: int) -> ValueSummary:
    land = imprv = just = assessed = 0
    at = _find(soup, lambda tb: "Cap Val" in tb.get_text() and "Imprv" in tb.get_text())
    if at is not None:
        for r in _rows(at):
            # data row: Year | Land | Imprv | Total | Cap Val
            if len(r) >= 5 and re.fullmatch(r"(?:19|20)\d{2}", r[0]):
                land = _money_to_int(r[1])
                imprv = _money_to_int(r[2])
                just = _money_to_int(r[3])
                assessed = _money_to_int(r[4])
                break  # top data row = latest certified year
    taxable = max(assessed - exemptions, 0) if assessed else 0
    return ValueSummary(
        total_building_value_certified=_money(imprv),
        total_building_value_progress="",
        extra_feature_value_certified="",
        extra_feature_value_progress="",
        land_value_market_certified=_money(land),
        land_value_market_progress="",
        just_value_certified=_money(just),
        just_value_progress="",
        assessed_value_certified=_money(assessed),
        assessed_value_progress="",
        taxable_value_certified=_money(taxable),
    )


def _parse_exemptions(soup, lines: list[str]) -> int:
    """Sum the 'Certified Roll Exemptions' section ('None' => 0)."""
    for i, l in enumerate(lines):
        if re.search(r"Certified Roll Exemptions", l):
            tot = 0
            for j in range(i + 1, min(i + 12, len(lines))):
                nxt = lines[j]
                if nxt.lower() == "none":
                    return 0
                if re.search(r"(Legal Description|Extra Features|Buildings|"
                             r"Parcel Information|Sales Data)", nxt):
                    break
                tot += _money_to_int(nxt) if "$" in nxt else 0
            return tot
    return 0


# ── sales ───────────────────────────────────────────────────────────────── #

def _parse_sales(soup) -> list[SaleRecord]:
    sales: list[SaleRecord] = []
    st = _find(soup, lambda tb: "Sale Date" in tb.get_text()
               and "Book" in tb.get_text() and "Multi" in tb.get_text())
    if st is None:
        return sales
    for r in _rows(st):
        # data row: Sale Date | Book | Page | Value | Type | Multi Parcel
        if len(r) >= 5 and re.match(r"\d{1,2}/(?:\d{1,2}/)?\d{4}", r[0]):
            book, page = r[1], r[2]
            sales.append(SaleRecord(
                book_page=f"{book}/{page}" if (book and page) else "",
                sale_date=r[0],
                sale_price=_money(_money_to_int(r[3])),
                deed_type=r[4],
                qualified="",  # Escambia publishes no qualified/unqualified flag
                vacant_improved=""))
    return sales


# ── extra features ──────────────────────────────────────────────────────── #

def _parse_features(lines: list[str]) -> list[BuildingFeature]:
    feats: list[BuildingFeature] = []
    for i, l in enumerate(lines):
        if l == "Extra Features":
            for j in range(i + 1, len(lines)):
                nxt = lines[j]
                if re.search(r"(Parcel Information|Buildings|Section Map|"
                             r"Launch Interactive|Images|Disclaimer)", nxt):
                    break
                if not nxt or nxt.lower() == "none":
                    continue
                feats.append(BuildingFeature(
                    line=str(len(feats) + 1), feature_code="",
                    description=nxt, building="", length="", width="",
                    total_units="", value=""))
            break
    return feats


# ── building ────────────────────────────────────────────────────────────── #

def _parse_building(soup, full: str, lines: list[str],
                    site_address: str, bldg_value: str) -> list[BuildingDetail]:
    imp_type = ""
    m = re.search(r"Improvement Type:\s*([^,]+)", full)
    if m:
        imp_type = _clean(m.group(1))
    year = ""
    m = re.search(r"Year Built:\s*((?:19|20)\d{2})", full)
    if m:
        year = m.group(1)

    if not (imp_type or year):
        return []

    # Structural elements: "KEY - VALUE" rendered as 3 lines (KEY / - / VALUE).
    el: dict[str, str] = {}
    try:
        start = next(i for i, l in enumerate(lines) if l == "Structural Elements")
    except StopIteration:
        start = -1
    if start >= 0:
        i = start + 1
        end = len(lines)
        for k in range(start + 1, len(lines)):
            if re.match(r"^.{0,4}Areas\b", lines[k]) or lines[k] == "Areas":
                end = k
                break
        while i < end - 1:
            key = lines[i]
            if lines[i + 1] in ("-",) and i + 2 < end:
                el[key.upper()] = lines[i + 2]
                i += 3
            else:
                i += 1

    # Areas: header "Areas - NNNN Total SF" = gross; "BASE AREA" value = living.
    gross = living = ""
    m = re.search(r"Areas\s*-\s*([\d,]+)\s*Total SF", full)
    if m:
        gross = re.sub(r"[^\d]", "", m.group(1))
    for k, l in enumerate(lines):
        if l == "BASE AREA":
            for j in range(k + 1, min(k + 3, len(lines))):
                if re.fullmatch(r"-?\s*[\d,]+", lines[j]) and lines[j].strip() != "-":
                    living = re.sub(r"[^\d]", "", lines[j])
                    break
            break

    stories = re.sub(r"\D", "", el.get("NO. STORIES", "")) or ""
    heat_air = el.get("HEAT/AIR", "")
    ac = heat_air if "AC" in heat_air.upper() or "AIR" in heat_air.upper() else ""

    return [BuildingDetail(
        building_number=1,
        site_address=site_address,
        building_type=imp_type,
        year_built=year,
        building_value=bldg_value,
        stories=stories,
        bedrooms="",  # Escambia publishes no bedroom count
        baths="",     # Escambia publishes no bath count (only plumbing fixtures)
        gross_area=gross,
        heated_area=living,
        effective_area=living,
        exterior_wall=_clean(el.get("EXTERIOR WALL", "")),
        roof_structure=_clean(el.get("ROOF FRAMING", "")),
        roofing_cover=_clean(el.get("ROOF COVER", "")),
        interior_wall=_clean(el.get("INTERIOR WALL", "")),
        flooring=_clean(el.get("FLOOR COVER", "")),
        heating_fuel="",
        heating_type=_clean(heat_air),
        air_conditioning=_clean(ac),
    )]


# ── top level ───────────────────────────────────────────────────────────── #

def parse_escambia_record(html: str, parcel_id: str = "", source_url: str = "") -> PropertyRecord:
    soup = BeautifulSoup(html, "html.parser")
    lines = _lines(soup)
    full = _clean(soup.get_text(" ", strip=True))

    def one(label: str) -> str:
        v = _after(lines, label, 1)
        return v[0] if v else ""

    parcel = one("Parcel ID:") or _clean(parcel_id)
    account = one("Account:")
    owner = one("Owners:")

    mail = _after(lines, "Mail:", 2)
    mail_address = mail[0] if mail else ""
    mail_csz = _norm_csz(mail[1]) if len(mail) > 1 else ""

    situs = one("Situs:")
    # Situs is "STREET ... ZIP" — split a trailing 5-digit zip into the CSZ field.
    site_address = situs
    site_csz = ""
    m = re.search(r"^(.*?)\s+(\d{5})$", situs)
    if m:
        site_address = _clean(m.group(1))
        site_csz = f"FL {m.group(2)}"

    use_desc = one("Use Code:")
    tax_district = one("Authority:") or ""

    legal_raw = one("Legal Description")
    legal = [legal_raw] if legal_raw else []

    acreage = ""
    m = re.search(r"Approx\. Acreage:\s*([\d.]+)", full)
    if m:
        acreage = m.group(1)

    sales = _parse_sales(soup)
    exemptions = _parse_exemptions(soup, lines)
    values = _parse_values(soup, exemptions)
    feats = _parse_features(lines)
    buildings = _parse_building(
        soup, full, lines, site_address, values.total_building_value_certified)

    return PropertyRecord(
        re_number=parcel,
        owner_name=owner,
        mailing_address=mail_address,
        mailing_city_state_zip=mail_csz,
        site_address=site_address,
        site_city_state_zip=site_csz,
        tax_district=tax_district,
        property_use_code="",       # Escambia detail publishes no numeric DOR code
        property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code="",
        subdivision_name="",
        total_area=acreage,
        legal_description=legal,
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number=account,
        values=values,
        sales_history=sales,
        extra_features=feats,
        land_records=[],            # Escambia detail has no per-line land table
        buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )


# ── search-results helpers (pure, unit-testable) ────────────────────────── #

def extract_result_rows(html: str, cap: int = 12) -> list[dict]:
    """Parcel rows from a Search.aspx results GridView (grdv).

    Returns dicts with parcel / name / site / bldgs from cell indices
    3 / 4 / 5 / 7. Header row uses <th>; data rows use <td>."""
    soup = BeautifulSoup(html, "html.parser")
    grd = soup.find("table", id="ctl00_MasterPlaceHolder_grdv")
    out: list[dict] = []
    if grd is None:
        return out
    for tr in grd.find_all("tr"):
        tds = tr.find_all("td")
        if len(tds) < 8:
            continue
        cells = [_clean(td.get_text(" ", strip=True)) for td in tds]
        parcel = cells[3]
        if not re.fullmatch(r"[0-9A-Z]{14,18}", parcel):
            continue
        out.append({"parcel": parcel, "name": cells[4],
                    "site": cells[5], "bldgs": cells[7]})
        if len(out) >= cap:
            break
    return out


def extract_result_parcels(html: str, cap: int = 12) -> list[str]:
    seen: list[str] = []
    for row in extract_result_rows(html, cap=cap * 2):
        if row["parcel"] not in seen:
            seen.append(row["parcel"])
        if len(seen) >= cap:
            break
    return seen
