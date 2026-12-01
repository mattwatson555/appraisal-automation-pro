"""
Live fetch test for Manatee County (manateepao.gov) — plain HTTP.

    python test_manatee_fetch.py                       # default parcel
    python test_manatee_fetch.py --parcel 1063001307
    python test_manatee_fetch.py --owner "SMITH, JOHN"
    python test_manatee_fetch.py --addr "4515 BARRACUDA DR"

Debug log: %TEMP%\\aap_manatee_debug.log
"""
from __future__ import annotations

import argparse
import sys

from duval_pao.counties import get_county_by_code

DEFAULT_PARCEL = "1063001307"   # JOHNSON, 4515 BARRACUDA DR BRADENTON


def show(rec, verbose=False):
    v = rec.values
    print(f"  parid  : {rec.re_number}   STR: {rec.tile_number}")
    print(f"  owner  : {rec.owner_name}")
    print(f"  site   : {rec.site_address} | {rec.site_city_state_zip}")
    print(f"  mail   : {rec.mailing_address} | {rec.mailing_city_state_zip}")
    print(f"  use    : {rec.property_use_code} {rec.property_use_desc}"
          f"   bldgs: {rec.num_buildings}   acres: {rec.total_area}")
    print(f"  values : land {v.land_value_market_certified} | impr "
          f"{v.total_building_value_certified} | just {v.just_value_certified} | "
          f"assessed {v.assessed_value_certified} | taxable {v.taxable_value_certified}")
    if rec.sales_history:
        s = rec.sales_history[0]
        print(f"  sale   : {s.sale_date} {s.sale_price} {s.deed_type} "
              f"OR {s.book_page} ({s.vacant_improved})")
    for b in rec.buildings:
        print(f"  bldg {b.building_number}: {b.building_type} {b.year_built} "
              f"heated {b.heated_area} / gross {b.gross_area} beds {b.bedrooms} "
              f"baths {b.baths} | {b.exterior_wall} | {b.roofing_cover}")
    if verbose:
        for ln in rec.legal_description:
            print(f"  legal  : {ln[:90]}")
        for l in rec.land_records:
            print(f"  land   : type {l.land_type} units {l.land_units}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parcel")
    ap.add_argument("--owner")
    ap.add_argument("--addr")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    adapter = get_county_by_code("manatee").make_adapter()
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
        pin = args.parcel or DEFAULT_PARCEL
        print(f"\n== parcel fetch: {pin!r} ==")
        rec = adapter.get_by_parcel(pin)
        show(rec, args.verbose)

    print("\nDone.")


if __name__ == "__main__":
    sys.exit(main())
