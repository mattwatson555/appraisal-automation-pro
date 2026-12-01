"""
Live fetch test for Pinellas County (pcpao.gov) — plain HTTP.

    python test_pinellas_fetch.py                              # default strap
    python test_pinellas_fetch.py --strap 153016647570050080
    python test_pinellas_fetch.py --parcel 16-30-15-64757-005-0080
    python test_pinellas_fetch.py --owner "JOHNSON"
    python test_pinellas_fetch.py --addr "117TH LN"

Debug log: %TEMP%\\aap_pinellas_debug.log
"""
from __future__ import annotations

import argparse
import sys

from duval_pao.counties import get_county_by_code

DEFAULT_STRAP = "153016647570050080"   # ALLEN/JOHNSON, 10865 117TH LN SEMINOLE


def show(rec, verbose=False):
    v = rec.values
    print(f"  parcel : {rec.re_number}   strap: {rec.tile_number}")
    print(f"  owner  : {rec.owner_name}")
    print(f"  site   : {rec.site_address} | {rec.site_city_state_zip}")
    print(f"  mail   : {rec.mailing_address} | {rec.mailing_city_state_zip}")
    print(f"  use    : {rec.property_use_code} {rec.property_use_desc}   bldgs: {rec.num_buildings}")
    print(f"  values : land {v.land_value_market_certified} | just {v.just_value_certified} | "
          f"assessed {v.assessed_value_certified} | taxable {v.taxable_value_certified}")
    if rec.sales_history:
        s = rec.sales_history[0]
        print(f"  sale   : {s.sale_date} {s.sale_price} OR {s.book_page} ({s.vacant_improved}) {s.qualified}")
    for b in rec.buildings:
        print(f"  bldg {b.building_number}: {b.building_type} {b.year_built} | "
              f"living {b.heated_area} gross {b.gross_area} stories {b.stories} "
              f"(beds/baths not published)")
        print(f"           ext {b.exterior_wall} | roof {b.roofing_cover} / {b.roof_structure} | heat {b.heating_type}")
    for l in rec.land_records:
        print(f"  land {l.line}: {l.use_description} {l.category} units {l.land_units} -> {l.land_value}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--strap")
    ap.add_argument("--parcel")
    ap.add_argument("--owner")
    ap.add_argument("--addr")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    adapter = get_county_by_code("pinellas").make_adapter()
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
    if args.strap or not did:
        st = args.strap or DEFAULT_STRAP
        print(f"\n== strap fetch: {st!r} ==")
        show(adapter.get_by_parcel(st), args.verbose)

    print("\nDone.")


if __name__ == "__main__":
    sys.exit(main())
