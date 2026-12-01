"""
Live fetch test for Hillsborough County (gis.hcpafl.org) — plain-HTTP JSON API.

    python test_hillsborough_fetch.py                        # default folio
    python test_hillsborough_fetch.py --folio 0000190020
    python test_hillsborough_fetch.py --pin 172701001000000000122U
    python test_hillsborough_fetch.py --owner "SMITH"
    python test_hillsborough_fetch.py --addr "JONES RD"

Debug log: %TEMP%\\aap_hillsborough_debug.log
"""
from __future__ import annotations

import argparse
import sys

from duval_pao.counties import get_county_by_code

DEFAULT_FOLIO = "0000190020"   # SMITH TRUSTEE, 7006 JONES RD ODESSA (SFR 2004)


def show(rec, verbose=False):
    v = rec.values
    print(f"  parcel : {rec.re_number}   pin: {rec.tile_number}")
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
              f"OR {s.book_page} ({s.vacant_improved}) {s.qualified}")
    for b in rec.buildings:
        print(f"  bldg {b.building_number}: {b.building_type} {b.year_built} "
              f"val {b.building_value} | heated {b.heated_area} gross {b.gross_area} "
              f"beds {b.bedrooms} baths {b.baths} stories {b.stories}")
        print(f"           ext {b.exterior_wall} | roof {b.roofing_cover} "
              f"/ {b.roof_structure} | {b.air_conditioning}")
    for l in rec.land_records:
        print(f"  land {l.line}: {l.use_description} {l.land_type} units {l.land_units} -> {l.land_value}")
    if verbose:
        for x in rec.extra_features:
            print(f"  feat  : {x.feature_code} {x.description} -> {x.value}")
        for ln in rec.legal_description:
            print(f"  legal : {ln[:90]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--folio")
    ap.add_argument("--pin")
    ap.add_argument("--owner")
    ap.add_argument("--addr")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    adapter = get_county_by_code("hillsborough").make_adapter()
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
    if args.pin:
        print(f"\n== pin fetch: {args.pin!r} ==")
        show(adapter.get_by_parcel(args.pin), args.verbose)
        did = True
    if args.folio or not did:
        fol = args.folio or DEFAULT_FOLIO
        print(f"\n== folio fetch: {fol!r} ==")
        show(adapter.get_by_parcel(fol), args.verbose)

    print("\nDone.")


if __name__ == "__main__":
    sys.exit(main())
