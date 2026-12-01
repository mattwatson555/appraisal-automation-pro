"""
Baker County (bakerpa.com) record parser
========================================
Older GrizzlyLogic-style site, but its own markup. Record page
(propertydetails.php?parcel=PIN) structure:

  <h4 class="parcel_num">Parcel ID: <span class="colorparcel">PIN</span></h4>

  Owner & Property Information / Value Information — repeated rows:
      <div class="row mailingadd">
        <span class="subhead">Label:</span>            (subhead_val in values)
        <div class="mailwrapper"> <span>value</span> ... </div>
      </div>
  Owner names: <span class="namespan">NAME1<br>NAME2</span>
  Mailing: street <span> + <div class="citystz">CITY, ST zip</div>
  NOTE: the site emits the malformed entity "&nbsp" (no semicolon);
  html.parser converts it to \xa0, which _clean() normalizes.

  Building Information — plain <table class="attr_table">:
      # | Desc. | Yr Built | Yr Effective | Heated Area | Effective Area | Value
      (or <span class="noresults">**There are no buildings...**</span>)
  Extra Features — table or noresults message.
  Recents Sales and Transactions:
      # | Date of Sale (ISO) | Instrument Type | Qualification Code |
      Vac/Imp? | OR Book | OR Page | Price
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
    s = (s or "").replace("\u00a0", " ")
    # bakerpa.com emits the malformed entity "&nbsp" (often without semicolon)
    s = s.replace("&nbsp;", " ").replace("&nbsp", " ")
    return re.sub(r"\s+", " ", s).strip()


def _iso_to_us(date: str) -> str:
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", date or "")
    if not m:
        return date or ""
    y, mo, d = m.groups()
    return f"{int(mo)}/{int(d)}/{y}"


def _label_rows(soup) -> dict[str, "object"]:
    """All mailingadd rows -> {label_lower: mailwrapper Tag}."""
    out = {}
    for row in soup.find_all("div", class_="mailingadd"):
        lab = row.find("span", class_=re.compile(r"^subhead(_val)?$"))
        wrap = row.find("div", class_="mailwrapper")
        if lab is None or wrap is None:
            continue
        key = _clean(lab.get_text(" ", strip=True)).rstrip(":").lower()
        if key:
            out.setdefault(key, wrap)
    return out


def _wrap_text(rows: dict, *aliases: str) -> str:
    for a in aliases:
        for key, wrap in rows.items():
            if a in key:
                return _clean(wrap.get_text(" ", strip=True))
    return ""


def _table_by_headers(soup, *needles: str):
    for tbl in soup.find_all("table"):
        first = tbl.find("tr")
        if first is None:
            continue
        hdr = " | ".join(_clean(th.get_text(" ", strip=True)).lower()
                         for th in first.find_all("th"))
        if all(n in hdr for n in needles):
            return tbl, [_clean(th.get_text(" ", strip=True)).lower()
                         for th in first.find_all("th")]
    return None, []


def parse_baker_record(html: str, source_url: str = "") -> PropertyRecord:
    soup = BeautifulSoup(html, "html.parser")
    rows = _label_rows(soup)

    pin = ""
    pn = soup.find("span", class_="colorparcel")
    if pn is not None:
        pin = _clean(pn.get_text(strip=True))
    else:
        h = soup.find(string=re.compile(r"Parcel ID:"))
        if h:
            pin = _clean(str(h)).split("Parcel ID:")[-1].strip()

    # Owner (multi-line namespan)
    owner = ""
    ns = soup.find("span", class_="namespan")
    if ns is not None:
        owner = ", ".join(_clean(x) for x in ns.get_text("\n", strip=True).split("\n") if _clean(x))

    # Mailing
    mail_addr = mail_csz = ""
    mw = rows.get("mailing address")
    if mw is not None:
        csz = mw.find("div", class_="citystz")
        mail_csz = _clean(csz.get_text(" ", strip=True)) if csz is not None else ""
        st = mw.find("span")
        mail_addr = _clean(st.get_text(" ", strip=True)) if st is not None else ""

    # Site address: street and city are separated by (malformed) &nbsp entities:
    # "13950 TONY GIVENS RD&nbspSANDERSON,&nbspFL" — split on those markers
    # BEFORE whitespace-cleaning destroys the signal.
    site_addr = site_csz = ""
    sw = None
    for key, wrap in rows.items():
        if "site address" in key:
            sw = wrap
            break
    if sw is not None:
        raw = sw.get_text(" ", strip=True)
        raw = (raw.replace("\u00a0", "\x00")
                  .replace("&nbsp;", "\x00").replace("&nbsp", "\x00"))
        parts = [p.strip() for p in raw.split("\x00") if p.strip()]
        if len(parts) >= 2:
            site_addr = _clean(parts[0])
            site_csz = _clean(" ".join(parts[1:]))
        elif parts:
            site_addr = _clean(parts[0])

    # Use: "0200 - MOBILE HOME"
    use_raw = _wrap_text(rows, "property use")
    use_code, use_desc = "", use_raw
    m = re.match(r"(\w+)\s*-\s*(.+)$", use_raw)
    if m:
        use_code, use_desc = m.group(1), _clean(m.group(2))

    legal = _wrap_text(rows, "brief legal")

    values = ValueSummary(
        total_building_value_certified=_wrap_text(rows, "building value"),
        total_building_value_progress="",
        extra_feature_value_certified=_wrap_text(rows, "extra feat"),
        extra_feature_value_progress="",
        land_value_market_certified=_wrap_text(rows, "land value"),
        land_value_market_progress="",
        just_value_certified=_wrap_text(rows, "total just"),
        just_value_progress="",
        assessed_value_certified=_wrap_text(rows, "assessed value-non school", "assessed value-county"),
        assessed_value_progress="",
        taxable_value_certified=_wrap_text(rows, "taxable value-county"),
    )

    # Buildings
    buildings: list[BuildingDetail] = []
    btbl, bhdr = _table_by_headers(soup, "desc", "yr built", "heated")
    if btbl is not None:
        def bcol(row, *needles):
            for n in needles:
                for i, h in enumerate(bhdr):
                    if n in h and i < len(row):
                        return row[i]
            return ""
        for tr in btbl.find_all("tr")[1:]:
            c = [_clean(td.get_text(" ", strip=True)) for td in tr.find_all("td")]
            if not any(c):
                continue
            buildings.append(
                BuildingDetail(
                    building_number=len(buildings) + 1,
                    site_address=site_addr,
                    building_type=bcol(c, "desc"),
                    year_built=bcol(c, "yr built"),
                    building_value=bcol(c, "value"),
                    stories="", bedrooms="", baths="",
                    gross_area="",
                    heated_area=bcol(c, "heated"),
                    effective_area=bcol(c, "effective area"),
                    exterior_wall="", roof_structure="", roofing_cover="",
                    interior_wall="", flooring="",
                    heating_fuel="", heating_type="", air_conditioning="",
                )
            )

    # Extra features (table shape unseen-populated; defensive header map)
    feats: list[BuildingFeature] = []
    xtbl, xhdr = _table_by_headers(soup, "desc", "value")
    if xtbl is not None and xtbl is not btbl and not any("yr built" in h for h in xhdr) \
            and not any("instrument" in h for h in xhdr):
        def xcol(row, *needles):
            for n in needles:
                for i, h in enumerate(xhdr):
                    if n in h and i < len(row):
                        return row[i]
            return ""
        for i, tr in enumerate(xtbl.find_all("tr")[1:]):
            c = [_clean(td.get_text(" ", strip=True)) for td in tr.find_all("td")]
            if not any(c):
                continue
            feats.append(
                BuildingFeature(
                    line=str(i + 1),
                    feature_code=xcol(c, "code"),
                    description=xcol(c, "desc"),
                    building="",
                    length=xcol(c, "length"),
                    width=xcol(c, "width"),
                    total_units=xcol(c, "unit"),
                    value=xcol(c, "value"),
                )
            )

    # Sales
    sales: list[SaleRecord] = []
    stbl, shdr = _table_by_headers(soup, "date of sale", "instrument")
    if stbl is not None:
        def scol(row, *needles):
            for n in needles:
                for i, h in enumerate(shdr):
                    if n in h and i < len(row):
                        return row[i]
            return ""
        for tr in stbl.find_all("tr")[1:]:
            c = [_clean(td.get_text(" ", strip=True)) for td in tr.find_all("td")]
            if len(c) < 4 or not any(c):
                continue
            book, page = scol(c, "or book"), scol(c, "or page")
            sales.append(
                SaleRecord(
                    book_page=f"{book}/{page}" if (book or page) else "",
                    sale_date=_iso_to_us(scol(c, "date of sale")),
                    sale_price=scol(c, "price"),
                    deed_type=scol(c, "instrument"),
                    qualified=scol(c, "qualification"),
                    vacant_improved=scol(c, "vac/imp")[:1],
                )
            )
        sales.sort(key=lambda s: datetime.strptime(s.sale_date, "%m/%d/%Y")
                   if re.match(r"\d+/\d+/\d{4}$", s.sale_date) else datetime.min,
                   reverse=True)

    return PropertyRecord(
        re_number=pin,
        owner_name=owner,
        mailing_address=mail_addr,
        mailing_city_state_zip=mail_csz,
        site_address=site_addr,
        site_city_state_zip=site_csz,
        tax_district=_wrap_text(rows, "taxing district"),
        property_use_code=use_code,
        property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code="",
        subdivision_name="",
        total_area=_wrap_text(rows, "land size"),
        legal_description=[legal] if legal else [],
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number=_wrap_text(rows, "map number"),
        values=values,
        sales_history=sales,
        extra_features=feats,
        land_records=[],
        buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )
