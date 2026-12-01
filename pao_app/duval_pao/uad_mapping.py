"""
Zillow-value → UAD code / appraisal-form-value mapping helpers.

The FNMA 1004 uses short UAD abbreviations (FWA, HWBB, Radiant) where Zillow
returns free-form strings ("Forced Air", "Natural Gas", "Central"). These
helpers do the translation so rpti_export.py stays clean.

All helpers return an empty string when no mapping matches — the caller
should treat that as "unknown" and leave the field blank for the appraiser,
never guess.
"""
from __future__ import annotations
import re
from typing import Iterable


def _norm(v) -> str:
    """Lowercase, trim, collapse whitespace. Accepts str or list/tuple."""
    if isinstance(v, (list, tuple)):
        return " ".join(_norm(x) for x in v)
    if v is None:
        return ""
    return re.sub(r"\s+", " ", str(v).strip().lower())


# ── Heating ───────────────────────────────────────────────────────────────── #

def map_heating_type(zillow_heating) -> str:
    """
    Heating description (from Zillow list OR from PAO's coded string) → UAD
    abbreviation for the `Heating` field.
    Form options: FWA / HWBB / Radiant / Other

    Handles PAO-style codes like "4 Forced-Ducted", "3 Hot Water", "6 Radiant"
    as well as Zillow free-form like "Forced Air", "Natural Gas", "Central".
    """
    s = _norm(zillow_heating)
    if not s:
        return ""
    # FWA = Forced Warm Air — covers PAO's "Forced-Ducted" and Zillow's "Forced Air"
    if any(k in s for k in ("forced air", "forced warm", "forced-ducted",
                             "forced ducted", "forced", "central furnace",
                             "central heat", "ducted")):
        return "FWA"
    # Hot water variants → HWBB (Hot Water Base Board)
    if any(k in s for k in ("hot water baseboard", "hot water", "hydronic",
                             "steam")):
        return "HWBB"
    if "radiant" in s:
        return "Radiant"
    if "heat pump" in s:
        return "Heat Pump"
    if "baseboard" in s:  # electric baseboard, after hot-water match
        return "Baseboard"
    if "wall" in s and "furnace" in s:
        return "Wall Furnace"
    if "none" in s or "no heat" in s:
        return "None"
    # Unknown variant — return the raw string so appraiser sees it and can fix
    return str(zillow_heating if isinstance(zillow_heating, str)
               else ", ".join(zillow_heating)).strip()


def map_heating_fuel(zillow_heating) -> str:
    """
    Zillow heating array → fuel type (Gas / Electric / Oil / Propane / Solar).
    Zillow mixes fuel and delivery in the same array — we extract just fuel.
    """
    s = _norm(zillow_heating)
    if not s:
        return ""
    if "natural gas" in s or re.search(r"\bgas\b", s):
        return "Gas"
    if "electric" in s:
        return "Electric"
    if "oil" in s:
        return "Oil"
    if "propane" in s:
        return "Propane"
    if "solar" in s:
        return "Solar"
    if "wood" in s:
        return "Wood"
    return ""


# ── Cooling ───────────────────────────────────────────────────────────────── #

def map_cooling_type(zillow_cooling) -> str:
    """Zillow cooling → form Cooling field (Central Air / Individual / None)."""
    s = _norm(zillow_cooling)
    if not s:
        return ""
    if any(k in s for k in ("central air", "central a/c", "central cooling",
                             "central")):
        return "Central Air Conditioning"
    if any(k in s for k in ("window unit", "wall unit", "window/wall",
                             "ductless", "mini-split", "mini split")):
        return "Individual"
    if "none" in s or "no air" in s:
        return "None"
    return str(zillow_cooling if isinstance(zillow_cooling, str)
               else ", ".join(zillow_cooling)).strip()


# ── Foundation ────────────────────────────────────────────────────────────── #

def map_foundation(zillow_foundation) -> dict:
    """
    Zillow foundation → dict of checkbox booleans for the Foundation row:
      ConcreteSlab / CrawlSpace / FullBasement / PartialBasement
    Any truthy value means check that box.
    """
    s = _norm(zillow_foundation)
    out = {"ConcreteSlab": False, "CrawlSpace": False,
           "FullBasement": False, "PartialBasement": False}
    if not s:
        return out
    if "slab" in s:
        out["ConcreteSlab"] = True
    if "crawl" in s:
        out["CrawlSpace"] = True
    if "basement" in s:
        if "partial" in s:
            out["PartialBasement"] = True
        else:
            out["FullBasement"] = True
    return out


# ── Appliances ────────────────────────────────────────────────────────────── #

_APPLIANCE_KEYWORDS = [
    # (canonical form-field key, list of Zillow phrase matchers)
    ("Refrigerator",  ["refrigerator", "fridge"]),
    ("RangeOven",     ["range", "oven", "stove", "cooktop", "double oven"]),
    ("Dishwasher",    ["dishwasher"]),
    ("Disposal",      ["disposal", "garbage disposal"]),
    ("Microwave",     ["microwave"]),
    ("WasherDryer",   ["washer/dryer", "washer", "dryer"]),
]


def map_appliances(zillow_appliances) -> dict:
    """
    Zillow appliances list → dict of form-field keys → bool.
    Keys: Refrigerator, RangeOven, Dishwasher, Disposal, Microwave, WasherDryer
    """
    s = _norm(zillow_appliances)
    out = {k: False for k, _ in _APPLIANCE_KEYWORDS}
    if not s:
        return out
    for key, phrases in _APPLIANCE_KEYWORDS:
        for p in phrases:
            if p in s:
                out[key] = True
                break
    return out


# ── Garage / Carport ──────────────────────────────────────────────────────── #

def map_garage(zillow) -> dict:
    """
    Zillow parking info → form Garage/Carport cluster.
    Input: a ZillowData-like object with garage_spaces, has_attached_garage,
           has_carport, carport_spaces, parking_features.
    Returns dict with keys: garage_count, carport_count, attached, detached,
                            built_in, driveway_surface, driveway_count
    """
    out = {
        "garage_count": "", "carport_count": "",
        "attached": False, "detached": False, "built_in": False,
        "driveway_surface": "", "driveway_count": "",
    }
    if not zillow:
        return out

    gs = str(getattr(zillow, "garage_spaces", "") or "").strip()
    if gs and gs != "0":
        out["garage_count"] = gs

    cs = str(getattr(zillow, "carport_spaces", "") or "").strip()
    if cs and cs != "0":
        out["carport_count"] = cs
    elif str(getattr(zillow, "has_carport", "")).lower() in ("true", "yes", "1"):
        out["carport_count"] = "1"

    att = str(getattr(zillow, "has_attached_garage", "")).lower()
    has_any_garage = bool(out["garage_count"])
    if att in ("true", "yes", "1") and has_any_garage:
        out["attached"] = True
    elif att in ("false", "no", "0") and has_any_garage:
        # Only mark detached if a garage actually exists AND Zillow
        # explicitly says it isn't attached. Without a garage present,
        # "not attached" is vacuously true and shouldn't tick Detached.
        out["detached"] = True

    pf = _norm(getattr(zillow, "parking_features", ""))
    if "built-in" in pf or "built in" in pf:
        out["built_in"] = True
    if "concrete" in pf:
        out["driveway_surface"] = "Concrete"
    elif "asphalt" in pf or "paved" in pf:
        out["driveway_surface"] = "Asphalt"
    elif "gravel" in pf:
        out["driveway_surface"] = "Gravel"
    elif "dirt" in pf:
        out["driveway_surface"] = "Dirt"

    return out


# ── Amenities (Fireplace, Patio/Deck, Pool, Fence, Porch, Woodstove) ──────── #

def map_amenities(zillow) -> dict:
    """
    Zillow → amenity checkbox booleans for the improvements amenities row.
    Returns dict: fireplace_count, has_patio_deck, has_pool, has_fence,
                  has_porch, has_woodstove
    """
    out = {
        "fireplace_count": "", "has_patio_deck": False, "has_pool": False,
        "has_fence": False, "has_porch": False, "has_woodstove": False,
    }
    if not zillow:
        return out

    fc = str(getattr(zillow, "fireplaces_count", "") or "").strip()
    if fc and fc != "0":
        out["fireplace_count"] = fc

    ff = _norm(getattr(zillow, "fireplace_features", ""))
    if "wood stove" in ff or "woodstove" in ff:
        out["has_woodstove"] = True

    patio = _norm(getattr(zillow, "patio_porch_features", ""))
    if patio:
        if any(k in patio for k in ("patio", "deck")):
            out["has_patio_deck"] = True
        if "porch" in patio:
            out["has_porch"] = True

    pool = _norm(getattr(zillow, "pool_features", ""))
    if pool and "none" not in pool:
        out["has_pool"] = True

    if _norm(getattr(zillow, "fencing", "")):
        out["has_fence"] = True

    return out


# ── Roof / Exterior / Interior materials ──────────────────────────────────── #

def map_roof_material(zillow_roof: str) -> str:
    """Zillow roof → form RoofSurface text."""
    s = _norm(zillow_roof)
    if not s:
        return ""
    # Keep the human-readable form; appraisers want to see e.g. "Asphalt Shingle"
    # rather than a cryptic code. Just title-case it.
    if isinstance(zillow_roof, (list, tuple)):
        return ", ".join(str(x).strip() for x in zillow_roof if x)
    return str(zillow_roof).strip()


def map_flooring(zillow_flooring) -> str:
    """Zillow flooring → form InteriorFloors text."""
    if not zillow_flooring:
        return ""
    if isinstance(zillow_flooring, (list, tuple)):
        return ", ".join(str(x).strip() for x in zillow_flooring if x)
    return str(zillow_flooring).strip()


# ── HOA ───────────────────────────────────────────────────────────────────── #

def map_hoa_frequency(zillow_freq: str) -> str:
    """Zillow HOA freq → 'per month' or 'per year' for the form."""
    s = _norm(zillow_freq)
    if not s:
        return ""
    if "month" in s:
        return "per month"
    if "year" in s or "annual" in s:
        return "per year"
    if "quarter" in s:
        return "per quarter"
    return s


# ── Offered-for-sale detection from price history ─────────────────────────── #

def offered_in_last_12_months(price_history: list) -> tuple[str, str, str]:
    """
    Scan price history for listing events in the last 365 days.
    Returns (was_offered, offering_price, offering_date)
      was_offered:   "Yes" / "No" / ""  ("" when history is empty/malformed)
      offering_price: most recent list price seen ("" if none)
      offering_date:  most recent list date seen ("" if none)
    """
    if not price_history:
        return "", "", ""

    from datetime import datetime, timedelta
    cutoff = datetime.now() - timedelta(days=365)

    listing_events = {"Listed for sale", "Price change", "Back on market",
                      "Pending sale", "Listing removed"}
    most_recent_listed = None
    most_recent_price = ""
    saw_any_event = False

    for h in price_history:
        saw_any_event = True
        event = str(h.get("event", ""))
        date_s = str(h.get("date", ""))
        price  = str(h.get("price", ""))
        try:
            # Zillow dates come as 'YYYY-MM-DD' or similar
            dt = datetime.strptime(date_s[:10], "%Y-%m-%d")
        except Exception:
            continue
        if dt < cutoff:
            continue
        # Only count true listing events, not sale-closed events
        if event in listing_events or "Listed" in event or "List" in event:
            if most_recent_listed is None or dt > most_recent_listed:
                most_recent_listed = dt
                # Only overwrite price when the new event actually has one —
                # events like "Listing removed" carry no price and shouldn't
                # blank out a valid price from an earlier "Listed for sale".
                if price:
                    most_recent_price = price
            elif price and not most_recent_price:
                # Earlier event has the price we need — keep it.
                most_recent_price = price

    if most_recent_listed is not None:
        return "Yes", most_recent_price, most_recent_listed.strftime("%m/%d/%Y")
    if saw_any_event:
        return "No", "", ""
    return "", "", ""
