"""
Seminole County PAO parser (scpafl.org Blazor detail card)
==========================================================
RICH county. Seminole is a Blazor WASM + SignalR app whose data flows over a
WebSocket — NOT in the static HTML — but the app RENDERS the full record into the
DOM, so the adapter drives Playwright to a parcel-detail page and hands the
*rendered* HTML to this parser. Verified live June 2026.

Detail URL: https://www.scpafl.org/search/parcels/details/?APPRID={internal key}

The rendered card has:
  * a header summary (Market/Assessed/Taxable; Use, Living Area, Bedrooms,
    Bathrooms, Land Size, Tax District, Zoning, Pool, Homestead),
  * a detail block (Parcel #, Owner, Mailing, Bed/Bath, Legal, Property Use Code,
    Tax District, Subdivision),
  * a Value Summary (Just/Market, Land Value, Building Value, Other Features —
    Certified column = first $),
  * a Building table (Use, Construction, Year Built, Floors, Base/Total Area).

Sample parcel 19-21-32-501-0000-2840 (SMITH, 597 WHISPER OAKS CT OVIEDO): 01
Single Family, 1994, 3bd/2ba, 1,888 SF living; land $95,000 + building $282,470 +
features $29,792 = just $407,262 (reconciles); assessed $301,774, taxable $250,363.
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


def _clean(s) -> str:
    return re.sub(r"\s+", " ", str(s if s is not None else "").replace("\xa0", " ")).strip()


def _money(s) -> str:
    n = re.sub(r"[^\d]", "", str(s or "").split(".")[0])
    try:
        return f"${int(n):,}" if n else ""
    except ValueError:
        return ""


def _first(pat, text, grp=1, flags=0):
    m = re.search(pat, text, flags)
    return _clean(m.group(grp)) if m else ""


def _lines(html: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    txt = re.sub(r"[ \t]+", " ", soup.get_text("\n", strip=True))
    return [_clean(l) for l in txt.split("\n") if _clean(l)]


def _after(lines: list[str], label: str, skip: int = 0) -> str:
    """Value on the line after the first standalone `label` line."""
    seen = 0
    for i, l in enumerate(lines):
        if l == label and i + 1 < len(lines):
            if seen < skip:
                seen += 1
                continue
            return lines[i + 1]
    return ""


def _buildings(html: str) -> list[dict]:
    """Map the Building table header cells to EVERY data row (one dict each)."""
    soup = BeautifulSoup(html, "html.parser")
    for tbl in soup.find_all("table"):
        t = tbl.get_text(" ", strip=True)
        if "Year Built" in t and "Base Area" in t:
            header = None
            out: list[dict] = []
            for tr in tbl.find_all("tr"):
                cells = [_clean(c.get_text(" ", strip=True)) for c in tr.find_all(["th", "td"])]
                if "Year Built" in cells:
                    header = cells
                    continue
                if header and any(cells) and re.search(r"\b(18|19|20)\d{2}\b", " ".join(cells)):
                    out.append({header[i]: cells[i] for i in range(min(len(header), len(cells)))})
            if out:
                return out
    # text fallback (single building)
    txt = re.sub(r"\s+", " ", BeautifulSoup(html, "html.parser").get_text(" ", strip=True))
    m = re.search(r"Replacement Cost Assessed\s+(.*?)\b((?:18|19|20)\d{2})\s+(\d+)\s+([\d,]+)\s+([\d,]+)", txt)
    if m:
        return [{"Use/Construction": _clean(m.group(1)), "Year Built": m.group(2),
                 "Floors": m.group(3), "Base Area": m.group(4), "Total Area": m.group(5)}]
    return []


def _construction(bd: dict) -> str:
    c = _clean(bd.get("Construction") or bd.get("Use/Construction"))
    c = re.sub(r"^\d+\s+", "", c)
    return re.sub(
        r"^(SINGLE FAMILY|MULTI[- ]?FAMILY|CONDOMINIUM|CONDO|MOBILE HOME|"
        r"COMMERCIAL|VACANT|DUPLEX|TOWNHOUSE|TRIPLEX|APARTMENT|WAREHOUSE|OFFICE)\s+",
        "", c, flags=re.I)


def parse_seminole_detail(html: str, source_url: str = "") -> PropertyRecord:
    lines = _lines(html)
    flat = " ".join(lines)

    parcel = _first(r"Parcel #:\s*([0-9A-Za-z\-]+)", flat) or _after(lines, "Parcel #")
    # site address: the ", FL #####" line near the "Parcel #:" header line. The
    # street may share that line or sit on the line before it.
    site_address, site_csz = "", ""
    for i, l in enumerate(lines):
        if re.match(r"^Parcel #:\s*\S", l):
            block = lines[i + 1:i + 5]
            for j, nx in enumerate(block):
                if re.search(r",\s*FL\s*\d{5}", nx):
                    # greedy street + lazy city so the street name can't leak into
                    # the city group when both share one line ("597 OAK CT OVIEDO, FL 32766")
                    sm = re.match(r"^(.*\S)\s+([A-Za-z][A-Za-z .]*?,\s*FL\s*\d{5}(?:-\d{4})?)$", nx)
                    if sm:
                        site_address, site_csz = _clean(sm.group(1)), _clean(sm.group(2))
                    else:
                        site_csz = _clean(nx)
                        site_address = _clean(block[j - 1]) if j > 0 else ""
                    break
            break

    owner = _clean(re.sub(r"\s*,\s*", " ", _after(lines, "Owner")))

    mail_address, mail_csz = "", ""
    for i, l in enumerate(lines):
        if l == "Mailing" and i + 1 < len(lines):
            mail_address = lines[i + 1]
            if i + 2 < len(lines) and re.search(r",\s*FL\s*\d{5}", lines[i + 2]):
                mail_csz = lines[i + 2]
            break

    # legal: lines after "Legal" until the next known label
    legal_parts: list[str] = []
    stop = {"Property Use Code", "Tax District", "Subdivision", "Bed/Bath", "Owner",
            "Ownership Types", "Mailing"}
    for i, l in enumerate(lines):
        if l == "Legal":
            for nx in lines[i + 1:i + 12]:
                if nx in stop:
                    break
                legal_parts.append(nx)
            break
    legal = " ".join(legal_parts)

    use_code_raw = _after(lines, "Property Use Code")          # "01:Single Family"
    use_code, use_desc = use_code_raw, ""
    if ":" in use_code_raw:
        use_code, use_desc = [x.strip() for x in use_code_raw.split(":", 1)]
    elif re.match(r"^\d\w*\s+\S", use_code_raw):               # "0100 Single Family"
        mm = re.match(r"^(\d\w*)\s+(.+)$", use_code_raw)
        use_code, use_desc = mm.group(1), _clean(mm.group(2))
    if not use_desc:
        use_desc = _first(r"\bUse\b\s*\n\s*([^\n]+)", "\n".join(lines)) or _after(lines, "Use")

    subdivision = _after(lines, "Subdivision")
    tax_district = _after(lines, "Tax District", skip=1) or _after(lines, "Tax District")
    zoning = _after(lines, "Zoning")
    beds = _first(r"(\d+)\s+Bedrooms", flat)
    baths = _first(r"(\d+(?:\.\d+)?)\s+Bathrooms", flat)   # FL half-baths: "2.5 Bathrooms"
    # only the labelled "Living Area … SF" — a bare "<n> SF" elsewhere is base/sketch area
    living = _first(r"Living Area\s*\n?\s*([\d,]+)\s*SF", "\n".join(lines))
    land_size = _first(r"Land Size\s*\n?\s*([\d.]+)\s*Acres", "\n".join(lines))

    just = _first(r"Just/Market Value\s*\$([\d,]+)", flat) or _first(r"Market\s*\$([\d,]+)", flat)
    land_v = _first(r"Land Value \(Market\)\s*\$([\d,]+)", flat)
    bldg_v = _first(r"Building Value\s*\$([\d,]+)", flat)
    feat_v = _first(r"(?:Depreciated )?Other Features\s*\$([\d,]+)", flat)
    assessed = _first(r"Assessed\s*\$([\d,]+)", flat)
    taxable = _first(r"Taxable\s*\$([\d,]+)", flat)

    values = ValueSummary(
        total_building_value_certified=_money(bldg_v), total_building_value_progress="",
        extra_feature_value_certified=_money(feat_v), extra_feature_value_progress="",
        land_value_market_certified=_money(land_v), land_value_market_progress="",
        just_value_certified=_money(just), just_value_progress="",
        assessed_value_certified=_money(assessed), assessed_value_progress="",
        taxable_value_certified=_money(taxable),
    )

    brows = _buildings(html)
    buildings: list[BuildingDetail] = []
    for idx, bd in enumerate(brows):
        first = idx == 0
        ta = _clean(bd.get("Total Area"))
        ba = _clean(bd.get("Base Area"))
        # building #1 carries the (reconciling) summary Building Value; extra
        # buildings use their own row's Replacement Cost. Beds/baths/living are
        # parcel-level header values, so only on building #1.
        bval = _money(bldg_v) if first else _money(bd.get("Replacement Cost"))
        buildings.append(BuildingDetail(
            building_number=idx + 1, site_address=site_address,
            building_type=use_desc, year_built=_clean(bd.get("Year Built")),
            building_value=bval,
            stories=_clean(bd.get("Floors")),
            bedrooms=beds if first else "", baths=baths if first else "",
            gross_area=ta.replace(",", "") if ta else "",
            heated_area=(living.replace(",", "") if (first and living)
                         else (ba.replace(",", "") if ba else "")),
            effective_area=ba.replace(",", "") if ba else "",
            exterior_wall=_construction(bd), roof_structure="", roofing_cover="",
            interior_wall="", flooring="", heating_fuel="", heating_type="",
            air_conditioning=""))
    if not buildings and (living or bldg_v):     # improved parcel w/o a building table
        buildings.append(BuildingDetail(
            building_number=1, site_address=site_address, building_type=use_desc,
            year_built="", building_value=_money(bldg_v), stories="",
            bedrooms=beds, baths=baths,
            gross_area="", heated_area=living.replace(",", "") if living else "",
            effective_area="", exterior_wall="", roof_structure="", roofing_cover="",
            interior_wall="", flooring="", heating_fuel="", heating_type="",
            air_conditioning=""))

    land_lines: list[LandRecord] = []
    if land_size or land_v:
        land_lines.append(LandRecord(
            line="1", code=use_code, use_description=use_desc, zoning=zoning,
            front="", depth="", category="",
            land_units=f"{land_size} AC" if land_size else "", land_type="Acres",
            land_value=_money(land_v)))

    return PropertyRecord(
        re_number=parcel, owner_name=owner,
        mailing_address=mail_address, mailing_city_state_zip=mail_csz,
        site_address=site_address, site_city_state_zip=site_csz,
        tax_district=tax_district,
        property_use_code=use_code, property_use_desc=use_desc,
        num_buildings=str(len(buildings)),
        subdivision_code="", subdivision_name=subdivision,
        total_area=f"{land_size} AC" if land_size else "",
        legal_description=[legal] if legal else [],
        official_record_book_page="",
        tile_number=_first(r"APPRID=(\d+)", source_url),
        values=values, sales_history=[], extra_features=[],
        land_records=land_lines, buildings=buildings,
        source_url=source_url,
        fetch_timestamp=datetime.now().isoformat(timespec="seconds"),
    )


# ── autocomplete suggestion parsing (search results) ─────────────────────── #

_PARCEL_RE = re.compile(r"\d{2}-\d{2}-\d{2}-\w{3}-\w{4}-\w{4}")

# Seminole municipalities / places, longest first so "WINTER SPRINGS" wins over
# a trailing "SPRINGS" token. Used to split the multi-word city off a suggestion.
_CITIES = sorted([
    "ALTAMONTE SPRINGS", "WINTER SPRINGS", "WEKIWA SPRINGS", "LAKE MARY",
    "LAKE MONROE", "FOREST CITY", "FERN PARK", "WINTER PARK", "BLACK HAMMOCK",
    "CASSELBERRY", "LONGWOOD", "OVIEDO", "SANFORD", "GENEVA", "CHULUOTA",
    "GOLDENROD", "HEATHROW", "MIDWAY",
], key=len, reverse=True)


def parse_suggestion(text: str) -> dict | None:
    """
    'SMITH DANIEL C 19-21-32-501-0000-2840 597 WHISPER OAKS CT OVIEDO 32766 [TD:V1, DOR:01]'
    -> {owner, parcel, site_address, city, zip, dor}
    """
    text = _clean(text)
    m = _PARCEL_RE.search(text)
    if not m:
        return None
    parcel = m.group(0)
    owner = _clean(text[:m.start()])
    rest = _clean(text[m.end():])
    dor = _first(r"DOR:\s*([0-9A-Za-z]+)", rest)
    rest = _clean(re.sub(r"\[.*?\]", "", rest))
    zm = re.search(r"\b(\d{5})(?:-\d{4})?\b\s*$", rest)
    zip_code = zm.group(1) if zm else ""
    if zm:
        rest = _clean(rest[:zm.start()])
    city, addr = "", rest
    up = rest.upper()
    for c in _CITIES:                          # longest known municipality wins
        if up.endswith(c):
            city = rest[len(rest) - len(c):]
            addr = _clean(rest[:len(rest) - len(c)])
            break
    else:
        city = rest.split()[-1] if rest else ""
        addr = _clean(rest[:rest.rfind(city)]) if city and city in rest else rest
    return {"owner": owner, "parcel": parcel, "site_address": addr,
            "city": city, "zip": zip_code, "dor": dor}
