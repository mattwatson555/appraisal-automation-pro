"""
Live fetch test for St. Lucie County (api.paslc.gov) — plain-HTTP JSON API.

    python test_stlucie_fetch.py                              # default propertyId
    python test_stlucie_fetch.py --pid 25028
    python test_stlucie_fetch.py --parcel 2415-703-0130-200-0
    python test_stlucie_fetch.py --owner "SMITH"
    python test_stlucie_fetch.py --addr "OLEANDER"

Debug log: %TEMP%\\aap_stlucie_debug.log
"""
from __future__ import annotations

import argparse
import sys

from duval_pao.counties import get_county_by_code

DEFAULT_PID = "25028"   # 1707 OLEANDER BLVD, FORT PIERCE (SFR)


def show(rec, verbose=False):
    v = rec.values
    print(f"  parcel : {rec.re_number}   STR: {rec.tile_number}")
    print(f"  owner  : {rec.owner_name}")
    print(f"  site   : {rec.site_address} | {rec.site_city_state_zip}")
    print(f"  mail   : {rec.mailing_address} | {rec.mailing_city_state_zip}")
    print(f"  use    : {rec.property_use_code} {rec.property_use_desc}   "
          f"district: {rec.tax_district}   bldgs: {rec.num_buildings}")
    print(f"  values : land {v.land_value_market_certified} | impr "
          f"{v.total_building_value_certified} | XF {v.extra_feature_value_certified} | "
          f"just {v.just_value_certified} | assessed {v.assessed_value_certified} | "
          f"taxable {v.taxable_value_certified}")
    if rec.sales_history:
        s = rec.sales_history[0]
        print(f"  sale   : {s.sale_date} {s.sale_price} {s.deed_type} "
              f"OR {s.book_page} [{s.qualified}]")
    for b in rec.buildings:
        print(f"  bldg {b.building_number}: {b.building_type} {b.year_built} | "
              f"living {b.heated_area} gross {b.gross_area} beds {b.bedrooms} "
              f"baths {b.baths} stories {b.stories}")
        print(f"           ext {b.exterior_wall} | roof {b.roofing_cover} "
              f"/ {b.roof_structure} | heat {b.heating_type} | A/C {b.air_conditioning}")
    for l in rec.land_records:
        print(f"  land {l.line}: zoning {l.zoning} {l.land_type} units {l.land_units} -> {l.land_value}")
    if verbose:
        for x in rec.extra_features:
            print(f"  feat  : {x.feature_code} {x.description} units {x.total_units}")
        for ln in rec.legal_description:
            print(f"  legal : {ln[:90]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid")
    ap.add_argument("--parcel")
    ap.add_argument("--owner")
    ap.add_argument("--addr")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    adapter = get_county_by_code("stlucie").make_adapter()
    did = False

    if args.owner:
        print(f"\n== owner search: {args.owner!r} ==")
        recs = adapter.search_by_owner(args.owner)
        print(f"{len(recs)} record(s)")
        for r in recs[:5]:
            show(r, args.verbose)
            print("  --")
        did = True
    if args.addr:
        print(f"\n== address search: {args.addr!r} ==")
        recs = adapter.search_by_address(street_name=args.addr)
        print(f"{len(recs)} record(s)")
        for r in recs[:5]:
            show(r, args.verbose)
            print("  --")
        did = True
    if args.parcel:
        print(f"\n== parcel fetch: {args.parcel!r} ==")
        show(adapter.get_by_parcel(args.parcel), args.verbose)
        did = True
    if args.pid or not did:
        p = args.pid or DEFAULT_PID
        print(f"\n== propertyId fetch: {p!r} ==")
        show(adapter.get_by_parcel(p), args.verbose)

    print("\nDone.")


if __name__ == "__main__":
    sys.exit(main())
