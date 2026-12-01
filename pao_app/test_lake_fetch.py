"""
Live fetch test for Lake County (lakecopropappr.com) — plain HTTP.

    python test_lake_fetch.py                                # default altkey
    python test_lake_fetch.py --altkey 3903065
    python test_lake_fetch.py --parcel 08-22-26-0301-000-12700
    python test_lake_fetch.py --owner "SMITH"
    python test_lake_fetch.py --addr "LULA RD" --city MINNEOLA

Debug log: %TEMP%\\aap_lake_debug.log
"""
from __future__ import annotations

import argparse
import sys

from duval_pao.counties import get_county_by_code

DEFAULT_ALTKEY = "3903065"   # A SMITH FAMILY TRUST, 2109 LULA RD MINNEOLA (SFR)


def show(rec, verbose=False):
    v = rec.values
    print(f"  parcel : {rec.re_number}   altkey: {rec.tile_number}")
    print(f"  owner  : {rec.owner_name}")
    print(f"  site   : {rec.site_address} | {rec.site_city_state_zip}")
    print(f"  mail   : {rec.mailing_address} | {rec.mailing_city_state_zip}")
    print(f"  use    : {rec.property_use_code} {rec.property_use_desc}   bldgs: {rec.num_buildings}")
    print(f"  values : land {v.land_value_market_certified} | impr "
          f"{v.total_building_value_certified} | just {v.just_value_certified} | "
          f"assessed {v.assessed_value_certified} | taxable {v.taxable_value_certified}")
    if rec.sales_history:
        s = rec.sales_history[0]
        print(f"  sale   : {s.sale_date} {s.sale_price} {s.deed_type} "
              f"OR {s.book_page} ({s.vacant_improved}) {s.qualified}")
    for b in rec.buildings:
        print(f"  bldg {b.building_number}: {b.building_type} {b.year_built} "
              f"val {b.building_value} | living {b.heated_area} gross {b.gross_area} "
              f"beds {b.bedrooms} baths {b.baths} stories {b.stories}")
        print(f"           ext {b.exterior_wall} | A/C {b.air_conditioning}")
    for l in rec.land_records:
        print(f"  land {l.line}: {l.use_description} {l.land_type} units {l.land_units} -> {l.land_value}")
    if verbose:
        for x in rec.extra_features:
            print(f"  feat  : {x.feature_code} {x.description} -> {x.value}")
        for ln in rec.legal_description:
            print(f"  legal : {ln[:90]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--altkey")
    ap.add_argument("--parcel")
    ap.add_argument("--owner")
    ap.add_argument("--addr")
    ap.add_argument("--city", default="")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    adapter = get_county_by_code("lake").make_adapter()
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
        print(f"\n== address search: {args.addr!r} city={args.city!r} ==")
        recs = adapter.search_by_address(street_name=args.addr, city=args.city)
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
