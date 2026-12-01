"""
Highlands County PAO parser (hcpao.org/Search/Parcel)
=====================================================
Parses the server-rendered ASP.NET MVC detail page (~30 KB). Plain HTTP.
Verified live June 2026.

Page anatomy:
  Header — h2 "Parcel <dashed>"; a <p> with site address (street<br>CITY,FL ZIP);
    "Owners:" names; "Mailing Address" block; "DOR Code: 01 - SINGLE FAMILY".
  Value Summary table (label/value) — Total Building Value, Total XF Value,
    Total Land Value, Total Just Value.
  Taxable Value Summary table — Total Assessed (Capped) Value, Total Exemptions,
    Total Taxable Value.
  Sales History table — Official Record | Date | TypeInst | Qualified... |
    Vacant... | ReasonCode | Sale Price | Book | Page.
  Buildings — "Building N  Type Model EffectiveArea ... Repl Cost New AYB ...";
    AYB = year built. Then Element|Code|Description table (Exterior Wall, Roof
    Structure, Roof Cover, Interior Wall/Flooring, Heating Fuel/Type, Air Cond.
    Type, Bath Fixtures = FIXTURE COUNT (not #baths), Bedrooms).
  Subareas table — Type | Gross Area | Percent of Base | Adjusted Area | Value;
    Totals row → gross_sf (Gross Area) / heated_sf (Adjusted Area).
  Extra Features + Land Lines tables.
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
    s = str(s if s is not None else "").replace("⋅", ".").replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


def _money(s) -> str:
    n = re.sub(r"[^\d]", "", (str(s) or "").split(".")[0])
    try:
        n = int(n or 0)
    except ValueError:
        return ""
    return f"${n:,}" if n else ""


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


def parse_highlands_record(html: str, parcel_id: str = "", source_url: str = "") -> PropertyRecord:
    soup = BeautifulSoup(html, "html.parser")
    full = _clean(soup.get_text(" ", strip=True))

    parcel = ""
    h2 = soup.find("h2")
    if h2:
        m = re.search(r"Parcel\s+([\w-]+)", _clean(h2.get_text()))
        if m:
            parcel = m.group(1)

    # ── site address: first <p> after the h2 ───────────────────────────── #
    site_address = site_csz = ""
    p = h2.find_next("p") if h2 else None
    if p:
        lines = [_clean(x) for x in p.get_text("\n").split("\n") if _clean(x)]
        if lines:
            site_address = lines[0]
            if len(lines) > 1:
                site_csz = lines[1]

    # ── owner / mailing / DOR (header text) ────────────────────────────── #
    owner = ""
    m = re.search(r"Owner[s]?:?\s*(.*?)\s*(?:Mailing|DOR Code|Neighborhood|Map ID|Legal)", full)
    if m:
        owner = _clean(m.group(1))
    mail_address = mail_csz = ""
    m = re.search(r"Mailing Address\s*:?\s*(.*?)\s*(?:DOR Code|Neighborhood|Map ID|Legal|Value Summary)", full)
    if m:
        mail_lines = [_clean(x) for x in re.split(r"\s{2,}", m.group(1)) if _clean(x)]
        mail_raw = _clean(m.group(1))
        zm = re.search(r"^(.*?),?\s*([A-Z ]+),\s*([A-Z]{2})\s+(\d{5})", mail_raw)
        if zm:
            mail_address = _clean(zm.group(1))
            mail_csz = f"{_clean(zm.group(2))}, {zm.group(3)} {zm.group(4)}"
        else:
            mail_address = mail_raw
    use_code = use_desc = ""
    m = re.search(r"DOR Code:?\s*(\d+)\s*-\s*([A-Z][A-Za-z /]+?)(?=\s+(?:Neighborhood|Millage|Map ID|Subdivision|Legal|Value)|$)", full)
    if m:
        use_code, use_desc = m.group(1), _clean(m.group(2))

    # ── value summary ──────────────────────────────────────────────────── #
    def _kvtable(needle):
        t = _find(soup, lambda tb: needle in tb.get_text())
        kv = {}
        if t:
            for r in _rows(t):
                if len(r) >= 2:
                    kv[r[0]] = r[1]
        return kv
    vs = _kvtable("Total Just Value")
    ts = _kvtable("Total Taxable Value")
    values = ValueSummary(
        total_building_value_certified=_money(vs.get("Total Building Value")),
        total_building_value_progress="",
        extra_feature_value_certified=_money(vs.get("Total XF Value")),
        extra_feature_value_progress="",
        land_value_market_certified=_money(vs.get("Total Land Value")),
        land_value_market_progress="",
        just_value_certified=_money(vs.get("Total Just Value")), just_value_progress="",
        assessed_value_certified=_money(ts.get("Total Assessed (Capped) Value")),
        assessed_value_progress="",
        taxable_value_certified=_money(ts.get("Total Taxable Value")),
    )

    # ── building: Element table + subareas + AYB ───────────────────────── #
    el: dict[str, str] = {}
    et = _find(soup, lambda tb: [_clean(c.get_text()) for c in tb.find_all("th")][:3]
               == ["Element", "Code", "Description"])
    if et:
        for r in _rows(et):
            if len(r) >= 2 and r[0] != "Element":
                el[r[0]] = r[2] if len(r) > 2 and r[2] else r[1]

    gross = heated = ""
    sat = _find(soup, lambda tb: "Adjusted Area" in tb.get_text() and "Gross Area" in tb.get_text())
    if sat:
        for r in _rows(sat):
            if r and r[0].lower().startswith("total"):
                gross = re.sub(r"[^\d]", "", r[1]) if len(r) > 1 else ""
                heated = re.sub(r"[^\d]", "", r[3]) if len(r) > 3 else ""

    year = ""
    bm = re.search(r"Building\s+1.*?Repl Cost New[^$]*\$[\d,]+\s+((?:19|20)\d{2})", full)
    if not bm:
        bm = re.search(r"\$[\d,]+\s+((?:19|20)\d{2})\s+\d", full)
    if bm:
        year = bm.group(1)

    buildings: list[BuildingDetail] = []
    if el or year:
        buildings.append(BuildingDetail(
            building_number=1, site_address=site_address,
            building_type=use_desc, year_built=year,
            building_value=values.total_building_value_certified,
            stories="", bedrooms=re.sub(r"\..*$", "", _clean(el.get("Bedrooms"))),
            baths="",   # Highlands publishes Bath Fixtures (count), not bath count
            gross_area=gross, heated_area=heated, effective_area=heated,
            exterior_wall=_clean(el.get("Exterior Wall")),
            roof_structure=_clean(el.get("Roof Structure")),
            roofing_cover=_clean(el.get("Roof Cover")),
            interior_wall=_clean(el.get("Interior Wall")),
            flooring=_clean(el.get("Interior Flooring")),
            heating_fuel=_clean(el.get("Heating Fuel")),
            heating_type=_clean(el.get("Heating Type")),
            air_conditioning=_clean(el.get("Air Cond. Type")),
        ))

    # ── sales (two-row header; data rows are 9 td cells:
    #    Book|Page|Month|Year|TypeInst|Qual|Vac/Imp|ReasonCode|Price) ─────── #
    sales: list[SaleRecord] = []
    salet = _find(soup, lambda tb: "Sale Price" in tb.get_text() and "Book" in tb.get_text())
    if salet:
        for tr in salet.find_all("tr"):
            tds = [_clean(c.get_text(" ", strip=True)) for c in tr.find_all("td")]
            if len(tds) < 8:
                continue
            book, page, month, year = tds[0], tds[1], tds[2], tds[3]
            deed, q, vi = tds[4], tds[5], tds[6]
            price = tds[8] if len(tds) > 8 else tds[-1]
            date = f"{month}/{year}" if (month and year) else _clean(year)
            sales.append(SaleRecord(
                book_page=f"{book}/{page}" if (book and page) else "",
                sale_date=date, sale_price=_money(price), deed_type=deed,
                qualified=("Q" if q.upper().startswith("Q") else ("U" if q else "")),
                vacant_improved=("I" if vi.upper().startswith("I") else ("V" if vi else ""))))

    # ── extra features ─────────────────────────────────────────────────── #
    feats: list[BuildingFeature] = []
    ft = _find(soup, lambda tb: [_clean(c.get_text()) for c in tb.find_all("th")][:2]
               == ["Code", "Descr"] and "Zone" not in tb.get_text())
    if ft:
        for r in _rows(ft):
            if len(r) >= 2 and r[0] != "Code":
                feats.append(BuildingFeature(
                    line=str(len(feats) + 1), feature_code=r[0],
                    description=r[1], building="", length="", width="",
                    total_units=r[2] if len(r) > 2 else "", value=""))

    # ── land ───────────────────────────────────────────────────────────── #
    land: list[LandRecord] = []
    lt = _find(soup, lambda tb: "LandUnits" in tb.get_text() and "UnitType" in tb.get_text())
    if lt:
        hdr = [_clean(c.get_text()) for c in lt.find_all("th")]
        for tr in lt.find_all("tr"):
            r = [_clean(c.get_text(" ", strip=True)) for c in tr.find_all("td")]
            if len(r) < 2:
                continue
            d = dict(zip(hdr, r))
            land.append(LandRecord(
                line=str(len(land) + 1), code=_clean(d.get("Code")),
                use_description=_clean(d.get("Descr")), zoning=_clean(d.get("Zone")),
                front=_clean(d.get("Front")), depth=_clean(d.get("Depth")),
                category="", land_units=_clean(d.get("LandUnits")),
                land_type=_clean(d.get("UnitType")), land_value=""))

    legal = ""
    m = re.search(r"Legal Description:?\s*(.*?)\s*(?:Value Summary|Sales|Buildings|$)", full)
    if m:
        legal = _clean(m.group(1))[:300]

    return PropertyRecord(
        re_number=parcel or _clean(parcel_id), owner_name=owner,
        mailing_address=mail_address, mailing_city_state_zip=mail_csz,
        site_address=site_address, site_city_state_zip=site_csz,
        tax_district="",
        property_use_code=use_code, property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code="", subdivision_name="",
        total_area="",
        legal_description=[legal] if legal else [],
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number=_clean(parcel_id),
        values=values, sales_history=sales, extra_features=feats,
        land_records=land, buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )


def extract_result_parcels(html: str, cap: int = 12) -> list[str]:
    """ParcelIDs from a Highlands search results table (href to /Search/Parcel/X
    or a relative href to the dense parcel id)."""
    out: list[str] = []
    for m in re.finditer(r'href="(?:/Search/Parcel/)?(\d[\dA-Za-z]{14,21})"', html):
        pid = m.group(1)
        if pid not in out:
            out.append(pid)
        if len(out) >= cap:
            break
    return out
