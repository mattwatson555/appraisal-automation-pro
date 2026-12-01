"""Live fetch test for Lee County (leepa.org). Debug: %TEMP%\aap_lee_debug.log

    python test_lee_fetch.py                 # default folio
    python test_lee_fetch.py --parcel 10169794
    python test_lee_fetch.py --owner "HUNT"
    python test_lee_fetch.py --addr "16TH ST"
"""
from __future__ import annotations
import argparse, sys
from duval_pao.counties import get_county_by_code
DEFAULT = "10169794"
def show(rec):
    v = rec.values
    print(f"  parcel : {rec.re_number}   STR: {rec.tile_number}")
    print(f"  owner  : {rec.owner_name}")
    print(f"  site   : {rec.site_address} | {rec.site_city_state_zip}")
    print(f"  mail   : {rec.mailing_address} | {rec.mailing_city_state_zip}")
    print(f"  use    : {rec.property_use_code} {rec.property_use_desc}   sub: {rec.subdivision_name}")
    print(f"  values : land {v.land_value_market_certified} | impr {v.total_building_value_certified} | "
          f"just {v.just_value_certified} | assessed {v.assessed_value_certified} | taxable {v.taxable_value_certified}")
    for b in rec.buildings:
        print(f"  bldg {b.building_number}: {b.building_type} {b.year_built} area {b.gross_area} (beds/baths not published)")
    for l in rec.land_records:
        print(f"  land {l.line}: {l.use_description} {l.land_units} {l.land_type} -> {l.land_value}")
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parcel"); ap.add_argument("--owner"); ap.add_argument("--addr")
    args = ap.parse_args()
    a = get_county_by_code("lee").make_adapter(); did = False
    if args.owner:
        print(f"\n== owner: {args.owner!r} =="); recs = a.search_by_owner(args.owner); print(len(recs), "record(s)")
        for r in recs[:5]: show(r); print("  --")
        did = True
    if args.addr:
        print(f"\n== address: {args.addr!r} =="); recs = a.search_by_address(street_name=args.addr); print(len(recs), "record(s)")
        for r in recs[:5]: show(r); print("  --")
        did = True
    if args.parcel or not did:
        print(f"\n== folio: {args.parcel or DEFAULT!r} =="); show(a.get_by_parcel(args.parcel or DEFAULT))
    print("\nDone.")
if __name__ == "__main__": sys.exit(main())
