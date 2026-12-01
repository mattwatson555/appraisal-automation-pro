"""
Live fetch test for Sarasota County (ags3.scgov.net ArcGIS) — plain-HTTP JSON.

    python test_sarasota_fetch.py                          # default account
    python test_sarasota_fetch.py --parcel 0056130025
    python test_sarasota_fetch.py --owner "WALK"
    python test_sarasota_fetch.py --addr "WEBBER ST"

Debug log: %TEMP%\\aap_sarasota_debug.log
"""
from __future__ import annotations

import argparse
import sys

from duval_pao.counties import get_county_by_code

DEFAULT_ACCT = "0056130025"   # WALK TRUST, 2201 WEBBER ST SARASOTA (SFR 1953)


def show(rec, verbose=False):
    v = rec.values
    print(f"  parcel : {rec.re_number}   strap: {rec.tile_number}")
    print(f"  owner  : {rec.owner_name}")
    print(f"  site   : {rec.site_address} | {rec.site_city_state_zip}")
    print(f"  mail   : {rec.mailing_address} | {rec.mailing_city_state_zip}")
    print(f"  use    : {rec.property_use_code} {rec.property_use_desc}   "
          f"district: {rec.tax_district}   sub: {rec.subdivision_name}   bldgs: {rec.num_buildings}")
    print(f"  values : land {v.land_value_market_certified} | impr "
          f"{v.total_building_value_certified} | XF {v.extra_feature_value_certified} | "
          f"just {v.just_value_certified} | assessed {v.assessed_value_certified} | "
          f"taxable {v.taxable_value_certified}")
    for s in rec.sales_history:
        print(f"  sale   : {s.sale_date} {s.sale_price} [{s.qualified}]")
    for b in rec.buildings:
        print(f"  bldg {b.building_number}: {b.building_type} {b.year_built} "
              f"val {b.building_value} | living {b.heated_area} gross {b.gross_area} "
              f"beds {b.bedrooms} baths {b.baths} stories {b.stories}")
        print(f"           ext {b.exterior_wall} | roof {b.roofing_cover} / {b.roof_structure}")
    for l in rec.land_records:
        print(f"  land {l.line}: {l.use_description} zoning {l.zoning} {l.land_type} "
              f"units {l.land_units} -> {l.land_value}")
    if verbose:
        for ln in rec.legal_description:
            print(f"  legal : {ln[:90]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parcel")
    ap.add_argument("--owner")
    ap.add_argument("--addr")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    adapter = get_county_by_code("sarasota").make_adapter()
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
        p = args.parcel or DEFAULT_ACCT
        print(f"\n== parcel fetch: {p!r} ==")
        show(adapter.get_by_parcel(p), args.verbose)

    print("\nDone.")


if __name__ == "__main__":
    sys.exit(main())
