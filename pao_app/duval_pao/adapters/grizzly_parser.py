"""
GrizzlyLogic /gis/ record parser
================================
Parses the parcel-detail HTML returned by the GrizzlyLogic platform's
``gisSideMenu_3_Details/showDetails/`` endpoint (POST tempPIN=<pin>).

Counties on this platform (Bradford, Union, Columbia, Suwannee, DeSoto,
Okeechobee, ...) all emit the same id-keyed structure:

    #gisDetails_OwnerContent   PIN / owner / mailing / Site: / Use: / Desc:
    #gisDetails_ValuesContent  (x2) label/value pairs (.gisLabels / .gisDetails_numeric)
    #gisDetails_SalesContent   rows [date, $price, book/page, deed, "V|I / Q|U"]
    #gisBuilding_Characteristics > table  [_, Desc, Year Blt, Heated SF, Actual SF, Value]
    #gisExtra_Features         > table  [Code, Desc, Year Blt, Value, Units, Dims]
    #gisLand_Breakdown         > table  [Code, Desc, Units, Adjustments, Eff Rate, Land Value]

Beds/baths are NOT exposed in this panel (only on the PDF property record
card), so they're left blank here and filled from Zillow downstream — same
as qPublic counties that omit them.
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

_NBSP = "\u00a0"


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace(_NBSP, " ")).strip()


def _cell_texts(tr) -> list[str]:
    return [_clean(td.get_text(" ", strip=True)) for td in tr.find_all("td")]


def _first_money(s: str) -> str:
    m = re.search(r"\$[\d,]+(?:\.\d{2})?", s or "")
    return m.group(0) if m else ""


# ── Owner / summary block ─────────────────────────────────────────────── #

def _parse_owner_block(soup) -> dict:
    out = {
        "pin": "", "owner": "", "mail_addr": "", "mail_csz": "",
        "site_addr": "", "site_city": "", "use_code": "", "use_desc": "",
        "acreage": "", "legal": "",
    }
    oc = soup.find(id="gisDetails_OwnerContent")
    if oc is None:
        return out

    for tr in oc.find_all("tr"):
        pin_td = tr.find("td", class_="gisDetails_PIN")
        if pin_td is not None and not out["pin"]:
            # " 04391-0-00200 (12158) WX HX HB " -> "04391-0-00200"
            raw = _clean(pin_td.get_text(" ", strip=True))
            out["pin"] = raw.split()[0] if raw else ""
            continue

        text = _clean(tr.get_text(" ", strip=True))
        if not text:
            continue
        low = text.lower()

        if low.startswith("site:"):
            site = text[5:].strip()
            # "1008 COLLEY RD, STARKE" -> addr + city (city may be absent)
            if "," in site:
                addr, city = site.rsplit(",", 1)
                out["site_addr"] = addr.strip()
                out["site_city"] = city.strip()
            else:
                out["site_addr"] = site
        elif low.startswith("use:"):
            use = text[4:].strip()
            # "SINGLE FAMILY (0100) | 0.63 AC"
            acre = ""
            if "|" in use:
                use, acre = use.split("|", 1)
            m = re.search(r"\(([\w\-\. ]{1,12})\)\s*$", use.strip())
            if m:
                out["use_code"] = m.group(1).strip()
                out["use_desc"] = use.strip()[: m.start()].strip()
            else:
                out["use_desc"] = use.strip()
            out["acreage"] = acre.strip()
        elif low.startswith("desc:"):
            out["legal"] = text[5:].strip()
        elif not out["owner"] and tr.find("b") is not None:
            out["owner"] = text
        elif out["owner"] and not out["mail_addr"] and not low.startswith(
            ("site:", "use:", "desc:")
        ):
            # Mailing block: lines separated by <br>; last line = city/state/zip
            td = tr.find("td")
            lines = [
                _clean(x) for x in td.get_text("\n", strip=True).split("\n") if _clean(x)
            ] if td is not None else []
            if len(lines) >= 2:
                out["mail_addr"] = " ".join(lines[:-1])
                out["mail_csz"] = lines[-1]
            elif len(lines) == 1:
                out["mail_addr"] = lines[0]
    return out


# ── Values ────────────────────────────────────────────────────────────── #

def _parse_values(soup) -> ValueSummary:
    kv: dict[str, str] = {}
    for tbl in soup.find_all(id="gisDetails_ValuesContent"):
        for tr in tbl.find_all("tr"):
            tds = tr.find_all("td")
            if len(tds) < 2:
                continue
            label = _clean(tds[0].get_text(" ", strip=True)).lower()
            kv[label] = _clean(tds[1].get_text(" ", strip=True))

    def get(*keys) -> str:
        for k in keys:
            for label, val in kv.items():
                if k in label:
                    return val
        return ""

    taxable_cell = get("total taxable", "taxable")
    m = re.search(r"county:\s*(\$[\d,]+)", taxable_cell, re.I)
    taxable = m.group(1) if m else _first_money(taxable_cell)

    return ValueSummary(
        total_building_value_certified=get("bldg", "building"),
        total_building_value_progress="",
        extra_feature_value_certified=get("xfob", "extra"),
        extra_feature_value_progress="",
        land_value_market_certified=get("mkt lnd", "market land", "land"),
        land_value_market_progress="",
        just_value_certified=get("just"),
        just_value_progress="",
        assessed_value_certified=get("assessed"),
        assessed_value_progress="",
        taxable_value_certified=taxable,
    )


# ── Sales ─────────────────────────────────────────────────────────────── #

def _parse_sales(soup) -> list[SaleRecord]:
    out: list[SaleRecord] = []
    tbl = soup.find(id="gisDetails_SalesContent")
    if tbl is None:
        return out
    for tr in tbl.find_all("tr"):
        cells = _cell_texts(tr)
        if len(cells) < 5 or not re.match(r"\d{1,2}/\d{1,2}/\d{4}", cells[0]):
            continue
        vi, qual = "", ""
        flags = cells[4].replace(" ", "")
        if "/" in flags:
            vi, qual = (flags.split("/", 1) + [""])[:2]
        out.append(
            SaleRecord(
                book_page=cells[2],
                sale_date=cells[0],
                sale_price=cells[1],
                deed_type=cells[3],
                qualified=qual,
                vacant_improved=vi,
            )
        )
    return out


# ── Generic id-keyed XFOB-style tables ────────────────────────────────── #

def _section_rows(soup, section_id: str) -> tuple[list[str], list[list[str]]]:
    """Header cells (lowercased) + data rows for one gisDetails_XFOB table."""
    sec = soup.find(id=section_id)
    if sec is None:
        return [], []
    tbl = sec.find(id="gisDetails_XFOB") or sec.find("table")
    if tbl is None:
        return [], []
    rows = tbl.find_all("tr")
    if not rows:
        return [], []
    header = [c.lower() for c in _cell_texts(rows[0])]
    data = [_cell_texts(tr) for tr in rows[1:]]
    data = [r for r in data if any(r)]
    return header, data


def _col(header: list[str], row: list[str], *needles: str) -> str:
    for n in needles:
        for i, h in enumerate(header):
            if n in h and i < len(row):
                return row[i]
    return ""


def _parse_buildings(soup, site_addr: str) -> list[BuildingDetail]:
    header, rows = _section_rows(soup, "gisBuilding_Characteristics")
    out: list[BuildingDetail] = []
    for i, row in enumerate(rows):
        desc = _col(header, row, "desc")
        year = _col(header, row, "year", "yr b", "yr.")
        if not (desc or year):
            continue
        out.append(
            BuildingDetail(
                building_number=i + 1,
                site_address=site_addr,
                building_type=desc,
                year_built=year,
                building_value=_col(header, row, "value"),
                stories="",
                bedrooms="",
                baths="",
                gross_area=_col(header, row, "actual", "act "),
                heated_area=_col(header, row, "heated", "htd"),
                effective_area="",
                exterior_wall="",
                roof_structure="",
                roofing_cover="",
                interior_wall="",
                flooring="",
                heating_fuel="",
                heating_type="",
                air_conditioning="",
            )
        )
    return out


def _parse_extra_features(soup) -> list[BuildingFeature]:
    header, rows = _section_rows(soup, "gisExtra_Features")
    out: list[BuildingFeature] = []
    for i, row in enumerate(rows):
        code = _col(header, row, "code")
        desc = _col(header, row, "desc")
        if not (code or desc):
            continue
        dims = _col(header, row, "dims")
        length = width = ""
        m = re.match(r"\s*([\d.]+)\s*x\s*([\d.]+)", dims.replace(_NBSP, " "))
        if m:
            length, width = m.group(1), m.group(2)
        out.append(
            BuildingFeature(
                line=str(i + 1),
                feature_code=code,
                description=desc.rstrip(", "),
                building="",
                length=length,
                width=width,
                total_units=_col(header, row, "units"),
                value=_col(header, row, "value"),
            )
        )
    return out


def _parse_land(soup) -> list[LandRecord]:
    header, rows = _section_rows(soup, "gisLand_Breakdown")
    out: list[LandRecord] = []
    for i, row in enumerate(rows):
        code = _col(header, row, "code")
        desc = _col(header, row, "desc")
        if not (code or desc):
            continue
        units = _col(header, row, "units")
        land_type = ""
        up = units.upper()
        if " AC" in f" {up}" or up.endswith("AC"):
            land_type = "AC"
        if " LT" in f" {up}":
            land_type = "LT"
        out.append(
            LandRecord(
                line=str(i + 1),
                code=code,
                use_description=desc,
                zoning="",
                front="",
                depth="",
                category="",
                land_units=units,
                land_type=land_type,
                land_value=_col(header, row, "land value", "value"),
            )
        )
    return out


# ── Entry point ───────────────────────────────────────────────────────── #

def parse_grizzly_record(html: str, source_url: str = "") -> PropertyRecord:
    soup = BeautifulSoup(html, "html.parser")

    o = _parse_owner_block(soup)
    sales = _parse_sales(soup)
    buildings = _parse_buildings(soup, o["site_addr"])

    site_csz = ""
    if o["site_city"]:
        site_csz = f"{o['site_city']}, FL"

    return PropertyRecord(
        re_number=o["pin"],
        owner_name=o["owner"],
        mailing_address=o["mail_addr"],
        mailing_city_state_zip=o["mail_csz"],
        site_address=o["site_addr"],
        site_city_state_zip=site_csz,
        tax_district="",
        property_use_code=o["use_code"],
        property_use_desc=o["use_desc"],
        num_buildings=str(len(buildings)) if buildings else "0",
        subdivision_code="",
        subdivision_name="",
        total_area=o["acreage"],
        legal_description=[o["legal"]] if o["legal"] else [],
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
