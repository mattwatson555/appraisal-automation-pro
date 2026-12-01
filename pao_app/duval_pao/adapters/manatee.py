"""
Manatee County adapter (manateepao.gov) — plain HTTP, no Playwright.

Protocol (verified live June 2026):
  Session : GET {BASE}/search/  (establishes WP cookies the model
            endpoints expect; without it the GET datatables return empty
            rows)
  Search  : POST {MODELS}/pao-model-parcel-search-results.php
            body  SearchQ=<url-encoded JSON array of {name,value}>
            e.g. [{"name":"OwnLast","value":"SMITH"},
                  {"name":"OwnFirst","value":"JOHN"},
                  {"name":"RollType[]","value":"REAL PROPERTY"}]
            address → {"name":"Address","value":"4515 BARRACUDA"}
            parcel  → {"name":"ParcelId","value":"1063001307"}
            → JSON {cols, rows}; row[0] = parcel id (parid)
  Record  : owner   POST {MODELS}/pao-model-owner.php
                    body data={"parid":..,"ownerType":"",
                               "parcel_type":"real_property"}  (HTML fragment)
            sales   GET {MODELS}/pao-model-sales.php?parid=..
            value   GET {MODELS}/pao-model-value-history.php?parid=..
            bldgs   GET {MODELS}/pao-model-buildings.php?parid=..
            land    GET {MODELS}/pao-model-land.php?parid=..
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import ssl
import tempfile
import time as _time
import urllib.parse
import urllib.request

from ..models.property import PropertyRecord
from .base import BasePAOAdapter
from .manatee_parser import parse_manatee_record, parse_search_results

BASE_URL = "https://www.manateepao.gov"
MODELS = f"{BASE_URL}/wp-content/themes/frontier-child/models"
MAX_SEARCH_RESULTS = 10


class ManateeAdapter(BasePAOAdapter):

    def __init__(self, timeout: int = 30, headless: bool = True):
        super().__init__(timeout=timeout, headless=headless)
        self._opener = None

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_manatee_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    def _get_opener(self):
        if self._opener is None:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            jar = http.cookiejar.CookieJar()
            self._opener = urllib.request.build_opener(
                urllib.request.HTTPSHandler(context=ctx),
                urllib.request.HTTPCookieProcessor(jar),
            )
            # warm-up GET establishes session cookies
            try:
                self._raw("GET", f"{BASE_URL}/search/")
                self._log("session warmed")
            except Exception as e:
                self._log(f"warmup failed: {e}")
        return self._opener

    def _raw(self, method: str, url: str, body: bytes | None = None,
             extra: dict | None = None) -> str:
        headers = dict(self._default_headers())
        headers["Referer"] = f"{BASE_URL}/search/"
        if extra:
            headers.update(extra)
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        opener = self._opener or urllib.request.build_opener()
        with opener.open(req, timeout=self.timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")

    def _post_form(self, url: str, fields: dict, xhr: bool = True) -> str:
        body = urllib.parse.urlencode(fields).encode()
        extra = {"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"}
        if xhr:
            extra["X-Requested-With"] = "XMLHttpRequest"
        return self._raw("POST", url, body, extra)

    def _get(self, url: str) -> str:
        return self._raw("GET", url)

    # ── search ────────────────────────────────────────────────────────── #

    def _search(self, criteria: list[dict]) -> list[PropertyRecord]:
        self._get_opener()
        criteria = criteria + [{"name": "RollType[]", "value": "REAL PROPERTY"}]
        sq = json.dumps(criteria)
        self._log(f"search {sq}")
        try:
            raw = self._post_form(
                f"{MODELS}/pao-model-parcel-search-results.php", {"SearchQ": sq})
        except Exception as e:
            self._log(f"search error: {e}")
            return []
        try:
            rows = parse_search_results(json.loads(raw), cap=MAX_SEARCH_RESULTS)
        except json.JSONDecodeError:
            self._log("search: non-JSON response")
            return []
        self._log(f"search -> {len(rows)} rows")
        out: list[PropertyRecord] = []
        for parid, _owners, _situs in rows:
            if parid:
                out.append(self._fetch_record(parid))
        return out

    def _fetch_record(self, parid: str) -> PropertyRecord:
        self._get_opener()
        self._log(f"record parid={parid}")
        owner_body = urllib.parse.urlencode({
            "data": json.dumps({"parid": parid, "ownerType": "",
                                "parcel_type": "real_property"})
        }).encode()
        owner = self._raw(
            "POST", f"{MODELS}/pao-model-owner.php", owner_body,
            {"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
             "X-Requested-With": "XMLHttpRequest"})

        def _safe_get(model: str) -> str:
            try:
                return self._get(f"{MODELS}/{model}?parid={parid}")
            except Exception as e:
                self._log(f"{model} error: {e}")
                return ""

        rec = parse_manatee_record(
            parid,
            owner,
            sales_json=_safe_get("pao-model-sales.php"),
            value_json=_safe_get("pao-model-value-history.php"),
            buildings_json=_safe_get("pao-model-buildings.php"),
            land_json=_safe_get("pao-model-land.php"),
            source_url=f"{BASE_URL}/parcel/?parid={parid}",
        )
        self._log(f"parsed: owner={rec.owner_name!r} bldgs={rec.num_buildings} "
                  f"sales={len(rec.sales_history)}")
        return rec

    # ── BasePAOAdapter API ────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        pid = (parcel_id or "").strip()
        if not pid:
            raise ValueError("Manatee: empty parcel id")
        digits = "".join(ch for ch in pid if ch.isdigit())
        # try direct fetch first; if empty, fall back to parcel-id search
        rec = self._fetch_record(digits or pid)
        if rec.owner_name or rec.buildings or rec.sales_history:
            return rec
        recs = self._search([{"name": "ParcelId", "value": pid}])
        if not recs:
            raise ValueError(f"Manatee: no match for parcel {parcel_id!r}")
        return recs[0]

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if not name:
            return []
        parts = name.split(",", 1)
        if len(parts) == 2:
            crit = [{"name": "OwnLast", "value": parts[0].strip()},
                    {"name": "OwnFirst", "value": parts[1].strip()}]
        else:
            toks = name.split()
            crit = [{"name": "OwnLast", "value": toks[0]}]
            if len(toks) > 1:
                crit.append({"name": "OwnFirst", "value": " ".join(toks[1:])})
        return self._search(crit)

    def search_by_address(
        self,
        street_number: str = "",
        street_name: str = "",
        street_type: str = "",
        city: str = "",
        unit: str = "",
        zip_code: str = "",
    ) -> list[PropertyRecord]:
        addr = " ".join(x for x in (street_number, street_name, street_type) if x).strip()
        if not addr:
            return []
        return self._search([{"name": "Address", "value": addr}])
