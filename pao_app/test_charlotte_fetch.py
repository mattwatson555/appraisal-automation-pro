"""
Live fetch test for Charlotte County (ccappraiser.com) — plain HTTP.

Run from the pao_app folder:

    python test_charlotte_fetch.py                      # default parcel
    python test_charlotte_fetch.py --parcel 402101353020
    python test_charlotte_fetch.py --owner "SMITH JOHN"
    python test_charlotte_fetch.py --addr-num 17096 --addr-street "URSULA AVE"

Debug log: %TEMP%\\aap_charlotte_debug.log
"""
from __future__ import annotations

import argparse
import sys

from duval_pao.counties import get_county_by_code

DEFAULT_PARCEL = "402101353020"   # LINZEY/SMITH, 17096 URSULA AVE PORT CHARLOTTE


def show(rec, verbose=False):
    v = rec.values
    print(f"  acct   : {rec.re_number}   map: {rec.tile_number}")
    print(f"  owner  : {rec.owner_name}")
    print(f"  site   : {rec.site_address} | {rec.site_city_state_zip}")
    print(f"  mail   : {rec.mailing_address} | {rec.mailing_city_state_zip}")
    print(f"  use    : {rec.property_use_code} {rec.property_use_desc}"
          f"   bldgs: {rec.num_buildings}   acres: {rec.total_area}")
    print(f"  values : land {v.land_value_market_certified} | just "
          f"{v.just_value_certified} | assessed {v.assessed_value_certified} | "
          f"taxable {v.taxable_value_certified}")
    if rec.sales_history:
        s = rec.sales_history[0]
        print(f"  sale   : {s.sale_date} {s.sale_price} OR {s.book_page} "
              f"qual {s.qualified} ({s.vacant_improved})")
    for b in rec.buildings:
        print(f"  bldg {b.building_number}: {b.building_type} {b.year_built} "
              f"heated {b.heated_area} / gross {b.gross_area} beds {b.bedrooms} "
              f"| {b.exterior_wall} | {b.roofing_cover}")
    if rec.extra_features:
        print(f"  xfeats : {len(rec.extra_features)} "
              f"(first: {rec.extra_features[0].description[:40]})")
    if verbose:
        for ln in rec.legal_description:
            print(f"  legal  : {ln[:90]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parcel")
    ap.add_argument("--owner")
    ap.add_argument("--addr-num")
    ap.add_argument("--addr-street")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    adapter = get_county_by_code("charlotte").make_adapter()
    did = False

    if args.owner:
        print(f"\n== owner search: {args.owner!r} ==")
        recs = adapter.search_by_owner(args.owner)
        print(f"{len(recs)} record(s)")
        for r in recs[:5]:
            show(r, args.verbose)
            print("  --")
        did = True
    if args.addr_num or args.addr_street:
        print(f"\n== address search: {args.addr_num} {args.addr_street} ==")
        recs = adapter.search_by_address(street_number=args.addr_num or "",
                                         street_name=args.addr_street or "")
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
