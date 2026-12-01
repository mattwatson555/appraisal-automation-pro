"""Live fetch test for Martin County (pamartinfl.gov). Debug: %TEMP%\aap_martin_debug.log

    python test_martin_fetch.py                                  # default parcel
    python test_martin_fetch.py --parcel 01-38-40-011-000-00040-3
    python test_martin_fetch.py --owner "JONES"
    python test_martin_fetch.py --addr "OCEAN BLVD"
"""
from __future__ import annotations
import argparse, sys
from duval_pao.counties import get_county_by_code
DEFAULT = "01-38-40-011-000-00040-3"
def show(rec):
    v = rec.values
    print(f"  parcel : {rec.re_number}   AIN: {rec.tile_number}")
    print(f"  owner  : {rec.owner_name}")
    print(f"  site   : {rec.site_address} | {rec.site_city_state_zip}")
    print(f"  mail   : {rec.mailing_address} | {rec.mailing_city_state_zip}")
    print(f"  use    : {rec.property_use_code} {rec.property_use_desc}   sub: {rec.subdivision_name}   district: {rec.tax_district}")
    print(f"  values : land {v.land_value_market_certified} | impr {v.total_building_value_certified} | "
          f"just {v.just_value_certified} | assessed {v.assessed_value_certified} | taxable {v.taxable_value_certified}")
    for b in rec.buildings:
        print(f"  bldg {b.building_number}: {b.building_type} {b.year_built} {b.bedrooms}bd/{b.baths}ba {b.gross_area} SF | "
              f"{b.exterior_wall} / {b.roofing_cover} / {b.stories} story")
    for s in rec.sales_history:
        print(f"  sale   : {s.sale_date} {s.sale_price} {s.deed_type} {s.book_page}")
    if rec.legal_description:
        print(f"  legal  : {rec.legal_description[0][:70]}")
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parcel"); ap.add_argument("--owner"); ap.add_argument("--addr")
    args = ap.parse_args()
    a = get_county_by_code("martin").make_adapter(); did = False
    if args.owner:
        print(f"\n== owner: {args.owner!r} =="); rs = a.search_by_owner(args.owner); print(len(rs), "record(s)")
        for r in rs[:5]: show(r); print("  --")
        did = True
    if args.addr:
        print(f"\n== address: {args.addr!r} =="); rs = a.search_by_address(street_name=args.addr); print(len(rs), "record(s)")
        for r in rs[:5]: show(r); print("  --")
        did = True
    if args.parcel or not did:
        print(f"\n== parcel: {args.parcel or DEFAULT!r} =="); show(a.get_by_parcel(args.parcel or DEFAULT))
    print("\nDone.")
if __name__ == "__main__": sys.exit(main())
