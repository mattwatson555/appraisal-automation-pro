"""
Persistent ZPID cache — stores (normalized address → Zillow zpid/url).

Problem this solves: Zillow's anti-bot protection eventually rate-limits the
suggest API + search page, causing "Property not found on Zillow" even for
properties we've successfully resolved many times before. Once we know a
ZPID, we don't need to search again — we can go straight to the homedetails
page, which is a much lower-friction request.

Cache file: %TEMP%\\aap_zillow_zpid_cache.json
Format: { "normalized-address": {"zpid": "44469765", "url": "...", "seen": "2026-04-19T19:15:10"} }

The cache is best-effort — all reads/writes are wrapped in try/except and
never raise. A corrupted or missing cache simply falls back to a fresh search.
"""
from __future__ import annotations
import json, os, re, tempfile, time
from typing import Optional


CACHE_FILENAME = "aap_zillow_zpid_cache.json"


def _cache_path() -> str:
    return os.path.join(tempfile.gettempdir(), CACHE_FILENAME)


def _normalize(address: str) -> str:
    """
    Normalize an address for cache key lookup.
    Strips case, extra whitespace, punctuation variations, zip+4.
      '4650 POLARIS ST, JACKSONVILLE, FL 32205-5027'
      '4650 Polaris St, Jacksonville, FL 32205'
      '4650  Polaris St., Jacksonville FL 32205'
    ...all normalize to the same key.
    """
    if not address:
        return ""
    s = address.strip().lower()
    s = re.sub(r"(\d{5})-\d{4}", r"\1", s)     # strip zip+4
    s = re.sub(r"[.,]", " ", s)                # drop commas/periods
    s = re.sub(r"\s+", " ", s)                 # collapse whitespace
    return s.strip()


def _load() -> dict:
    try:
        with open(_cache_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _save(data: dict) -> None:
    try:
        with open(_cache_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass


def lookup(address: str) -> Optional[tuple[str, str]]:
    """
    Return (zpid, url) for an address if we've cached it before, else None.
    """
    key = _normalize(address)
    if not key:
        return None
    entry = _load().get(key)
    if not entry:
        return None
    zpid = str(entry.get("zpid", "")).strip()
    url  = str(entry.get("url",  "")).strip()
    if not zpid:
        return None
    if not url:
        url = f"https://www.zillow.com/homedetails/{zpid}_zpid/"
    return (zpid, url)


def remember(address: str, zpid: str, url: str = "") -> None:
    """
    Store a successful address → ZPID mapping. Silent on failure.
    """
    key = _normalize(address)
    if not key or not zpid:
        return
    data = _load()
    data[key] = {
        "zpid": str(zpid).strip(),
        "url":  str(url).strip() or f"https://www.zillow.com/homedetails/{zpid}_zpid/",
        "seen": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    _save(data)


def forget(address: str) -> None:
    """
    Invalidate a cached entry — use when a cached ZPID stops working
    (e.g. homedetails page now 404s, meaning Zillow removed the listing).
    """
    key = _normalize(address)
    if not key:
        return
    data = _load()
    if key in data:
        del data[key]
        _save(data)
