"""
Live fetch test for Volusia County (vcpa.vcgov.org) — plain HTTP.

    python test_volusia_fetch.py                        # default parcel
    python test_volusia_fetch.py --altkey 2431768
    python test_volusia_fetch.py --parcel 803409010110
    python test_volusia_fetch.py --owner "SMITH JOHN"
    python test_volusia_fetch.py --addr "MONROE"

Debug log: %TEMP%\\aap_volusia_debug.log
"""
from __future__ import annotations

import argparse
import sys

from duval_pao.counties import get_county_by_code

DEFAULT_ALTKEY = "2431768"   # SMITH JOHN GREGORY, 40 MONROE AVE DEBARY (SFR)


def show(rec, verbose=False):
    v = rec.values
    print(f"  parcel : {rec.re_number}   TwpRngSec: {rec.tile_number}   "
          f"Sub-Blk-Lot: {rec.subdivision_code}")
    print(f"  owner  : {rec.owner_name}")
    print(f"  site   : {rec.site_address} | {rec.site_city_state_zip}")
    print(f"  mail   : {rec.mailing_address} | {rec.mailing_city_state_zip}")
    print(f"  use    : {rec.property_use_code} {rec.property_use_desc}   "
          f"district: {rec.tax_district}   bldgs: {rec.num_buildings}")
    print(f"  values : land {v.land_value_market_certified} | impr "
          f"{v.total_building_value_certified} | just {v.just_value_certified} | "
          f"assessed {v.assessed_value_certified} | taxable {v.taxable_value_certified}")
    if rec.sales_history:
        s = rec.sales_history[0]
        print(f"  sale   : {s.sale_date} {s.sale_price} {s.deed_type} "
              f"OR {s.book_page} ({s.vacant_improved}) {s.qualified}")
    for b in rec.buildings:
        print(f"  bldg {b.building_number}: {b.building_type} {b.year_built} "
              f"SFLA {b.heated_area} stories {b.stories} beds {b.bedrooms} "
              f"baths {b.baths}")
        print(f"           ext {b.exterior_wall} | roof {b.roofing_cover} "
              f"/ {b.roof_structure} | {b.air_conditioning}")
    for l in rec.land_records:
        print(f"  land {l.line}: {l.use_description} {l.land_type} "
              f"units {l.land_units} -> {l.land_value}")
    if verbose:
        for ln in rec.legal_description:
            print(f"  legal  : {ln[:90]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--altkey")
    ap.add_argument("--parcel")
    ap.add_argument("--owner")
    ap.add_argument("--addr")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    adapter = get_county_by_code("volusia").make_adapter()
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
    if args.altkey or not did:
        ak = args.altkey or DEFAULT_ALTKEY
        print(f"\n== altkey fetch: {ak!r} ==")
        show(adapter.get_by_parcel(ak), args.verbose)

    print("\nDone.")


if __name__ == "__main__":
    sys.exit(main())
