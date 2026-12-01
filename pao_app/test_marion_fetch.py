"""Live fetch test for Marion County (pa.marion.fl.us). Debug: %TEMP%\aap_marion_debug.log

    python test_marion_fetch.py                          # default parcel
    python test_marion_fetch.py --parcel 8003-0338321
    python test_marion_fetch.py --owner "ROBINSON OSMANI"
    python test_marion_fetch.py --addr "329 MARION OAKS BLVD"
"""
from __future__ import annotations
import argparse, sys
from duval_pao.counties import get_county_by_code
DEFAULT = "8003-0338321"
def show(rec):
    v = rec.values
    print(f"  parcel : {rec.re_number}   key: {rec.tile_number}   PC: {rec.property_use_code} {rec.property_use_desc}")
    print(f"  owner  : {rec.owner_name}")
    print(f"  site   : {rec.site_address} | {rec.site_city_state_zip}")
    print(f"  mail   : {rec.mailing_address} | {rec.mailing_city_state_zip}")
    print(f"  values : land {v.land_value_market_certified} | bldg {v.total_building_value_certified} | "
          f"misc {v.extra_feature_value_certified} | just {v.just_value_certified} | "
          f"assessed {v.assessed_value_certified} | taxable {v.taxable_value_certified}")
    for b in rec.buildings:
        print(f"  bldg {b.building_number}: {b.building_type} {b.year_built} {b.bedrooms}bd/{b.baths}ba "
              f"{b.heated_area} SF | {b.exterior_wall} | {b.stories} stories")
    for s in rec.sales_history:
        print(f"  sale   : {s.sale_date} {s.sale_price} {s.deed_type} {s.book_page}")
    if rec.legal_description:
        print(f"  legal  : {rec.legal_description[0][:70]}")
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parcel"); ap.add_argument("--owner"); ap.add_argument("--addr")
    args = ap.parse_args()
    a = get_county_by_code("marion").make_adapter(); did = False
    if args.owner:
        print(f"\n== owner: {args.owner!r} =="); rs = a.search_by_owner(args.owner); print(len(rs), "record(s)")
        for r in rs[:5]: show(r); print("  --")
        did = True
    if args.addr:
        import re
        parts = args.addr.split(); num = parts[0] if parts and re.match(r"^\d", parts[0]) else ""
        street = " ".join(parts[1:]) if num else args.addr
        print(f"\n== address: {args.addr!r} =="); rs = a.search_by_address(street_number=num, street_name=street)
        print(len(rs), "record(s)")
        for r in rs[:5]: show(r); print("  --")
        did = True
    if args.parcel or not did:
        print(f"\n== parcel: {args.parcel or DEFAULT!r} =="); show(a.get_by_parcel(args.parcel or DEFAULT))
    print("\nDone.")
if __name__ == "__main__": sys.exit(main())
