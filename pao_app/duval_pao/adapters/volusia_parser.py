"""
Volusia County PAO parser (vcpa.vcgov.org)
==========================================
The parcel summary page (`/parcel/summary/?altkey=…`) is server-rendered
HTML, but the property data only appears once the `acceptedNewDisclaimer`
cookie is set (otherwise the page renders a "Parcel Not Found" / disclaimer
stub).  Every section ships in BOTH a `.nomobile` (desktop) and `.mobile`
layout — this parser always scopes to `.nomobile` to avoid double-reading.

Layout cheatsheet
-----------------
Header (one outer row of two col-sm-6 columns):
    <div class="col-sm-5"><strong>LABEL:</strong></div>
    <div class="col-sm-7">VALUE</div>
  Labels: Alternate Key, Parcel ID, Township-Range-Section,
  Subdivision-Block-Lot, Physical Address, Owner(s),
  Mailing Address On File, Building Count, Neighborhood,
  Subdivision Name, Property Use, Tax District, <yr> Final Millage Rate,
  Homestead Property, Agriculture Classification, Short Description.

Property Values (`#section-values .nomobile`):
  one label col-sm-2 then one col-sm-2 per tax year (newest first):
  Tax Year / Valuation Method / Improvement Value / Land Value /
  Just/Market Value.  ("YYYY Working" = in-progress, "YYYY Final" =
  certified.)

Tax authorities (`#taxAuthority` rows) give Assessed + Taxable
(the Property Values block omits them).  Per row the $ cells are
[Just, Assessed, Ex/10CAP, Taxable, Estimated Taxes]; Assessed is uniform
across authorities so the first row is representative.

Building(s) (`Building(s) - …` heading, `col-sm-6 text-left` pairs in
`row parcel-content`): Style, Year Built, Total SFLA, # Stories,
# Bedrooms, Exterior Wall, Roof Cover, Roof Type, HVAC, and fixture-bath
counts (3-Fixture = full bath, 2-Fixture = half bath).

Land (`#section-land .nomobile`): header row then data rows —
# / Land Use / Ag / Type / Units / Acres / Sq Feet / FF / Depth / Rate /
Just Value.

Sales (`#section-sales .nomobile`): Book/Page / Instrument No (may be
absent on older deeds) / Sale Date / Deed Type / Qualified / Vacant or
Improved / Sale Price.
"""
from __future__ import annotations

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


def _money(s) -> str:
    raw = _clean(str(s)).replace("$", "").replace(",", "")
    if not raw or raw == "-":
        return ""
    try:
        return f"${int(round(float(raw))):,}"
    except (ValueError, TypeError):
        return _clean(str(s))


def _firstword(s: str) -> str:
    s = _clean(s)
    if not s:
        return ""
    return s.split()[0].rstrip("-").strip()


def _nomobile(node):
    if node is None:
        return None
    return node.find(class_="nomobile") or node


# ── header ─────────────────────────────────────────────────────────────── #

def parse_header(soup) -> dict:
    fields: dict[str, str] = {}
    for strong in soup.find_all("strong"):
        parent = strong.find_parent("div")
        if parent is None:
            continue
        if "col-sm-5" not in (parent.get("class") or []):
            continue  # header label/value pairs only
        label = _clean(strong.get_text()).rstrip(":")
        if not label:
            continue
        val = parent.find_next_sibling("div")
        if val is None:
            continue
        for a in val.find_all("a"):
            a.decompose()
        for br in val.find_all("br"):
            br.replace_with("\n")
        lines = [_clean(x) for x in val.get_text("\n").split("\n") if _clean(x)]
        if label not in fields:
            fields[label] = "\n".join(lines)
    return fields


# ── property values ────────────────────────────────────────────────────── #

def parse_value_columns(soup) -> list[dict]:
    sec = soup.find(id="section-values")
    if sec is None:
        return []
    nomob = _nomobile(sec)
    cols = nomob.find_all("div", class_="col-sm-2")
    if not cols:
        return []

    def coltext(c):
        for br in c.find_all("br"):
            br.replace_with("\n")
        return [_clean(x) for x in c.get_text("\n").split("\n") if _clean(x)]

    labels = [l.rstrip(":") for l in coltext(cols[0])]
    out: list[dict] = []
    for c in cols[1:]:
        vals = coltext(c)
        if len(labels) >= 3 and len(vals) >= len(labels):
            out.append(dict(zip(labels, vals)))
    return out


def parse_tax_assessed(soup) -> dict:
    ta = soup.find(id="taxAuthority")
    if ta is None:
        return {}
    row = ta.find("div", class_="row")
    if row is None:
        return {}
    cells = row.find_all("div", recursive=False)
    money = [_clean(c.get_text()) for c in cells if "$" in c.get_text()]
    # [Just, Assessed, Ex/10CAP, Taxable, Estimated Taxes]
    if len(money) >= 4:
        return {"just": _money(money[0]),
                "assessed": _money(money[1]),
                "taxable": _money(money[3])}
    return {}


def build_value_summary(soup) -> tuple[ValueSummary, str]:
    cols = parse_value_columns(soup)
    if not cols:
        return ValueSummary("", "", "", "", "", "", "", "", "", "", ""), ""
    cur = cols[0]
    year = _clean(cur.get("Tax Year", ""))
    tax = parse_tax_assessed(soup)
    vs = ValueSummary(
        total_building_value_certified=_money(cur.get("Improvement Value", "")),
        total_building_value_progress="",
        extra_feature_value_certified="",
        extra_feature_value_progress="",
        land_value_market_certified=_money(cur.get("Land Value", "")),
        land_value_market_progress="",
        just_value_certified=_money(cur.get("Just/Market Value", "")),
        just_value_progress="",
        assessed_value_certified=tax.get("assessed", ""),
        assessed_value_progress="",
        taxable_value_certified=tax.get("taxable", ""),
    )
    return vs, year


# ── buildings ──────────────────────────────────────────────────────────── #

_BLDG_FIELDS = {
    "Style", "Description", "Quality Grd", "Arch Design", "Year Built",
    "Total SFLA", "HVAC", "Heat Method", "Heat Source", "# Stories",
    "# Bedrooms", "Floor Type", "Wall Type", "Exterior Wall", "Foundation",
    "Roof Cover", "Roof Type", "FPL",
    "2 Fixture Baths", "3 Fixture Baths", "4 Fixture Baths",
    "5 Fixture Baths", "6 Fixture Baths",
}


def parse_buildings(soup, site_addr: str = "") -> list[BuildingDetail]:
    if soup.find(string=re.compile(r"Building\(s\)")) is None:
        return []
    card: dict[str, str] = {}
    for strong in soup.find_all("strong"):
        parent = strong.find_parent("div")
        if parent is None:
            continue
        if "col-sm-6" not in (parent.get("class") or []):
            continue
        label = _clean(strong.get_text()).rstrip(":")
        if label not in _BLDG_FIELDS:
            continue
        val = parent.find_next_sibling("div")
        if val is None:
            continue
        for br in val.find_all("br"):
            br.replace_with(" ")
        if label not in card:
            card[label] = _clean(val.get_text(" "))
    if not card:
        return []

    full = card.get("3 Fixture Baths", "") or "0"
    half = card.get("2 Fixture Baths", "") or "0"
    baths = ""
    try:
        bf = float(full) + 0.5 * float(half)
        baths = str(int(bf)) if bf == int(bf) else str(bf)
    except ValueError:
        baths = full

    return [BuildingDetail(
        building_number=1,
        site_address=site_addr,
        building_type=card.get("Description", "") or card.get("Style", ""),
        year_built=card.get("Year Built", ""),
        building_value="",
        stories=card.get("# Stories", ""),
        bedrooms=card.get("# Bedrooms", ""),
        baths=baths,
        gross_area="",
        heated_area=card.get("Total SFLA", "").replace(",", ""),
        effective_area="",
        exterior_wall=card.get("Exterior Wall", ""),
        roof_structure=card.get("Roof Type", ""),
        roofing_cover=card.get("Roof Cover", ""),
        interior_wall=card.get("Wall Type", ""),
        flooring=card.get("Floor Type", ""),
        heating_fuel=card.get("Heat Source", ""),
        heating_type=card.get("Heat Method", ""),
        air_conditioning=card.get("HVAC", ""),
    )]


# ── land ───────────────────────────────────────────────────────────────── #

def parse_land(soup) -> list[LandRecord]:
    sec = soup.find(id="section-land")
    if sec is None:
        return []
    nomob = _nomobile(sec)
    rows = nomob.find_all("div", class_="parcel-content")
    if not rows:
        return []
    header = [_clean(c.get_text()) for c in rows[0].find_all("div", recursive=False)]
    idx = {h: i for i, h in enumerate(header)}

    def cell(cells, name):
        i = idx.get(name, -1)
        return _clean(cells[i].get_text()) if 0 <= i < len(cells) else ""

    out: list[LandRecord] = []
    for r in rows[1:]:
        cells = r.find_all("div", recursive=False)
        if not cells:
            continue
        line = cell(cells, "#")
        if not line or not re.match(r"^\d", line):
            continue
        out.append(LandRecord(
            line=line,
            code="",
            use_description=cell(cells, "Land Use"),
            zoning="",
            front=cell(cells, "FF"),
            depth=cell(cells, "Depth"),
            category=cell(cells, "Ag"),
            land_units=cell(cells, "Units") or cell(cells, "Acres"),
            land_type=cell(cells, "Type"),
            land_value=_money(cell(cells, "Just Value")),
        ))
    return out


# ── sales ──────────────────────────────────────────────────────────────── #

def parse_sales(soup) -> list[SaleRecord]:
    sec = soup.find(id="section-sales")
    if sec is None:
        return []
    nomob = _nomobile(sec)
    out: list[SaleRecord] = []
    for r in nomob.find_all("div", class_="row"):
        cells = [_clean(c.get_text(" ")) for c in r.find_all("div", recursive=False)]
        cells = [c for c in cells if c]
        joined = " ".join(cells)
        dm = re.search(r"\b(\d{2}/\d{2}/\d{4})\b", joined)
        if not dm or len(cells) < 5:
            continue
        date = dm.group(1)
        di = next((i for i, c in enumerate(cells) if date in c), 0)
        price = ""
        pm = re.search(r"\$[\d,]+", joined)
        if pm:
            price = _money(pm.group(0))
        book_page = cells[0]
        bp = book_page if "/" in book_page else ""
        deed = cells[di + 1] if di + 1 < len(cells) else ""
        qual = cells[di + 2] if di + 2 < len(cells) else ""
        vi = cells[di + 3] if di + 3 < len(cells) else ""
        out.append(SaleRecord(
            book_page=bp.replace(" ", ""),
            sale_date=date,
            sale_price=price,
            deed_type=deed,
            qualified=qual,
            vacant_improved=vi[:1] if vi else "",
        ))
    return out


# ── address split ──────────────────────────────────────────────────────── #

def _split_phys(raw: str) -> tuple[str, str]:
    """'40 MONROE AVE, DEBARY 32713' -> ('40 MONROE AVE', 'DEBARY, FL 32713')."""
    raw = _clean(raw)
    m = re.match(r"(.+?),\s*([A-Za-z .'-]+?)\s+(\d{5}(?:-\d{4})?)$", raw)
    if m:
        return m.group(1).strip(), _clean(f"{m.group(2)}, FL {m.group(3)}")
    return raw, ""


def _split_mail(raw: str) -> tuple[str, str]:
    """'620 VICTORIA HILLS DR\\nDELAND FL 32724' -> (street, 'DELAND, FL 32724')."""
    lines = [_clean(x) for x in (raw or "").split("\n") if _clean(x)]
    if not lines:
        return "", ""
    street = lines[0]
    csz = ""
    if len(lines) >= 2:
        m = re.match(r"(.+?)\s+([A-Z]{2})\s+(\d{5}(?:-\d{4})?)$", lines[-1])
        if m:
            csz = _clean(f"{m.group(1)}, {m.group(2)} {m.group(3)}")
        else:
            csz = lines[-1]
    return street, csz


# ── top-level assembler ────────────────────────────────────────────────── #

def parse_volusia_record(html: str, source_url: str = "") -> PropertyRecord:
    soup = BeautifulSoup(html, "html.parser")
    h = parse_header(soup)

    altkey = h.get("Alternate Key", "")
    parcel = h.get("Parcel ID", "")

    owners_raw = h.get("Owner(s)", "")
    owner_lines = [re.sub(r"\s*-\s*(FS|TR|TIC|JT|LE|FEE.*|TRUST.*|Fee Simple|Trust|Tenancy.*|Joint.*|Life.*).*$",
                          "", ln, flags=re.I).strip()
                   for ln in owners_raw.split("\n") if ln.strip()]
    owner = "; ".join([o for o in owner_lines if o]) or _clean(owners_raw.replace("\n", "; "))

    site_addr, site_csz = _split_phys(h.get("Physical Address", ""))
    mail_addr, mail_csz = _split_mail(h.get("Mailing Address On File", ""))

    use_raw = h.get("Property Use", "")
    use_code = use_desc = ""
    um = re.match(r"^\s*(\S+)\s*-\s*(.+)$", use_raw)
    if um:
        use_code, use_desc = um.group(1), _clean(um.group(2))

    str_raw = h.get("Township-Range-Section", "")  # "18 - 30 - 34" = Twp-Rng-Sec
    sbl = h.get("Subdivision-Block-Lot", "")

    values, _year = build_value_summary(soup)
    sales = parse_sales(soup)
    land = parse_land(soup)
    buildings = parse_buildings(soup, site_addr)

    bldg_count = h.get("Building Count", "")
    n_buildings = bldg_count if bldg_count else str(len(buildings))

    legal = h.get("Short Description", "")

    return PropertyRecord(
        re_number=parcel or altkey,
        owner_name=owner,
        mailing_address=mail_addr,
        mailing_city_state_zip=mail_csz,
        site_address=site_addr,
        site_city_state_zip=site_csz,
        tax_district=h.get("Tax District", ""),
        property_use_code=use_code,
        property_use_desc=use_desc,
        num_buildings=n_buildings,
        subdivision_code=sbl,
        subdivision_name=_clean(h.get("Subdivision Name", "")),
        total_area="",
        legal_description=[legal] if legal else [],
        official_record_book_page=sales[0].book_page if sales else "",
        tile_number=str_raw,
        values=values,
        sales_history=sales,
        extra_features=[],
        land_records=land,
        buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )


# ── search results JSON ─────────────────────────────────────────────────── #

def parse_search_results(data, cap: int = 20) -> list[dict]:
    """DataTables JSON {data:[{ALTKEY,PARCEL,OWNER,STREET,CITY,PC}]} -> rows."""
    rows = data.get("data", []) if isinstance(data, dict) else []
    out = []
    for r in rows[:cap]:
        out.append({
            "altkey": _clean(str(r.get("ALTKEY", ""))),
            "parcel": _clean(str(r.get("PARCEL", ""))),
            "owner": _clean(str(r.get("OWNER", ""))),
            "street": _clean(str(r.get("STREET", ""))),
            "city": _clean(str(r.get("CITY", ""))),
            "pc": _clean(str(r.get("PC", ""))),
        })
    return out
