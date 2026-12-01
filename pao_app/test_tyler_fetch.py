"""
Live fetch test for Tyler iasWorld counties (Citrus first).

Run from the pao_app folder on a machine with normal internet access:

    python test_tyler_fetch.py                       # Citrus parcel default
    python test_tyler_fetch.py --parcel "17E19S15 2B000 0060"
    python test_tyler_fetch.py --parcel 1121493      # altkey works too
    python test_tyler_fetch.py --owner "SMITH JOHN"
    python test_tyler_fetch.py --addr-num 8325 --addr-street "W AMELIA CT"
    python test_tyler_fetch.py --county citrus

Debug log: %TEMP%\\aap_citrus_debug.log
"""
from __future__ import annotations

import argparse
import sys

from duval_pao.counties import get_county_by_code

DEFAULTS = {
    "citrus": {
        "parcel": "17E19S15 2B000 0060",   # SMITH, 8325 W AMELIA CT HOMOSASSA
        "owner": "SMITH JOHN",
        "addr_num": "8325",
        "addr_street": "W AMELIA CT",
    },
}


def show(rec, verbose=False):
    v = rec.values
    print(f"  parcel : {rec.re_number}   altkey: {rec.tile_number}")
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
              f"heated {b.heated_area} / gross {b.gross_area} "
              f"beds {b.bedrooms} baths {b.baths} | {b.exterior_wall}")
    if rec.extra_features:
        print(f"  xfeats : {len(rec.extra_features)} "
              f"(first: {rec.extra_features[0].description[:40]})")
    if verbose:
        for ln in rec.legal_description:
            print(f"  legal  : {ln[:90]}")
        for l in rec.land_records:
            print(f"  land   : {l.code} {l.use_description} {l.land_units} "
                  f"{l.land_type} front {l.front} depth {l.depth} zoning {l.zoning}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--county", default="citrus")
    ap.add_argument("--parcel")
    ap.add_argument("--owner")
    ap.add_argument("--addr-num")
    ap.add_argument("--addr-street")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    cfg = get_county_by_code(args.county)
    adapter = cfg.make_adapter()
    d = DEFAULTS.get(args.county, {})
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
        num = args.addr_num or d.get("addr_num", "")
        st = args.addr_street or d.get("addr_street", "")
        print(f"\n== address search: {num} {st} ==")
        recs = adapter.search_by_address(street_number=num, street_name=st)
        print(f"{len(recs)} record(s)")
        for r in recs[:5]:
            show(r, args.verbose)
            print("  --")
        did = True
    if args.parcel or not did:
        pin = args.parcel or d.get("parcel", "")
        print(f"\n== parcel fetch: {pin!r} ==")
        rec = adapter.get_by_parcel(pin)
        show(rec, args.verbose)

    print("\nDone.")


if __name__ == "__main__":
    sys.exit(main())
