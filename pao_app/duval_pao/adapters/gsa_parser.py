"""
GSA Corp (Government Software Assurance) record parser
======================================================
Parses parcel pages from the GSA records-search platform
({county}-search.gsacorp.io, county-branded as e.g. search.ncpafl.com).
First Florida county on it: Nassau.

The page is clean semantic HTML, anchored on headings:

    <h1>Parcel <display PIN></h1>
    <h2>Owners</h2>            div.ownership: NAME<br>... <p>street<br>CSZ</p>
    <h2>Parcel Summary</h2>    th/td table: Situs Address, Use Code, Tax District,
                               Acreage, Section/Township/Range, Subdivision, Exemptions
    <h2>Short Legal</h2>       <br>-separated lines
    <h2>Values</h2>            transposed table; year columns, latest = LAST column
    <h2>...Sales History</h2>  rows [deed+book/page, ISO date, Q/U, V/I, $, grantor, grantee]
    <h2>Buildings</h2>         per-building: <h3>Building # N, Section #, id, TYPE</h3>
                               mini-table [Heated Sq Ft, Year Built, Value]
                               <h4>Structural Elements</h4> rows [abbr, name, code, details]
                               (Bedrooms/Bathrooms/Stories carry the value in the CODE col)
                               <h4>Sub Areas</h4> rows [type, gross, %, adjusted]
    <h2>Extra Features</h2>    [Code, Desc, Length, Width, Units, Unit Price, AYB, %Good, Final Value]
    <h2>Land Lines</h2>        [Code, Desc, Zone, Front, Depth, Units, Rate/Unit, Acreage, Adj, Value]

This is the richest custom platform so far: PAO-sourced bedrooms, bathrooms,
roof, AC, heating, stories — all mapped straight into BuildingDetail.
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


def _h2_section(soup, title_re: str):
    for h in soup.find_all("h2"):
        if re.search(title_re, h.get_text(" ", strip=True), re.I):
            return h
    return None


def _table_after(h):
    """First <table> following heading h (within or after its container)."""
    n = h
    for _ in range(8):
        n = n.find_next("table")
        if n is not None:
            return n
        break
    return None


def _iso_to_us(date: str) -> str:
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", date or "")
    if not m:
        return date or ""
    y, mo, d = m.groups()
    return f"{int(mo)}/{int(d)}/{y}"


def _num_clean(s: str) -> str:
    """'3.00' -> '3', '2.' -> '2', '2.50' -> '2.5'."""
    s = _clean(s)
    if re.fullmatch(r"\d+(\.\d*)?", s):
        f = float(s)
        return str(int(f)) if f == int(f) else str(f)
    return s


# ── Sections ──────────────────────────────────────────────────────────── #

def _parse_owner(soup) -> tuple[str, str, str]:
    div = soup.find("div", class_="ownership")
    if div is None:
        h = _h2_section(soup, r"^Owners$")
        div = h.find_next("div") if h else None
    if div is None:
        return "", "", ""
    p = div.find("p")
    if p is not None:
        mail_lines = [_clean(x) for x in p.get_text("\n", strip=True).split("\n") if _clean(x)]
        owner_text = div.get_text("\n", strip=True).replace(p.get_text("\n", strip=True), "")
    else:
        mail_lines = []
        owner_text = div.get_text("\n", strip=True)
    owners = [_clean(x) for x in owner_text.split("\n") if _clean(x)]
    owner = ", ".join(owners)
    mail_addr = " ".join(mail_lines[:-1]) if len(mail_lines) >= 2 else (mail_lines[0] if mail_lines else "")
    mail_csz = mail_lines[-1] if len(mail_lines) >= 2 else ""
    return owner, mail_addr, mail_csz


def _parse_summary(soup) -> dict:
    out: dict[str, str] = {}
    h = _h2_section(soup, r"^Parcel Summary$")
    tbl = _table_after(h) if h else None
    if tbl is None:
        return out
    for tr in tbl.find_all("tr"):
        th, td = tr.find("th"), tr.find("td")
        if th is None or td is None:
            continue
        out[_clean(th.get_text(" ", strip=True)).lower()] = _clean(td.get_text(" ", strip=True))
    return out


def _parse_legal(soup) -> list[str]:
    h = _h2_section(soup, r"^(Short Legal|Legal Description)$")
    if h is None:
        return []
    sec = h.parent
    lines = [_clean(x) for x in sec.get_text("\n", strip=True).split("\n")]
    return [x for x in lines if x and not re.match(r"short legal|legal description", x, re.I)]


def _parse_values(soup) -> ValueSummary:
    h = _h2_section(soup, r"^Values$")
    tbl = _table_after(h) if h else None
    kv: dict[str, str] = {}
    if tbl is not None:
        body = tbl.find("tbody") or tbl
        for tr in body.find_all("tr"):
            th = tr.find("th")
            tds = tr.find_all("td")
            if th is None or not tds:
                continue
            label = _clean(th.get_text(" ", strip=True))
            label = re.sub(r"^\([+=\-]\)\s*", "", label)          # strip (+) (=) (-)
            label = re.sub(r"[*]+\s*$", "", label).strip().lower()  # strip footnote stars
            kv[label] = _clean(tds[-1].get_text(" ", strip=True))   # LAST col = latest year

    def get(*keys) -> str:
        for k in keys:
            for label, val in kv.items():
                if k in label:
                    return val
        return ""

    return ValueSummary(
        total_building_value_certified=get("improved value", "building value"),
        total_building_value_progress="",
        extra_feature_value_certified="",
        extra_feature_value_progress="",
        land_value_market_certified=get("land value"),
        land_value_market_progress="",
        just_value_certified=get("market value", "just value"),
        just_value_progress="",
        assessed_value_certified=get("county assessed", "assessed value"),
        assessed_value_progress="",
        taxable_value_certified=get("county taxable", "taxable value"),
    )


def _parse_sales(soup) -> list[SaleRecord]:
    out: list[SaleRecord] = []
    h = _h2_section(soup, r"Sales History$")
    tbl = _table_after(h) if h else None
    if tbl is None:
        return out
    body = tbl.find("tbody") or tbl
    for tr in body.find_all("tr"):
        cells = [_clean(td.get_text(" ", strip=True)) for td in tr.find_all("td")]
        if len(cells) < 5:
            continue
        deed, book_page = "", ""
        m = re.match(r"([A-Z0-9]{1,4})\s+([\d]+\s*/\s*[\d]+)", cells[0])
        if m:
            deed, book_page = m.group(1), m.group(2).replace(" ", "")
        else:
            book_page = cells[0]
        date = next((c for c in cells if re.match(r"\d{4}-\d{2}-\d{2}", c)), "")
        price = next((c for c in cells if c.startswith("$")), "")
        qual = next((c for c in cells if c in ("Q", "U")), "")
        vi_word = next((c for c in cells if c in ("Vacant", "Improved")), "")
        out.append(
            SaleRecord(
                book_page=book_page,
                sale_date=_iso_to_us(date),
                sale_price=price,
                deed_type=deed,
                qualified=qual,
                vacant_improved=vi_word[:1],  # Improved->I, Vacant->V
            )
        )
    return out


def _parse_buildings(soup, situs: str) -> list[BuildingDetail]:
    out: list[BuildingDetail] = []
    h2 = _h2_section(soup, r"^Buildings$")
    if h2 is None:
        return out
    sec = h2.parent
    for h3 in sec.find_all("h3"):
        head = _clean(h3.get_text(" ", strip=True))
        if not head.lower().startswith("building"):
            continue
        m = re.search(r"Building\s*#\s*(\d+)", head, re.I)
        bnum = int(m.group(1)) if m else len(out) + 1
        btype = head.split(",")[-1].strip() if "," in head else ""

        heated = year = bval = ""
        mini = h3.find_next("table")
        if mini is not None:
            hdr = [_clean(th.get_text(" ", strip=True)).lower()
                   for th in (mini.find("thead") or mini).find_all("th")]
            row = (mini.find("tbody") or mini).find_all("tr")
            row = [_clean(td.get_text(" ", strip=True)) for td in row[0].find_all("td")] if row else []
            for i, name in enumerate(hdr):
                if i >= len(row):
                    break
                if "heated" in name:
                    heated = row[i]
                elif "year" in name:
                    year = row[i]
                elif "value" in name:
                    bval = row[i]

        se: dict[str, tuple[str, str]] = {}
        se_h = next((x for x in h3.find_all_next(["h3", "h4"])
                     if x.name == "h4" and "structural" in x.get_text().lower()), None)
        if se_h is not None:
            tbl = se_h.find_next("table")
            if tbl is not None:
                for tr in (tbl.find("tbody") or tbl).find_all("tr"):
                    c = [_clean(td.get_text(" ", strip=True)) for td in tr.find_all("td")]
                    if len(c) >= 3:
                        name = c[1].lower()
                        code = c[2]
                        detail = c[3] if len(c) > 3 else ""
                        if name not in se:        # keep first (e.g. first Flooring line)
                            se[name] = (code, detail)

        def sev(name_part: str, want_code: bool = False) -> str:
            for name, (code, detail) in se.items():
                if name_part in name:
                    return code if want_code or not detail else detail
            return ""

        gross_total = eff_total = 0
        sa_h = next((x for x in h3.find_all_next(["h3", "h4"])
                     if x.name == "h4" and "sub area" in x.get_text().lower()), None)
        if sa_h is not None:
            tbl = sa_h.find_next("table")
            if tbl is not None:
                for tr in (tbl.find("tbody") or tbl).find_all("tr"):
                    c = [_clean(td.get_text(" ", strip=True)) for td in tr.find_all("td")]
                    if len(c) >= 4:
                        try:
                            gross_total += int(c[1].replace(",", "") or 0)
                            eff_total += int(c[3].replace(",", "") or 0)
                        except ValueError:
                            pass

        out.append(
            BuildingDetail(
                building_number=bnum,
                site_address=situs,
                building_type=btype,
                year_built=year,
                building_value=bval,
                stories=_num_clean(sev("stories", want_code=True)),
                bedrooms=_num_clean(sev("bedrooms", want_code=True)),
                baths=_num_clean(sev("bathrooms", want_code=True)),
                gross_area=str(gross_total) if gross_total else "",
                heated_area=heated,
                effective_area=str(eff_total) if eff_total else "",
                exterior_wall=sev("exterior wall"),
                roof_structure=sev("roof structure"),
                roofing_cover=sev("roof cover"),
                interior_wall=sev("interior wall"),
                flooring=sev("flooring"),
                heating_fuel="",
                heating_type=sev("heating"),
                air_conditioning=sev("air conditioning"),
            )
        )
    return out


def _parse_extra_features(soup) -> list[BuildingFeature]:
    out: list[BuildingFeature] = []
    h = _h2_section(soup, r"^Extra Features$")
    tbl = _table_after(h) if h else None
    if tbl is None:
        return out
    hdr = [_clean(th.get_text(" ", strip=True)).lower()
           for th in (tbl.find("thead") or tbl).find_all("th")]

    def col(row, *needles):
        for n in needles:
            for i, hname in enumerate(hdr):
                if n in hname and i < len(row):
                    return row[i]
        return ""

    for i, tr in enumerate((tbl.find("tbody") or tbl).find_all("tr")):
        row = [_clean(td.get_text(" ", strip=True)) for td in tr.find_all("td")]
        if not any(row):
            continue
        out.append(
            BuildingFeature(
                line=str(i + 1),
                feature_code=col(row, "code"),
                description=col(row, "desc"),
                building="",
                length=col(row, "length"),
                width=col(row, "width"),
                total_units=col(row, "units"),
                value=col(row, "final value", "value"),
            )
        )
    return out


def _parse_land(soup) -> list[LandRecord]:
    out: list[LandRecord] = []
    h = _h2_section(soup, r"^(Land Lines|Land Breakdown)$")
    tbl = _table_after(h) if h else None
    if tbl is None:
        return out
    hdr = [_clean(th.get_text(" ", strip=True)).lower()
           for th in (tbl.find("thead") or tbl).find_all("th")]

    def col(row, *needles):
        for n in needles:
            for i, hname in enumerate(hdr):
                if n in hname and i < len(row):
                    return row[i]
        return ""

    for i, tr in enumerate((tbl.find("tbody") or tbl).find_all("tr")):
        row = [_clean(td.get_text(" ", strip=True)) for td in tr.find_all("td")]
        if not any(row):
            continue
        rate = col(row, "rate")
        land_type = rate.rsplit("/", 1)[-1].strip() if "/" in rate else ""
        out.append(
            LandRecord(
                line=str(i + 1),
                code=col(row, "code"),
                use_description=col(row, "desc"),
                zoning=col(row, "zone"),
                front=col(row, "front"),
                depth=col(row, "depth"),
                category="",
                land_units=col(row, "units"),
                land_type=land_type,
                land_value=col(row, "value"),
            )
        )
    return out


# ── Entry point ───────────────────────────────────────────────────────── #

def parse_gsa_record(html: str, source_url: str = "") -> PropertyRecord:
    soup = BeautifulSoup(html, "html.parser")

    pin = ""
    h1 = soup.find("h1")
    if h1 is not None:
        m = re.search(r"Parcel\s+(.+)$", _clean(h1.get_text(" ", strip=True)))
        if m:
            pin = m.group(1).strip()

    owner, mail_addr, mail_csz = _parse_owner(soup)
    summary = _parse_summary(soup)

    use = summary.get("use code", "")
    use_code, use_desc = "", use
    if ":" in use:
        use_code, use_desc = [x.strip() for x in use.split(":", 1)]

    situs = summary.get("situs address", "")
    sales = _parse_sales(soup)
    buildings = _parse_buildings(soup, situs)

    return PropertyRecord(
        re_number=pin,
        owner_name=owner,
        mailing_address=mail_addr,
        mailing_city_state_zip=mail_csz,
        site_address=situs,
        site_city_state_zip="",
        tax_district=summary.get("tax district", ""),
        property_use_code=use_code,
        property_use_desc=use_desc,
        num_buildings=str(len(buildings)) if buildings else "0",
        subdivision_code="",
        subdivision_name=summary.get("subdivision", ""),
        total_area=summary.get("acreage", ""),
        legal_description=_parse_legal(soup),
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number="",
        values=_parse_values(soup),
        sales_history=sales,
        extra_features=_parse_extra_features(soup),
        land_records=_parse_land(soup),
        buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )
