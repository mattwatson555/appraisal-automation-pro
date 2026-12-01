from dataclasses import dataclass, field
from typing import Optional


@dataclass
class SaleRecord:
    book_page: str
    sale_date: str
    sale_price: str
    deed_type: str
    qualified: str
    vacant_improved: str


@dataclass
class BuildingFeature:
    line: str
    feature_code: str
    description: str
    building: str
    length: str
    width: str
    total_units: str
    value: str


@dataclass
class LandRecord:
    line: str
    code: str
    use_description: str
    zoning: str
    front: str
    depth: str
    category: str
    land_units: str
    land_type: str
    land_value: str


@dataclass
class BuildingDetail:
    building_number: int
    site_address: str
    building_type: str
    year_built: str
    building_value: str
    stories: str
    bedrooms: str
    baths: str
    gross_area: str
    heated_area: str
    effective_area: str
    exterior_wall: str
    roof_structure: str
    roofing_cover: str
    interior_wall: str
    flooring: str
    heating_fuel: str
    heating_type: str
    air_conditioning: str


@dataclass
class ValueSummary:
    total_building_value_certified: str
    total_building_value_progress: str
    extra_feature_value_certified: str
    extra_feature_value_progress: str
    land_value_market_certified: str
    land_value_market_progress: str
    just_value_certified: str
    just_value_progress: str
    assessed_value_certified: str
    assessed_value_progress: str
    taxable_value_certified: str


@dataclass
class PropertyRecord:
    # Identity
    re_number: str
    owner_name: str
    mailing_address: str
    mailing_city_state_zip: str

    # Site
    site_address: str
    site_city_state_zip: str

    # Property detail
    tax_district: str
    property_use_code: str
    property_use_desc: str
    num_buildings: str
    subdivision_code: str
    subdivision_name: str
    total_area: str
    legal_description: list[str]
    official_record_book_page: str
    tile_number: str

    # Values
    values: ValueSummary

    # Related records
    sales_history: list[SaleRecord] = field(default_factory=list)
    extra_features: list[BuildingFeature] = field(default_factory=list)
    land_records: list[LandRecord] = field(default_factory=list)
    buildings: list[BuildingDetail] = field(default_factory=list)

    # Source
    source_url: str = ""
    fetch_timestamp: str = ""

    def to_dict(self) -> dict:
        import dataclasses
        return dataclasses.asdict(self)
