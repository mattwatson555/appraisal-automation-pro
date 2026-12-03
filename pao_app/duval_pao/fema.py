"""
FEMA flood zone lookup via the National Flood Hazard Layer (NFHL) REST API.

Free, no auth required, authoritative. Used to populate the Site/Flood
section of the FNMA 1004 form:
  - FEMA Special Flood Hazard Area (Yes/No)
  - FEMA Flood Zone
  - FEMA Map #
  - FEMA Map Date

Zillow's flood factor is derivative of this same FEMA data but reformatted;
going direct to FEMA avoids Zillow parsing changes and gives authoritative
map panel numbers. Cost: two HTTPS GETs, ~1 second total.
"""
from __future__ import annotations
import json, ssl, urllib.parse, urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone


NFHL_BASE = "https://hazards.fema.gov/arcgis/rest/services/public/NFHL/MapServer"
# Layer 28 = Flood Hazard Zones, Layer 3 = FIRM Panels
# (note: the older /gis/nfhl/rest/ base returned 404; FEMA moved the service
#  to /arcgis/rest/ and renumbered FIRM Panels from 16 to 3)
FLOOD_ZONE_URL = f"{NFHL_BASE}/28/query"
FIRM_PANEL_URL = f"{NFHL_BASE}/3/query"

CENSUS_GEOCODER = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"


def _log(msg: str) -> None:
    """
    Append a line to %TEMP%\\aap_fema_debug.log. Silent if log can't be written.
    Mirrors the pattern used in zillow.py for consistency.
    """
    import os, tempfile, time
    try:
        path = os.path.join(tempfile.gettempdir(), "aap_fema_debug.log")
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")
    except Exception:
        pass


@dataclass
class FloodData:
    flood_zone: str = ""           # e.g. "X", "AE", "VE"
    flood_hazard_area: str = ""    # "Yes" (SFHA) or "No"
    fema_map_number: str = ""      # FIRM panel ID
    fema_map_date: str = ""        # Panel effective date mm/dd/yyyy
    latitude: str = ""
    longitude: str = ""
    census_tract: str = ""         # 11-digit census tract (state+county+tract)
    source: str = "FEMA NFHL"
    error: str = ""


# Census geographies endpoint returns coords + census tract/block/etc.
CENSUS_GEOGRAPHIES = "https://geocoding.geo.census.gov/geocoder/geographies/onelineaddress"


def fetch_census_tract(address: str) -> str:
    """
    Fetch the 11-digit Census tract number for an address.
    Format: SSCCCTTTTTT (state FIPS + county FIPS + tract code).
    Returns empty string on failure. Never raises.
    """
    if not address or len(address.strip()) < 5:
        return ""
    try:
        params = {
            "address": address.strip(),
            "benchmark": "Public_AR_Current",
            "vintage":   "Current_Current",
            "layers":    "Census Tracts",
            "format":    "json",
        }
        url = CENSUS_GEOGRAPHIES + "?" + urllib.parse.urlencode(params)
        _log(f"census tract GET {url}")
        data = _get_json(url, timeout=10)
        matches = data.get("result", {}).get("addressMatches", [])
        if not matches:
            _log("census tract: no match")
            return ""
        geo = matches[0].get("geographies", {})
        # Layer key is either "Census Tracts" or the numeric vintage key
        tracts = geo.get("Census Tracts") or next(
            (v for k, v in geo.items() if "tract" in k.lower()), None)
        if not tracts:
            _log("census tract: geographies block had no tracts")
            return ""
        t = tracts[0]
        # Prefer the pre-composed GEOID; fall back to building from parts
        tract = str(t.get("GEOID", "")).strip()
        if not tract:
            state  = str(t.get("STATE", "")).strip()
            county = str(t.get("COUNTY", "")).strip()
            code   = str(t.get("TRACT", "")).strip()
            if state and county and code:
                tract = f"{state}{county}{code}"
        _log(f"census tract: {tract}")
        return tract
    except Exception as e:
        _log(f"census tract FAILED: {type(e).__name__}: {e}")
        return ""


def _get_json(url: str, timeout: int = 15) -> dict:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(url, headers={"User-Agent": "AAP/1.0 FEMA-lookup"})
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))


def geocode_address(address: str) -> tuple[float, float] | None:
    """
    Use the US Census Geocoder (free, no auth) to resolve a postal address
    to (lat, lon). Returns None on failure.
    """
    if not address or len(address.strip()) < 5:
        _log(f"geocode: skipping, address too short: {address!r}")
        return None
    try:
        params = {
            "address": address.strip(),
            "benchmark": "Public_AR_Current",
            "format": "json",
        }
        url = CENSUS_GEOCODER + "?" + urllib.parse.urlencode(params)
        _log(f"geocode GET {url}")
        data = _get_json(url, timeout=10)
        matches = data.get("result", {}).get("addressMatches", [])
        _log(f"geocode: {len(matches)} matches returned")
        if matches:
            coords = matches[0].get("coordinates", {})
            lon = float(coords.get("x", 0))
            lat = float(coords.get("y", 0))
            if lat and lon:
                _log(f"geocode OK: lat={lat} lon={lon}")
                return (lat, lon)
    except Exception as e:
        _log(f"geocode FAILED: {type(e).__name__}: {e}")
        return None
    return None


def fetch_flood_data(lat: float | None = None,
                     lon: float | None = None,
                     address: str | None = None) -> FloodData:
    """
    Look up FEMA flood zone for a property.
      - If (lat, lon) is supplied, uses those directly (preferred; fast path)
      - Otherwise geocodes the address first
    Never raises — returns FloodData with .error set on failure.
    """
    f = FloodData()
    _log(f"=== fetch_flood_data start: lat={lat}, lon={lon}, addr={address!r}")

    # Resolve coordinates
    if lat is None or lon is None:
        if not address:
            f.error = "No coordinates or address provided"
            _log(f"ERROR: {f.error}")
            return f
        coords = geocode_address(address)
        if not coords:
            f.error = "Could not geocode address"
            _log(f"ERROR: {f.error}")
            return f
        lat, lon = coords

    f.latitude = f"{lat:.6f}"
    f.longitude = f"{lon:.6f}"

    # Census tract — cheap, fail-silent, only try when we have an address.
    # (If we only have lat/lon from Zillow, skip — a reverse-tract endpoint
    # exists but needs extra plumbing and isn't worth it for one field.)
    if address:
        f.census_tract = fetch_census_tract(address)

    # Query #1: Flood Hazard Zones (layer 28)
    try:
        params = {
            "geometry": f"{lon},{lat}",
            "geometryType": "esriGeometryPoint",
            "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": "FLD_ZONE,ZONE_SUBTY,SFHA_TF,DFIRM_ID",
            "returnGeometry": "false",
            "f": "json",
        }
        url = FLOOD_ZONE_URL + "?" + urllib.parse.urlencode(params)
        _log(f"zone query GET {url}")
        data = _get_json(url)
        # ArcGIS reports failures as HTTP 200 + {"error": {...}}. Without this
        # check an outage looked like "no features" and became Zone X.
        if "error" in data:
            raise RuntimeError(f"NFHL error: {data.get('error')}")
        feats = data.get("features", [])
        _log(f"zone query returned {len(feats)} features")
        if feats:
            attrs = feats[0].get("attributes", {}) or {}
            f.flood_zone = str(attrs.get("FLD_ZONE", "") or "").strip()
            sfha = str(attrs.get("SFHA_TF", "") or "").strip().upper()
            f.flood_hazard_area = "Yes" if sfha in ("T", "TRUE", "YES", "Y") else "No"
            _log(f"zone: {f.flood_zone}, SFHA: {f.flood_hazard_area}")
        else:
            # NFHL maps Zone X areas as polygons too, so a point with no
            # polygon at all is unmapped / outside the digital FIRM coverage —
            # not proof of Zone X. Report it instead of guessing "not in SFHA".
            f.error = "No FEMA flood zone mapped at this location; verify on the FIRM"
            _log("no features at point; leaving zone blank")
            return f
    except Exception as e:
        f.error = f"FEMA zone query failed: {e}"
        _log(f"ERROR: {f.error}")
        return f

    # Query #2: FIRM Panel info (layer 3) — map number + effective date
    try:
        params = {
            "geometry": f"{lon},{lat}",
            "geometryType": "esriGeometryPoint",
            "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": "FIRM_PAN,EFF_DATE,PANEL",
            "returnGeometry": "false",
            "f": "json",
        }
        url = FIRM_PANEL_URL + "?" + urllib.parse.urlencode(params)
        _log(f"FIRM query GET {url}")
        data = _get_json(url)
        if "error" in data:
            raise RuntimeError(f"NFHL error: {data.get('error')}")
        feats = data.get("features", [])
        _log(f"FIRM query returned {len(feats)} features")
        if feats:
            attrs = feats[0].get("attributes", {}) or {}
            panel = str(attrs.get("FIRM_PAN", "") or attrs.get("PANEL", "") or "").strip()
            if panel:
                f.fema_map_number = panel
                _log(f"FIRM panel: {panel}")
            eff = attrs.get("EFF_DATE")
            if eff:
                try:
                    # Esri returns epoch milliseconds at UTC midnight. Reading
                    # it in local time shifted US dates back one day.
                    dt = datetime.fromtimestamp(int(eff) / 1000, tz=timezone.utc)
                    f.fema_map_date = dt.strftime("%m/%d/%Y")
                    _log(f"FIRM eff date: {f.fema_map_date}")
                except Exception:
                    pass
    except Exception as e:
        _log(f"FIRM query non-fatal error: {e}")
        pass  # Non-critical — zone info already populated

    _log(f"=== fetch_flood_data end: zone={f.flood_zone}, sfha={f.flood_hazard_area}, map={f.fema_map_number}")
    return f
