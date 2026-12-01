"""
Sarasota County adapter (sc-pa.com / ags3.scgov.net) — plain-HTTP ArcGIS JSON.

Protocol (verified live June 2026)
----------------------------------
The county's public ArcGIS server hosts two CAMA FeatureServer layers; no bot
gate, no auth, no browser. Query with ``f=json``.

  ParcelAppraisal2/FeatureServer/0  — building chars + self-consistent values.
  ParcelProperty/FeatureServer/0    — bedrooms + mailing + situs city/state/zip.

Search : {layer}/query?where=<sql>&outFields=*&returnGeometry=false&f=json
         address → ParcelProperty  where fulladdress LIKE '%...%'
         owner   → ParcelAppraisal2 where name1 LIKE '%...%'
         parcel  → where account='{10-digit account}'
Detail : query both layers by account, merge.

ids: ``account`` = 10-digit zero-padded parcel account (== strap without dashes).
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time as _time
import urllib.parse

from ..models.property import PropertyRecord
from .base import BasePAOAdapter
from .sarasota_parser import parse_sarasota_record

AGS = "https://ags3.scgov.net/server/rest/services/Hosted/"
APPR = AGS + "ParcelAppraisal2/FeatureServer/0/query"
PROP = AGS + "ParcelProperty/FeatureServer/0/query"
MAX_SEARCH_RESULTS = 12


class SarasotaAdapter(BasePAOAdapter):

    def _log(self, msg: str):
        try:
            path = os.path.join(tempfile.gettempdir(), "aap_sarasota_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"[{_time.strftime('%H:%M:%S')}] {msg}\n")
        except Exception:
            pass

    def _query(self, layer: str, where: str, out: str = "*") -> list[dict]:
        params = {"where": where, "outFields": out,
                  "returnGeometry": "false", "f": "json"}
        url = layer + "?" + urllib.parse.urlencode(params)
        try:
            data = json.loads(self._http_get(url))
        except Exception as e:
            self._log(f"query {where!r} error: {e}")
            return []
        if isinstance(data, dict) and data.get("error"):
            self._log(f"query {where!r} arcgis-error: {data['error']}")
            return []
        return [f.get("attributes", {})
                for f in (data.get("features") or [])]

    @staticmethod
    def _esc(s: str) -> str:
        return (s or "").replace("'", "''")

    def _appr(self, account: str) -> dict:
        rows = self._query(APPR, f"account='{self._esc(account)}'")
        return rows[0] if rows else {}

    def _prop(self, account: str) -> dict:
        rows = self._query(PROP, f"account='{self._esc(account)}'")
        return rows[0] if rows else {}

    def _record_by_account(self, account: str) -> PropertyRecord | None:
        appr = self._appr(account)
        prop = self._prop(account)
        if not appr and not prop:
            return None
        rec = parse_sarasota_record(
            appr, prop, source_url=APPR + f"?where=account='{account}'")
        self._log(f"parsed account={account}: owner={rec.owner_name!r} "
                  f"bldgs={rec.num_buildings} beds="
                  f"{rec.buildings[0].bedrooms if rec.buildings else '-'}")
        return rec

    def _records(self, accounts: list[str]) -> list[PropertyRecord]:
        out: list[PropertyRecord] = []
        seen: set = set()
        for acct in accounts:
            if acct in seen:
                continue
            seen.add(acct)
            rec = self._record_by_account(acct)
            if rec is not None:
                out.append(rec)
            if len(out) >= MAX_SEARCH_RESULTS:
                break
        return out

    # ── BasePAOAdapter API ─────────────────────────────────────────────── #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        pid = (parcel_id or "").strip()
        digits = re.sub(r"\D", "", pid)
        if not digits:
            raise ValueError("Sarasota: empty parcel id")
        account = digits.zfill(10)
        rec = self._record_by_account(account)
        if rec is None:
            raise ValueError(f"Sarasota: no match for parcel {parcel_id!r}")
        return rec

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        name = (owner_name or "").strip()
        if len(name) < 2:
            return []
        rows = self._query(APPR, f"name1 LIKE '%{self._esc(name.upper())}%'",
                           out="account")
        accts = [_a for r in rows if (_a := str(r.get("account") or "").strip())]
        return self._records(accts)

    def search_by_address(
        self,
        street_number: str = "",
        street_name: str = "",
        street_type: str = "",
        city: str = "",
        unit: str = "",
        zip_code: str = "",
    ) -> list[PropertyRecord]:
        term = " ".join(x for x in (street_number, street_name, street_type) if x).strip()
        if not term:
            return []
        rows = self._query(PROP, f"fulladdress LIKE '%{self._esc(term.upper())}%'",
                           out="account")
        accts = [_a for r in rows if (_a := str(r.get("account") or "").strip())]
        return self._records(accts)
