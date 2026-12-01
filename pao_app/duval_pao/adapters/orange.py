"""
Orange County adapter (ocpafl.org) — plain-HTTP JSON API.

Protocol (verified live June 2026)
----------------------------------
The OCPA Angular site is backed by an UNauthenticated JSON API on Azure Front
Door. No browser, no bot gate, no cookies.

  API base: https://ocpa-mainsite-afd-standard.azurefd.net/

Search : GET api/QuickSearch/GetSearchByOwnerName?ownerName=&page=1&size=N&sortBy=&sortDir=
         GET api/QuickSearch/GetSearchInfoByAddress?address=&page=1&size=N&sortBy=&sortDir=
         GET api/QuickSearch/GetSearchInfoByParcel?pid=&page=1&size=N&sortBy=&sortDir=
         → rows {ownerName, propertyAddress, isHomestead, parcelId, totalCount}.
Detail : fan out api/PRC/* by the 15-digit parcelId (pid). NB: some endpoints
         take ?pid=, others ?PID= — both spellings are sent.
         Current roll year is uncertified (values = -1); the adapter refetches
         GetPRCPropertyValues with taxYear=prcTaxYear for certified values.
"""
from __future__ import annotations

import json
import os
import re
import ssl
import tempfile
import time as _time
import urllib.parse
import urllib.request

from ..models.property import PropertyRecord
from .base import BasePAOAdapter
from .orange_parser import parse_orange_record

API = "https://ocpa-mainsite-afd-standard.azurefd.net/"
MAX_SEARCH_RESULTS = 8


class OrangeAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_orange_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    def _get(self, path: str):
        headers = dict(self._default_headers())
        headers["Accept"] = "application/json, text/plain, */*"
        headers["Referer"] = "https://ocpaweb.ocpafl.org/"
        headers["Origin"] = "https://ocpaweb.ocpafl.org"
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        req = urllib.request.Request(API + path, headers=headers)
        with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as r:
            return json.loads(r.read().decode("utf-8", errors="replace"))

    def _try(self, path: str):
        try:
            return self._get(path)
        except Exception as e:
            self._log(f"GET {path} error: {e}")
            return None

    # ── detail (fan-out) ───────────────────────────────────────────────── #

    def _prc(self, pid: str) -> dict:
        pid_q = urllib.parse.quote(pid)
        general = self._try(f"api/PRC/GetPRCGeneralInfo?pid={pid_q}") or {}
        if isinstance(general, list):
            general = general[0] if general else {}
        values = self._try(f"api/PRC/GetPRCPropertyValues?PID={pid_q}") or []
        v0 = values[0] if isinstance(values, list) and values else {}
        # current roll uncertified (-1) → fetch the latest certified year
        if (v0.get("marketValue") in (None, -1)) and general.get("prcTaxYear"):
            cert = self._try(
                f"api/PRC/GetPRCPropertyValues?PID={pid_q}&taxYear={general['prcTaxYear']}")
            if isinstance(cert, list) and cert and cert[0].get("marketValue") not in (None, -1):
                values = cert
        data = {
            "general": general,
            "values": values,
            "bldg": self._try(f"api/PRC/GetPRCPropFeatBldg?pid={pid_q}") or [],
            "land": self._try(f"api/PRC/GetPRCPropFeatLand?pid={pid_q}") or [],
            "landarea": self._try(f"api/PRC/GetPRCPropFeatLandArea?pid={pid_q}") or {},
            "legal": self._try(f"api/PRC/GetPRCPropFeatLegal?pid={pid_q}") or {},
            "xfob": self._try(f"api/PRC/GetPRCPropFeatXfob?pid={pid_q}") or [],
            "certtaxes": self._try(f"api/PRC/GetPRCCertifiedTaxes?PID={pid_q}") or [],
            "sales": self._try(f"api/PRC/GetPRCSales?pid={pid_q}") or [],
        }
        if isinstance(data["landarea"], list):
            data["landarea"] = data["landarea"][0] if data["landarea"] else {}
        if isinstance(data["legal"], list):
            data["legal"] = data["legal"][0] if data["legal"] else {}
        return data

    def _record(self, pid: str) -> PropertyRecord | None:
        data = self._prc(pid)
        if not (data["general"] or data["bldg"]):
            return None
        rec = parse_orange_record(
            data, source_url=f"https://ocpaweb.ocpafl.org/parcelsearch?pid={pid}")
        self._log(f"parsed pid={pid}: owner={rec.owner_name!r} "
                  f"bldgs={rec.num_buildings} sales={len(rec.sales_history)}")
        return rec

    # ── search ─────────────────────────────────────────────────────────── #

    def _search(self, endpoint: str, key: str, value: str) -> list[PropertyRecord]:
        path = (f"api/QuickSearch/{endpoint}?{key}={urllib.parse.quote(value)}"
                f"&page=1&size={MAX_SEARCH_RESULTS}&sortBy=&sortDir=")
        rows = self._try(path) or []
        out: list[PropertyRecord] = []
        seen: set = set()
        for r in rows if isinstance(rows, list) else []:
            pid = _clean(r.get("parcelId"))
            if not pid or pid in seen:
                continue
            seen.add(pid)
            rec = self._record(pid)
            if rec is not None:
                out.append(rec)
            if len(out) >= MAX_SEARCH_RESULTS:
                break
        self._log(f"search {endpoint} {value!r} -> {len(out)} records")
        return out

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        pid = re.sub(r"[^0-9A-Za-z]", "", parcel_id or "")
        if not pid:
            raise ValueError("Orange: empty parcel id")
        rec = self._record(pid)
        if rec is None:
            raise ValueError(f"Orange: no match for parcel {parcel_id!r}")
        return rec

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if len(name) < 2:
            return []
        return self._search("GetSearchByOwnerName", "ownerName", name)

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
        return self._search("GetSearchInfoByAddress", "address", addr)


def _clean(s) -> str:
    return re.sub(r"\s+", " ", str(s if s is not None else "")).strip()
