"""
County registry
===============
Central catalog of every supported county. The GUI dropdown, search routing,
and .rpti/MISMO export all read from here, so adding a county is a one-line
change.

Two ways to add a county:

  A) qPublic / Schneider county (the common case, ~30+ FL counties):
     Add one line to QPUBLIC_COUNTIES with the county's three endpoint IDs.
     No adapter file needed — the generic QPublicAdapter host handles it.

  B) Custom-platform county (in-house sites like Duval):
     Write adapters/<county>.py (BasePAOAdapter subclass), import it, and
     add a CountyConfig(...) entry to CUSTOM_COUNTIES.

Counties are keyed by their ``code`` (a short lowercase slug). Dropdown order
is CUSTOM_COUNTIES first, then QPUBLIC_COUNTIES.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Type

from .adapters.base import BasePAOAdapter
from .adapters.duval import DuvalPAOAdapter
from .adapters.grizzly import GrizzlyAdapter
from .adapters.gsa import GSAAdapter
from .adapters.baker import BakerAdapter
from .adapters.brevard import BrevardAdapter
from .adapters.charlotte import CharlotteAdapter
from .adapters.manatee import ManateeAdapter
from .adapters.volusia import VolusiaAdapter
from .adapters.putnam import PutnamAdapter
from .adapters.lake import LakeAdapter
from .adapters.hillsborough import HillsboroughAdapter
from .adapters.stlucie import StLucieAdapter
from .adapters.sarasota import SarasotaAdapter
from .adapters.polk import PolkAdapter
from .adapters.orange import OrangeAdapter
from .adapters.pinellas import PinellasAdapter
from .adapters.palmbeach import PalmBeachAdapter
from .adapters.santarosa import SantaRosaAdapter
from .adapters.osceola import OsceolaAdapter
from .adapters.highlands import HighlandsAdapter
from .adapters.leon import LeonAdapter
from .adapters.broward import BrowardAdapter
from .adapters.pasco import PascoAdapter
from .adapters.hernando import HernandoAdapter
from .adapters.escambia import EscambiaAdapter
from .adapters.miamidade import MiamiDadeAdapter
from .adapters.lee import LeeAdapter
from .adapters.martin import MartinAdapter
from .adapters.seminole import SeminoleAdapter
from .adapters.marion import MarionAdapter
from .adapters.collier import CollierAdapter
from .adapters.tyler import TylerAdapter
from .adapters.qpublic import QPublicAdapter


@dataclass(frozen=True)
class CountyConfig:
    code: str                       # short slug, e.g. "duval"
    display_name: str               # GUI dropdown label, e.g. "Duval (Jacksonville)"
    adapter_cls: Type[BasePAOAdapter]
    state: str = "FL"               # 2-letter state for the .rpti State field
    county_name: str = ""           # name for the .rpti County field; defaults to display root
    enabled: bool = True            # set False to hide a partially built county
    adapter_kwargs: dict = field(default_factory=dict)  # passed to the adapter ctor

    def make_adapter(self, **kwargs) -> BasePAOAdapter:
        # Merge registry-declared kwargs (e.g. qPublic IDs) with any call-time
        # kwargs (e.g. headless / timeout).
        ctor_kwargs = {**self.adapter_kwargs, **kwargs}
        adapter = self.adapter_cls(**ctor_kwargs)
        # Registry is the source of truth for output metadata, so an adapter
        # and its CountyConfig can't drift apart.
        adapter.county_code = self.code
        adapter.state = self.state
        adapter.county_name = self.county_name or self._derive_county_name()
        adapter.display_name = self.display_name
        return adapter

    def _derive_county_name(self) -> str:
        # "Duval (Jacksonville)" -> "Duval"
        return self.display_name.split("(")[0].strip()


def qpublic_county(
    code: str,
    display_name: str,
    app_id: str,
    layer_id: str,
    datasheet_page_id: str,
    county_name: str = "",
    state: str = "FL",
    enabled: bool = True,
) -> CountyConfig:
    """
    One-liner factory for a qPublic county. Read app_id / layer_id /
    datasheet_page_id off any datasheet URL on that county's qPublic site:

        Application.aspx?AppID=830&LayerID=15008&PageTypeID=4&PageID=6756&KeyValue=...
                                ^app_id     ^layer_id                  ^datasheet_page_id
    """
    return CountyConfig(
        code=code,
        display_name=display_name,
        adapter_cls=QPublicAdapter,
        state=state,
        county_name=county_name,
        enabled=enabled,
        adapter_kwargs={
            "app_id": app_id,
            "layer_id": layer_id,
            "datasheet_page_id": datasheet_page_id,
        },
    )



def grizzly_county(
    code: str,
    display_name: str,
    base_url: str,
    county_name: str = "",
    state: str = "FL",
    enabled: bool = True,
) -> CountyConfig:
    """
    One-liner factory for a GrizzlyLogic /gis/ county (bradfordappraiser.com,
    *.floridapa.com, suwanneepa.com, ...). A county is described entirely by
    its site's base URL; search + record protocol is shared (pure HTTP).
    """
    return CountyConfig(
        code=code,
        display_name=display_name,
        adapter_cls=GrizzlyAdapter,
        state=state,
        county_name=county_name,
        enabled=enabled,
        adapter_kwargs={"base_url": base_url},
    )



def gsa_county(
    code: str,
    display_name: str,
    base_url: str,
    county_name: str = "",
    state: str = "FL",
    enabled: bool = True,
) -> CountyConfig:
    """
    One-liner factory for a GSA Corp records-search county
    ({county}-search.gsacorp.io / county-branded domain like search.ncpafl.com).
    """
    return CountyConfig(
        code=code,
        display_name=display_name,
        adapter_cls=GSAAdapter,
        state=state,
        county_name=county_name,
        enabled=enabled,
        adapter_kwargs={"base_url": base_url},
    )


def tyler_county(
    code: str,
    display_name: str,
    base_url: str,
    county_name: str = "",
    state: str = "FL",
    enabled: bool = True,
) -> CountyConfig:
    """
    One-liner factory for a Tyler Technologies iasWorld county
    ({base}/_web/search/commonsearch.aspx + Datalet.aspx record pages).
    """
    return CountyConfig(
        code=code,
        display_name=display_name,
        adapter_cls=TylerAdapter,
        state=state,
        county_name=county_name,
        enabled=enabled,
        adapter_kwargs={"base_url": base_url},
    )


# ── Custom-platform counties (one adapter file each) ──────────────────── #

CUSTOM_COUNTIES: list[CountyConfig] = [
    CountyConfig(
        code="duval",
        display_name="Duval (Jacksonville)",
        adapter_cls=DuvalPAOAdapter,
        state="FL",
        county_name="Duval",
    ),
    CountyConfig(
        code="baker",
        display_name="Baker (Macclenny)",
        adapter_cls=BakerAdapter,
        state="FL",
        county_name="Baker",
    ),
    CountyConfig(
        code="brevard",
        display_name="Brevard (Melbourne/Titusville)",
        adapter_cls=BrevardAdapter,
        state="FL",
        county_name="Brevard",
    ),
    CountyConfig(
        code="charlotte",
        display_name="Charlotte (Punta Gorda/Port Charlotte)",
        adapter_cls=CharlotteAdapter,
        state="FL",
        county_name="Charlotte",
    ),
    CountyConfig(
        code="manatee",
        display_name="Manatee (Bradenton)",
        adapter_cls=ManateeAdapter,
        state="FL",
        county_name="Manatee",
    ),
    CountyConfig(
        code="volusia",
        display_name="Volusia (Daytona Beach/DeLand)",
        adapter_cls=VolusiaAdapter,
        state="FL",
        county_name="Volusia",
    ),
    CountyConfig(
        code="putnam",
        display_name="Putnam (Palatka)",
        adapter_cls=PutnamAdapter,
        state="FL",
        county_name="Putnam",
    ),
    CountyConfig(
        code="lake",
        display_name="Lake (Tavares)",
        adapter_cls=LakeAdapter,
        state="FL",
        county_name="Lake",
    ),
    CountyConfig(
        code="hillsborough",
        display_name="Hillsborough (Tampa)",
        adapter_cls=HillsboroughAdapter,
        state="FL",
        county_name="Hillsborough",
    ),
    CountyConfig(
        code="stlucie",
        display_name="St. Lucie (Fort Pierce)",
        adapter_cls=StLucieAdapter,
        state="FL",
        county_name="St. Lucie",
    ),
    CountyConfig(
        code="sarasota",
        display_name="Sarasota (Sarasota)",
        adapter_cls=SarasotaAdapter,
        state="FL",
        county_name="Sarasota",
    ),
    CountyConfig(
        code="polk",
        display_name="Polk (Bartow)",
        adapter_cls=PolkAdapter,
        state="FL",
        county_name="Polk",
    ),
    CountyConfig(
        code="orange",
        display_name="Orange (Orlando)",
        adapter_cls=OrangeAdapter,
        state="FL",
        county_name="Orange",
    ),
    CountyConfig(
        code="pinellas",
        display_name="Pinellas (Clearwater)",
        adapter_cls=PinellasAdapter,
        state="FL",
        county_name="Pinellas",
    ),
    CountyConfig(
        code="palmbeach",
        display_name="Palm Beach (West Palm Beach)",
        adapter_cls=PalmBeachAdapter,
        state="FL",
        county_name="Palm Beach",
    ),
    CountyConfig(
        code="santarosa",
        display_name="Santa Rosa (Milton)",
        adapter_cls=SantaRosaAdapter,
        state="FL",
        county_name="Santa Rosa",
    ),
    CountyConfig(
        code="osceola",
        display_name="Osceola (Kissimmee)",
        adapter_cls=OsceolaAdapter,
        state="FL",
        county_name="Osceola",
    ),
    CountyConfig(
        code="highlands",
        display_name="Highlands (Sebring)",
        adapter_cls=HighlandsAdapter,
        state="FL",
        county_name="Highlands",
    ),
    CountyConfig(
        code="leon",
        display_name="Leon (Tallahassee)",
        adapter_cls=LeonAdapter,
        state="FL",
        county_name="Leon",
    ),
    CountyConfig(
        code="broward",
        display_name="Broward (Fort Lauderdale)",
        adapter_cls=BrowardAdapter,
        state="FL",
        county_name="Broward",
    ),
    CountyConfig(
        code="pasco",
        display_name="Pasco (Dade City)",
        adapter_cls=PascoAdapter,
        state="FL",
        county_name="Pasco",
    ),
    CountyConfig(
        code="hernando",
        display_name="Hernando (Brooksville)",
        adapter_cls=HernandoAdapter,
        state="FL",
        county_name="Hernando",
    ),
    CountyConfig(
        code="escambia",
        display_name="Escambia (Pensacola)",
        adapter_cls=EscambiaAdapter,
        state="FL",
        county_name="Escambia",
    ),
    CountyConfig(
        code="miamidade",
        display_name="Miami-Dade (Miami)",
        adapter_cls=MiamiDadeAdapter,
        state="FL",
        county_name="Miami-Dade",
    ),
    CountyConfig(
        code="lee",
        display_name="Lee (Fort Myers)",
        adapter_cls=LeeAdapter,
        state="FL",
        county_name="Lee",
    ),
    CountyConfig(
        code="martin",
        display_name="Martin (Stuart)",
        adapter_cls=MartinAdapter,
        state="FL",
        county_name="Martin",
    ),
    CountyConfig(
        code="seminole",
        display_name="Seminole (Sanford)",
        adapter_cls=SeminoleAdapter,
        state="FL",
        county_name="Seminole",
    ),
    CountyConfig(
        code="marion",
        display_name="Marion (Ocala)",
        adapter_cls=MarionAdapter,
        state="FL",
        county_name="Marion",
    ),
    CountyConfig(
        code="collier",
        display_name="Collier (Naples)",
        adapter_cls=CollierAdapter,
        state="FL",
        county_name="Collier",
    ),
]


# ── GrizzlyLogic counties (one line each — shared HTTP adapter) ───────── #
# Verified live June 2026: quickSearch GET + showDetails POST per county.

GRIZZLY_COUNTIES: list[CountyConfig] = [
    grizzly_county(
        code="bradford",
        display_name="Bradford (Starke)",
        base_url="https://www.bradfordappraiser.com",
        county_name="Bradford",
    ),
    grizzly_county(
        code="union",
        display_name="Union (Lake Butler)",
        base_url="https://union.floridapa.com",
        county_name="Union",
    ),
    grizzly_county(
        code="columbia",
        display_name="Columbia (Lake City)",
        base_url="https://columbia.floridapa.com",
        county_name="Columbia",
    ),
    grizzly_county(
        code="suwannee",
        display_name="Suwannee (Live Oak)",
        base_url="https://www.suwanneepa.com",
        county_name="Suwannee",
    ),
    grizzly_county(
        code="desoto",
        display_name="DeSoto (Arcadia)",
        base_url="https://www.desotopa.com",
        county_name="DeSoto",
    ),
    grizzly_county(
        code="okeechobee",
        display_name="Okeechobee (Okeechobee)",
        base_url="https://www.okeechobeepa.com",
        county_name="Okeechobee",
    ),
]


# ── GSA Corp counties (one line each — shared HTTP adapter) ───────────── #
# Verified live June 2026: unified GET search + /parcel pages. Richest custom
# platform so far (PAO-sourced beds/baths/roof/AC/stories).

GSA_COUNTIES: list[CountyConfig] = [
    gsa_county(
        code="nassau",
        display_name="Nassau (Fernandina Beach)",
        base_url="https://search.ncpafl.com",
        county_name="Nassau",
    ),
]


# ── Tyler iasWorld counties (one line each — shared Playwright adapter) ── #
# Verified live June 2026: commonsearch.aspx + Datalet.aspx Summary pages.

TYLER_COUNTIES: list[CountyConfig] = [
    tyler_county(
        code="citrus",
        display_name="Citrus (Inverness)",
        base_url="https://www.citruspa.org",
        county_name="Citrus",
    ),
]


# ── qPublic / Schneider counties (one line each — no adapter file) ────── #
# To add a qPublic county: drop a qpublic_county(...) line here with its IDs.

QPUBLIC_COUNTIES: list[CountyConfig] = [
    qpublic_county(
        code="clay",
        display_name="Clay (Green Cove Springs)",
        app_id="830",
        layer_id="15008",
        datasheet_page_id="6756",
        county_name="Clay",
    ),
    qpublic_county(
        code="levy",
        display_name="Levy (Bronson)",
        app_id="930",
        layer_id="18185",
        datasheet_page_id="8127",
        county_name="Levy",
    ),
    qpublic_county(
        code="stjohns",
        display_name="St. Johns (St. Augustine)",
        app_id="960",
        layer_id="21179",
        datasheet_page_id="9059",
        county_name="St. Johns",
    ),
    qpublic_county(
        code="alachua",
        display_name="Alachua (Gainesville)",
        app_id="1081",
        layer_id="26490",
        datasheet_page_id="10770",
        county_name="Alachua",
    ),
    qpublic_county(
        code="flagler",
        display_name="Flagler (Bunnell)",
        app_id="598",
        layer_id="9801",
        datasheet_page_id="4330",
        county_name="Flagler",
    ),
    # ── Harvested 2026-06 via live browser session (all verified) ────── #
    qpublic_county(
        code="bay",
        display_name="Bay (Panama City)",
        app_id="834",
        layer_id="15170",
        datasheet_page_id="6825",
        county_name="Bay",
    ),
    qpublic_county(
        code="calhoun",
        display_name="Calhoun (Blountstown)",
        app_id="829",
        layer_id="15004",
        datasheet_page_id="6750",
        county_name="Calhoun",
    ),
    qpublic_county(
        code="dixie",
        display_name="Dixie (Cross City)",
        app_id="867",
        layer_id="16385",
        datasheet_page_id="7232",
        county_name="Dixie",
    ),
    qpublic_county(
        code="franklin",
        display_name="Franklin (Apalachicola)",
        app_id="816",
        layer_id="14540",
        datasheet_page_id="6407",
        county_name="Franklin",
    ),
    qpublic_county(
        code="gadsden",
        display_name="Gadsden (Quincy)",
        app_id="814",
        layer_id="14537",
        datasheet_page_id="6817",
        county_name="Gadsden",
    ),
    qpublic_county(
        code="gilchrist",
        display_name="Gilchrist (Trenton)",
        app_id="820",
        layer_id="15174",
        datasheet_page_id="6883",
        county_name="Gilchrist",
    ),
    qpublic_county(
        code="glades",
        display_name="Glades (Moore Haven)",
        app_id="818",
        layer_id="14562",
        datasheet_page_id="6422",
        county_name="Glades",
    ),
    qpublic_county(
        code="gulf",
        display_name="Gulf (Port St. Joe)",
        app_id="819",
        layer_id="15077",
        datasheet_page_id="6971",
        county_name="Gulf",
    ),
    qpublic_county(
        code="hamilton",
        display_name="Hamilton (Jasper)",
        app_id="817",
        layer_id="14544",
        datasheet_page_id="6411",
        county_name="Hamilton",
    ),
    qpublic_county(
        code="hardee",
        display_name="Hardee (Wauchula)",
        app_id="813",
        layer_id="14471",
        datasheet_page_id="6254",
        county_name="Hardee",
    ),
    qpublic_county(
        code="hendry",
        display_name="Hendry (LaBelle)",
        app_id="1105",
        layer_id="27399",
        datasheet_page_id="11143",
        county_name="Hendry",
    ),
    qpublic_county(
        code="holmes",
        display_name="Holmes (Bonifay)",
        app_id="821",
        layer_id="14700",
        datasheet_page_id="6567",
        county_name="Holmes",
    ),
    qpublic_county(
        code="indianriver",
        display_name="Indian River (Vero Beach)",
        app_id="1109",
        layer_id="27655",
        datasheet_page_id="11279",
        county_name="Indian River",
    ),
    qpublic_county(
        code="jackson",
        display_name="Jackson (Marianna)",
        app_id="851",
        layer_id="15884",
        datasheet_page_id="13353",
        county_name="Jackson",
    ),
    qpublic_county(
        code="jefferson",
        display_name="Jefferson (Monticello)",
        app_id="866",
        layer_id="16381",
        datasheet_page_id="7228",
        county_name="Jefferson",
    ),
    qpublic_county(
        code="lafayette",
        display_name="Lafayette (Mayo)",
        app_id="1396",
        layer_id="47258",
        datasheet_page_id="19929",
        county_name="Lafayette",
    ),
    qpublic_county(
        code="liberty",
        display_name="Liberty (Bristol)",
        app_id="828",
        layer_id="15003",
        datasheet_page_id="13690",
        county_name="Liberty",
    ),
    qpublic_county(
        code="madison",
        display_name="Madison (Madison)",
        app_id="911",
        layer_id="17548",
        datasheet_page_id="7848",
        county_name="Madison",
    ),
    qpublic_county(
        code="monroe",
        display_name="Monroe (Key West)",
        app_id="605",
        layer_id="9946",
        datasheet_page_id="7635",
        county_name="Monroe",
    ),
    qpublic_county(
        code="okaloosa",
        display_name="Okaloosa (Crestview)",
        app_id="855",
        layer_id="15999",
        datasheet_page_id="7114",
        county_name="Okaloosa",
    ),
    qpublic_county(
        code="sumter",
        display_name="Sumter (Bushnell)",
        app_id="1207",
        layer_id="36374",
        datasheet_page_id="13872",
        county_name="Sumter",
    ),
    qpublic_county(
        code="taylor",
        display_name="Taylor (Perry)",
        app_id="792",
        layer_id="11749",
        datasheet_page_id="5270",
        county_name="Taylor",
    ),
    qpublic_county(
        code="wakulla",
        display_name="Wakulla (Crawfordville)",
        app_id="836",
        layer_id="15205",
        datasheet_page_id="6833",
        county_name="Wakulla",
    ),
    qpublic_county(
        code="walton",
        display_name="Walton (DeFuniak Springs)",
        app_id="835",
        layer_id="15172",
        datasheet_page_id="6829",
        county_name="Walton",
    ),
    qpublic_county(
        code="washington",
        display_name="Washington (Chipley)",
        app_id="896",
        layer_id="16944",
        datasheet_page_id="7615",
        county_name="Washington",
    ),
]


COUNTIES: list[CountyConfig] = CUSTOM_COUNTIES + GRIZZLY_COUNTIES + GSA_COUNTIES + TYLER_COUNTIES + QPUBLIC_COUNTIES


# ── Lookup helpers ────────────────────────────────────────────────────── #

_BY_CODE: dict[str, CountyConfig] = {c.code: c for c in COUNTIES}
_BY_NAME: dict[str, CountyConfig] = {c.display_name: c for c in COUNTIES}


def enabled_counties() -> list[CountyConfig]:
    """Counties to expose in the GUI, in dropdown order."""
    return [c for c in COUNTIES if c.enabled]


def county_display_names() -> list[str]:
    """Dropdown labels for enabled counties."""
    return [c.display_name for c in enabled_counties()]


def get_county_by_code(code: str) -> CountyConfig:
    return _BY_CODE[code]


def get_county_by_display_name(name: str) -> CountyConfig:
    return _BY_NAME[name]


def default_county() -> CountyConfig:
    """First enabled county — used as the GUI's initial selection."""
    enabled = enabled_counties()
    if not enabled:
        raise RuntimeError("No counties enabled in the registry")
    return enabled[0]
