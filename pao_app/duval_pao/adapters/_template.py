"""
TEMPLATE county adapter — copy this file to adapters/<county>.py and fill it in.

This is a *starting skeleton*, not a working adapter. Every Property Appraiser
site differs in URL, form layout, and HTML structure, so the parser
(_parse_detail) must be written against that specific site's real HTML.

Workflow to add a county:
  1.  Copy this file to adapters/<county>.py and rename the class.
  2.  Set BASE_URL / DETAIL_URL / SEARCH_URL for that county's PAO site.
  3.  Implement _parse_detail() to map that site's HTML -> PropertyRecord.
      (Open a known parcel's detail page, inspect the HTML, map the fields.
       The Duval parser in adapters/parser.py is a worked reference.)
  4.  Implement search_by_address / search_by_owner if the site supports them.
      Many ASP.NET PAO sites need Playwright (see duval.py); simpler sites
      may accept a plain query-string GET.
  5.  Register it in counties.py:  import the class, add one CountyConfig(...).
  6.  Test:  python -c "from duval_pao import get_adapter; \
             print(get_adapter('<code>').get_by_parcel('<known parcel>').owner_name)"

Until _parse_detail is implemented, get_by_parcel() raises NotImplementedError,
so the county can be registered with enabled=False while it's in progress.
"""
from __future__ import annotations

from ..models.property import PropertyRecord, ValueSummary
from .base import BasePAOAdapter, SearchNotSupported


class TemplatePAOAdapter(BasePAOAdapter):
    # Registry overrides these via CountyConfig, but set sensible defaults.
    county_code  = "template"
    county_name  = "Template"
    state        = "FL"
    display_name = "Template County"

    # --- Site endpoints (CHANGE THESE) ------------------------------------ #
    BASE_URL   = "https://REPLACE-ME.example.gov"
    DETAIL_URL = BASE_URL + "/Detail"      # however that county exposes a parcel page
    SEARCH_URL = BASE_URL + "/Search"

    # --- Required: parcel fetch ------------------------------------------- #

    def get_by_parcel(self, parcel_id: str) -> PropertyRecord:
        parcel_clean = parcel_id.replace("-", "").replace(" ", "")
        # Most sites are a GET; adjust the URL shape for this county.
        url = f"{self.DETAIL_URL}?parcel={parcel_clean}"
        html = self._http_get(url)
        return self._parse_detail(html, source_url=url)

    # --- Required: the county-specific HTML -> PropertyRecord mapping ----- #

    def _parse_detail(self, html: str, source_url: str = "") -> PropertyRecord:
        """
        Map this county's detail-page HTML into a normalized PropertyRecord.
        Use BeautifulSoup; mirror the structure of adapters/parser.py.

        Fill as many fields as the county publishes — anything left blank
        gets filled by Zillow / FEMA downstream, so partial coverage is fine
        to start. At minimum populate: re_number, owner_name, site_address,
        site_city_state_zip, and one BuildingDetail.
        """
        raise NotImplementedError(
            f"{self.display_name}: _parse_detail not implemented yet. "
            "Inspect a real detail page and map its fields here."
        )

    # --- Optional: search modes ------------------------------------------- #
    # Delete these overrides to leave the modes reported as unsupported, or
    # implement them (Playwright for ASP.NET postback sites; see duval.py).

    def search_by_address(self, street_number="", street_name="",
                          street_type="", city="", unit="", zip_code="") -> list[PropertyRecord]:
        raise SearchNotSupported(f"{self.display_name}: address search not implemented yet")

    def search_by_owner(self, owner_name: str) -> list[PropertyRecord]:
        raise SearchNotSupported(f"{self.display_name}: owner search not implemented yet")
