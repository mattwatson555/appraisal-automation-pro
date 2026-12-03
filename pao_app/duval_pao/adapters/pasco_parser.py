"""
Pasco County PAO parser (search.pascopa.com/parcel.aspx)
========================================================
Parses the plain-HTTP IIS/WebForms detail page (~80 KB). No ViewState.
Verified live June 2026.

Page anatomy:
  Header text — "Parcel ID <dashed>", "Classification 00100-Single Family",
    "Mailing Address <owner name> <street> <city, ST zip>",
    "Physical Address <site street, CITY, FL ZIP>",
    "Legal Description (First 200 characters) ... <legal>".
  Property value breakdown table — Just Value / Ag Land / Land / Building /
    Extra Features (label | amount).
  Taxable value comparison table — Assessed | Non-School | School, then
    Homestead Exemption, Additional Exemptions, Taxable Value (Non-School col).
  Land Detail table — Line|Use|Description|Neighborhood Code|Zoning|Units|Type|
    Price|Condition|Value.
  Building Information block (NOT a table — label-then-value run of text):
    Year Built, Stories, Exterior Wall 1, Roof Structure, Roof Cover,
    Interior Wall 1, Flooring 1, Fuel, Heat, A/C, Baths.  NO BEDROOMS published.
  Sub Lines table — Line|Code|Description|Sq. Feet|Value; the BAS01 / "LIVING
    AREA" row is living_sf, sum of all Sq. Feet rows is gross_sf.
  Extra Features table — Line|Code|Description|Year|Units|Value.
  Sales History table — Month/Year|Book/Page|Type|DOR Code|Conditions|Amount;
    Conditions I/V = improved/vacant.  IGNORE a "Previous Owner:" line above it.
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
        try:
            if pred(tbl):
                return tbl
        except Exception:
            continue
    return None


def _kvtable(soup, needle):
    """Two-column label/value table containing ``needle``."""
    t = _find(soup, lambda tb: needle in tb.get_text())
    kv = {}
    if t:
        for r in _rows(t):
            if len(r) >= 2:
                kv[r[0]] = r[1]
    return kv


def parse_pasco_record(html: str, parcel_id: str = "", source_url: str = "") -> PropertyRecord:
    soup = BeautifulSoup(html, "html.parser")
    full = _clean(soup.get_text(" ", strip=True))

    # ── parcel id (formatted) ──────────────────────────────────────────── #
    parcel = ""
    m = re.search(r"Parcel ID\s+([\d-]{10,30})", full)
    if m:
        parcel = _clean(m.group(1)).rstrip("-")

    # ── classification / property use ──────────────────────────────────── #
    use_code = use_desc = ""
    m = re.search(r"Classification\s+(\d+)\s*-\s*(.+?)\s+(?:Mailing Address|Card)", full)
    if m:
        use_code, use_desc = m.group(1), _clean(m.group(2))

    # ── physical (site) address (parsed first; gives us the city name) ──── #
    site_address = site_csz = site_city = ""
    m = re.search(r"Physical Address\s+(.*?)\s+(?:Legal Description|Property value|Just Value)", full)
    if m:
        site = _clean(m.group(1))
        sm = re.search(r"^(.*?),\s*([A-Za-z .]+),\s*([A-Z]{2})\s+(\d{5}(?:-\d{4})?)\s*$", site)
        if sm:
            site_address = _clean(sm.group(1))
            site_city = _clean(sm.group(2))
            site_csz = f"{site_city}, {sm.group(3)} {sm.group(4)}"
        else:
            site_address = site

    # ── owner / mailing address ────────────────────────────────────────── #
    # Block is "<OWNER NAME> <street...> <CITY>, <ST> <ZIP>" with no delimiter
    # between owner/street/city. Peel the trailing "<CITY>, ST ZIP", then split
    # the head at the first street-number run; the city in the head equals the
    # physical-address city when they match (common for homesteaded parcels).
    owner = mail_address = mail_csz = ""
    m = re.search(r"Mailing Address\s+(.*?)\s+Physical Address", full)
    if m:
        block = _clean(m.group(1))
        zm = re.search(r"^(.*?),\s*([A-Z]{2})\s+(\d{5}(?:-\d{4})?)\s*$", block)
        if zm:
            head = _clean(zm.group(1))
            st, zc = zm.group(2), zm.group(3)
            city = ""
            # peel a known city off the tail if it matches the physical city
            if site_city and head.upper().endswith(site_city.upper()):
                city = head[len(head) - len(site_city):].strip()
                head = head[: len(head) - len(site_city)].strip()
            # split owner from street at the first street-number run
            sm = re.search(r"^(.*?)\s+(\d.*)$", head)
            if sm:
                owner = _clean(sm.group(1))
                mail_address = _clean(sm.group(2))
            else:
                owner = head
            if not city:
                # no physical-city match: last 1-2 capitalized tokens of street tail
                cm = re.search(r"^(.*?)\s+([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)?)$", mail_address)
                if cm:
                    mail_address, city = _clean(cm.group(1)), _clean(cm.group(2))
            mail_csz = f"{city}, {st} {zc}" if city else f"{st} {zc}"
        else:
            owner = block

    # ── legal description ──────────────────────────────────────────────── #
    legal = ""
    m = re.search(
        r"Legal Description.*?characters\)\s*(.*?)\s*(?:Jurisdiction|Property value|Just Value|Land Detail)",
        full,
    )
    if m:
        legal = _clean(m.group(1))
        # drop the boilerplate "See Plat ... [PDF]" prefix if present
        legal = re.sub(r"^See Plat for this Subdivision.*?\[PDF\]\s*", "", legal).strip()
        legal = legal[:300]

    # ── value breakdown ────────────────────────────────────────────────── #
    vbk = _kvtable(soup, "Just Value")
    just = _money(vbk.get("Just Value"))
    land_val = _money(vbk.get("Land"))
    bldg_val = _money(vbk.get("Building"))
    xf_val = _money(vbk.get("Extra Features"))

    # ── taxable value comparison (use Non-School / first amount column) ──── #
    assessed = taxable = ""
    tvt = _find(soup, lambda tb: "Assessed" in tb.get_text() and "Taxable Value" in tb.get_text())
    if tvt:
        for r in _rows(tvt):
            if r and r[0] == "Assessed" and len(r) >= 2:
                assessed = _money(r[1])
            elif r and r[0] == "Taxable Value" and len(r) >= 2:
                taxable = _money(r[1])

    values = ValueSummary(
        total_building_value_certified=bldg_val,
        total_building_value_progress="",
        extra_feature_value_certified=xf_val,
        extra_feature_value_progress="",
        land_value_market_certified=land_val,
        land_value_market_progress="",
        just_value_certified=just,
        just_value_progress="",
        assessed_value_certified=assessed,
        assessed_value_progress="",
        taxable_value_certified=taxable,
    )

    # ── building information (label-then-value text run) ────────────────── #
    def _bi(label, stop):
        mm = re.search(rf"{label}\s+(.*?)\s+(?:{stop})", full)
        return _clean(mm.group(1)) if mm else ""

    year = _bi("Year Built", r"Stories")
    stories = _bi("Stories", r"Exterior Wall")
    ext_wall = _bi("Exterior Wall 1", r"Exterior Wall 2|Roof Structure")
    roof_struct = _bi("Roof Structure", r"Roof Cover")
    roof_cover = _bi("Roof Cover", r"Interior Wall")
    int_wall = _bi("Interior Wall 1", r"Interior Wall 2|Flooring")
    flooring = _bi("Flooring 1", r"Flooring 2|Fuel|Heat")
    fuel = _bi("Fuel", r"Heat")
    heat = _bi("Heat", r"A/C|A / C")
    ac = _bi("A/C", r"Baths|Sub Lines")
    baths = _bi("Baths", r"Sub Lines|Extra Features")
    # year sanity
    ym = re.search(r"((?:18|19|20)\d{2})", year)
    year = ym.group(1) if ym else ""

    # ── sub lines: living_sf (BAS01 / LIVING AREA) + gross_sf (sum) ─────── #
    living = gross_n = 0
    slt = _find(soup, lambda tb: "Sub Lines" in tb.get_text()
                or [_clean(c.get_text()) for c in tb.find_all("th")][:5]
                == ["Line", "Code", "Description", "Sq. Feet", "Value"])
    if slt:
        for r in _rows(slt):
            if len(r) >= 4 and r[0].isdigit():
                sf = re.sub(r"[^\d]", "", r[3])
                sfn = int(sf) if sf else 0
                gross_n += sfn
                if r[1].upper().startswith("BAS") or "LIVING AREA" in r[2].upper():
                    living += sfn
    living_sf = str(living) if living else ""
    gross_sf = str(gross_n) if gross_n else ""

    buildings: list[BuildingDetail] = []
    if year or living_sf or ext_wall:
        buildings.append(BuildingDetail(
            building_number=1,
            site_address=site_address,
            building_type=use_desc,
            year_built=year,
            building_value=bldg_val,
            stories=stories,
            bedrooms="",  # Pasco publishes no bedroom count
            baths=baths,
            gross_area=gross_sf,
            heated_area=living_sf,
            effective_area=living_sf,
            exterior_wall=ext_wall,
            roof_structure=roof_struct,
            roofing_cover=roof_cover,
            interior_wall=int_wall,
            flooring=flooring,
            heating_fuel=fuel,
            heating_type=heat,
            air_conditioning=ac,
        ))

    # ── sales history ──────────────────────────────────────────────────── #
    sales: list[SaleRecord] = []
    salet = _find(soup, lambda tb: "Sales History" in tb.get_text()
                  or ("Month/Year" in tb.get_text() and "Book/Page" in tb.get_text()))
    if salet:
        for r in _rows(salet):
            if len(r) < 5 or not re.match(r"\d{1,2}/\d{4}", r[0]):
                continue
            date = r[0]
            bp = ""
            bm = re.search(r"Book\s+(\w+)\s*/\s*and\s*Page\s+(\w+)", r[1])
            if bm:
                bp = f"{bm.group(1)}/{bm.group(2)}"
            deed = r[2]
            cond = r[4] if len(r) > 4 else ""
            price = r[-1]
            sales.append(SaleRecord(
                book_page=bp,
                sale_date=date,
                sale_price=_money(price),
                deed_type=_clean(deed),
                qualified="",  # Pasco publishes no qualified/unqualified flag
                vacant_improved=("I" if cond.upper().startswith("I")
                                 else ("V" if cond.upper().startswith("V") else "")),
            ))

    # ── extra features ─────────────────────────────────────────────────── #
    feats: list[BuildingFeature] = []
    ft = _find(soup, lambda tb: "Extra Features" in tb.get_text()
               and [_clean(c.get_text()) for c in tb.find_all("th")][:6]
               == ["Line", "Code", "Description", "Year", "Units", "Value"])
    if ft:
        for r in _rows(ft):
            if len(r) >= 6 and r[0].isdigit():
                feats.append(BuildingFeature(
                    line=r[0], feature_code=r[1], description=r[2],
                    building="", length="", width="",
                    total_units=r[4], value=_money(r[5])))

    # ── land detail ────────────────────────────────────────────────────── #
    land: list[LandRecord] = []
    lt = _find(soup, lambda tb: "Land Detail" in tb.get_text()
               or ("Neighborhood Code" in tb.get_text() and "Zoning" in tb.get_text()
                   and "Units" in tb.get_text()))
    if lt:
        for r in _rows(lt):
            if len(r) >= 10 and r[0].isdigit():
                land.append(LandRecord(
                    line=r[0], code=r[1], use_description=r[2], zoning=r[4],
                    front="", depth="", category=r[3],
                    land_units=r[5], land_type=r[6], land_value=_money(r[9])))

    # Site area: gross_sf is the *building* gross area, not the lot, so it
    # must not go in total_area. Use the land line's units when they are
    # acreage or square feet (lot / front-foot units aren't an area).
    site_area = ""
    for ln in land:
        lt_up = (ln.land_type or "").strip().upper()
        units = re.sub(r"[^\d.]", "", ln.land_units or "")
        if not units:
            continue
        if lt_up in ("AC", "ACRE", "ACRES", "A"):
            site_area = f"{units} AC"
        elif lt_up in ("SF", "SQ FT", "SQFT", "S"):
            site_area = f"{units} SF"
        if site_area:
            break

    return PropertyRecord(
        re_number=parcel or _clean(parcel_id),
        owner_name=owner,
        mailing_address=mail_address,
        mailing_city_state_zip=mail_csz,
        site_address=site_address,
        site_city_state_zip=site_csz,
        tax_district="",
        property_use_code=use_code,
        property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code="",
        subdivision_name="",
        total_area=site_area,
        legal_description=[legal] if legal else [],
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number=_clean(parcel_id),
        values=values,
        sales_history=sales,
        extra_features=feats,
        land_records=land,
        buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )


def extract_result_parcels(html: str, cap: int = 12) -> list[str]:
    """19-char ParcelIDs from a Pasco search results page (parcel.aspx?parcel=X)."""
    out: list[str] = []
    for m in re.finditer(r"parcel\.aspx\?parcel=(\w{19})", html):
        pid = m.group(1)
        if pid not in out:
            out.append(pid)
        if len(out) >= cap:
            break
    return out
