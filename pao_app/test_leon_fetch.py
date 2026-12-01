"""
Live fetch test for Leon County (search.leonpa.gov) — plain HTTP.

    python test_leon_fetch.py                                  # default parcel
    python test_leon_fetch.py --parcel "111730  D0080"
    python test_leon_fetch.py --owner "ROBBINS"
    python test_leon_fetch.py --addr "BETTON"

Debug log: %TEMP%\\aap_leon_debug.log
"""
from __future__ import annotations

import argparse
import sys

from duval_pao.counties import get_county_by_code

DEFAULT_PARCEL = "111730  D0080"   # ROBBINS, 1037 BETTON RD TALLAHASSEE (SFR 1938)


def show(rec, verbose=False):
    v = rec.values
    print(f"  parcel : {rec.re_number}")
    print(f"  owner  : {rec.owner_name}")
    print(f"  site   : {rec.site_address} | {rec.site_city_state_zip}")
    print(f"  mail   : {rec.mailing_address} | {rec.mailing_city_state_zip}")
    print(f"  use    : {rec.property_use_code} {rec.property_use_desc}   sub: {rec.subdivision_name}   acres: {rec.total_area}")
    print(f"  values : land {v.land_value_market_certified} | impr "
          f"{v.total_building_value_certified} | just {v.just_value_certified} | "
          f"assessed {v.assessed_value_certified} | taxable {v.taxable_value_certified}")
    if rec.sales_history:
        s = rec.sales_history[0]
        print(f"  sale   : {s.sale_date} {s.sale_price} {s.deed_type} OR {s.book_page} ({s.vacant_improved})")
    for b in rec.buildings:
        print(f"  bldg {b.building_number}: {b.building_type} {b.year_built} | "
              f"heated {b.heated_area} gross {b.gross_area} beds {b.bedrooms} "
              f"baths {b.baths} stories {b.stories}")
        print(f"           ext {b.exterior_wall} | roof {b.roofing_cover} / {b.roof_structure}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parcel")
    ap.add_argument("--owner")
    ap.add_argument("--addr")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    adapter = get_county_by_code("leon").make_adapter()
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
    if args.parcel or not did:
        p = args.parcel or DEFAULT_PARCEL
        print(f"\n== parcel fetch: {p!r} ==")
        show(adapter.get_by_parcel(p), args.verbose)

    print("\nDone.")


if __name__ == "__main__":
    sys.exit(main())
