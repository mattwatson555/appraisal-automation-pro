"""
County Property Appraiser Scraper
=================================
Multi-county property data -> normalized PropertyRecord -> Appraise-It Pro .rpti.

The package historically targeted Duval County (Jacksonville) only; it now
supports any county registered in ``counties.py``. Each county supplies an
adapter (parcel fetch + optional address/owner search) that produces the same
normalized ``PropertyRecord``, so Zillow merge, FEMA flood, and export stay
county-agnostic.

Quick start (active county = registry default, currently Duval):
    from duval_pao import get_property, search_address, search_owner

    prop = get_property("023364-0000")
    results = search_address(street_number="937", street_name="ETHAN ALLEN", street_type="ST")
    results = search_owner("SALAMEH")

Pick a specific county:
    from duval_pao import get_adapter
    clay = get_adapter("clay")
    prop = clay.get_by_parcel("...")
"""
from .adapters.base import BasePAOAdapter, SearchNotSupported
from .adapters.duval import DuvalPAOAdapter
from .counties import (
    COUNTIES,
    CountyConfig,
    county_display_names,
    default_county,
    enabled_counties,
    get_county_by_code,
    get_county_by_display_name,
)
from .models.property import (
    BuildingDetail,
    BuildingFeature,
    LandRecord,
    PropertyRecord,
    SaleRecord,
    ValueSummary,
)

# Cache one adapter instance per county code so we don't re-spin browsers etc.
_adapters: dict[str, BasePAOAdapter] = {}


def get_adapter(county_code: str | None = None, **kwargs) -> BasePAOAdapter:
    """
    Return a cached adapter for the given county code.
    If county_code is None, uses the registry's default county.
    """
    cfg = get_county_by_code(county_code) if county_code else default_county()
    if cfg.code not in _adapters:
        _adapters[cfg.code] = cfg.make_adapter(**kwargs)
    return _adapters[cfg.code]


# -- Backward-compatible module-level functions (operate on default county) -- #

def get_property(re_number: str) -> PropertyRecord:
    """Fetch a property by parcel / RE# from the default county. Fast path."""
    return get_adapter().get_by_parcel(re_number)


def search_address(
    street_number: str = "",
    street_name: str = "",
    street_type: str = "",
    city: str = "",
    unit: str = "",
    zip_code: str = "",
) -> list[PropertyRecord]:
    """Search by address in the default county. Uses browser automation."""
    return get_adapter().search_by_address(
        street_number=street_number,
        street_name=street_name,
        street_type=street_type,
        city=city,
        unit=unit,
        zip_code=zip_code,
    )


def search_owner(owner_name: str) -> list[PropertyRecord]:
    """Search by owner / business name in the default county."""
    return get_adapter().search_by_owner(owner_name)


__all__ = [
    "BasePAOAdapter",
    "SearchNotSupported",
    "DuvalPAOAdapter",
    "get_adapter",
    "COUNTIES",
    "CountyConfig",
    "county_display_names",
    "default_county",
    "enabled_counties",
    "get_county_by_code",
    "get_county_by_display_name",
    "get_property",
    "search_address",
    "search_owner",
    "PropertyRecord",
    "ValueSummary",
    "SaleRecord",
    "BuildingDetail",
    "BuildingFeature",
    "LandRecord",
]
