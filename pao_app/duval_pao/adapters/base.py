"""
Base adapter interface for county Property Appraiser sites.

Every county adapter produces normalized ``PropertyRecord`` objects so the
rest of the pipeline (Zillow merge, FEMA flood, .rpti / MISMO export, the GUI)
stays completely county-agnostic.

To add a new county:
    1. Subclass ``BasePAOAdapter`` (typically in adapters/<county>.py).
    2. Implement get_by_parcel() and, if the site supports it,
       search_by_address() / search_by_owner().
    3. Register it in duval_pao/counties.py.

A subclass only *must* implement ``get_by_parcel``. The search methods have
safe default implementations that raise ``SearchNotSupported`` so a county can
ship parcel-only first and add address/owner search later.
"""
from __future__ import annotations

import abc
import ssl
import urllib.request

from ..models.property import PropertyRecord


class SearchNotSupported(Exception):
    """Raised when a county adapter doesn't (yet) support a search mode."""


class BasePAOAdapter(abc.ABC):
    """
    Common interface + shared HTTP helper for county PAO adapters.

    Subclasses set the class-level metadata (or pass it through __init__) and
    implement the fetch/search methods.
    """

    # Human-facing + output metadata. Subclasses should override these.
    county_code: str = ""          # short slug, e.g. "duval"
    county_name: str = ""          # name used in the .rpti County field, e.g. "Duval"
    state: str = "FL"              # 2-letter state used in the .rpti State field
    display_name: str = ""         # label shown in the GUI dropdown

    def __init__(self, timeout: int = 20, headless: bool = True):
        self.timeout = timeout
        self.headless = headless

    # ── Required ───────────────────────────────────────────────────────── #

    @abc.abstractmethod
    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        """Fetch a single property by its parcel / RE number."""
        raise NotImplementedError

    # ── Optional search modes (override to enable) ─────────────────────── #

    def search_by_address(
        self,
        street_number: str = "",
        street_name: str = "",
        street_type: str = "",
        city: str = "",
        unit: str = "",
        zip_code: str = "",
    ) -> list[PropertyRecord]:
        raise SearchNotSupported(
            f"{self.display_name or self.county_code}: address search not implemented yet"
        )

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        raise SearchNotSupported(
            f"{self.display_name or self.county_code}: owner search not implemented yet"
        )

    # ── Capability flags (drive GUI enable/disable) ────────────────────── #

    @property
    def supports_address_search(self) -> bool:
        return type(self).search_by_address is not BasePAOAdapter.search_by_address

    @property
    def supports_owner_search(self) -> bool:
        return type(self).search_by_owner is not BasePAOAdapter.search_by_owner

    # ── Shared HTTP GET helper ─────────────────────────────────────────── #

    # A reasonable default UA; subclasses can override HEADERS entirely.
    UA = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )

    def _default_headers(self) -> dict:
        return {
            "User-Agent": self.UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

    def _http_get(self, url: str, headers: dict | None = None) -> str:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        req = urllib.request.Request(url, headers=headers or self._default_headers())
        with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as r:
            return r.read().decode("utf-8", errors="replace")
