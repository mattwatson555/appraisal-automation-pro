"""Live fetch test for Seminole County (scpafl.org, Playwright DOM-scrape).
Debug: %TEMP%\aap_seminole_debug.log   (each call launches headless Chromium; slow)

    python test_seminole_fetch.py                                  # default parcel
    python test_seminole_fetch.py --parcel 19-21-32-501-0000-2840
    python test_seminole_fetch.py --owner "SMITH DANIEL C"
    python test_seminole_fetch.py --addr "597 WHISPER OAKS CT"
"""
from __future__ import annotations
import argparse, sys, time
from duval_pao.counties import get_county_by_code
DEFAULT = "19-21-32-501-0000-2840"
def show(rec):
    v = rec.values
    print(f"  parcel : {rec.re_number}   AIN: {rec.tile_number}")
    print(f"  owner  : {rec.owner_name}")
    print(f"  site   : {rec.site_address} | {rec.site_city_state_zip}")
    print(f"  mail   : {rec.mailing_address} | {rec.mailing_city_state_zip}")
    print(f"  use    : {rec.property_use_code} {rec.property_use_desc}   sub: {rec.subdivision_name}   TD: {rec.tax_district}")
    print(f"  values : land {v.land_value_market_certified} | bldg {v.total_building_value_certified} | "
          f"feat {v.extra_feature_value_certified} | just {v.just_value_certified} | "
          f"assessed {v.assessed_value_certified} | taxable {v.taxable_value_certified}")
    for b in rec.buildings:
        print(f"  bldg {b.building_number}: {b.building_type} {b.year_built} {b.bedrooms}bd/{b.baths}ba "
              f"{b.heated_area} liv / {b.gross_area} gross | {b.exterior_wall} | {b.stories} fl")
    for l in rec.land_records:
        print(f"  land {l.line}: {l.use_description} {l.land_units} zoning {l.zoning} -> {l.land_value}")
    if rec.legal_description:
        print(f"  legal  : {rec.legal_description[0][:70]}")
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parcel"); ap.add_argument("--owner"); ap.add_argument("--addr")
    args = ap.parse_args()
    a = get_county_by_code("seminole").make_adapter(); did = False
    t = time.time()
    if args.owner:
        print(f"\n== owner: {args.owner!r} =="); rs = a.search_by_owner(args.owner); print(len(rs), "record(s)")
        for r in rs[:5]: show(r); print("  --")
        did = True
    if args.addr:
        import re
        parts = args.addr.split()
        num = parts[0] if parts and re.match(r"^\d", parts[0]) else ""
        street = " ".join(parts[1:]) if num else args.addr
        print(f"\n== address: {args.addr!r} =="); rs = a.search_by_address(street_number=num, street_name=street)
        print(len(rs), "record(s)")
        for r in rs[:5]: show(r); print("  --")
        did = True
    if args.parcel or not did:
        print(f"\n== parcel: {args.parcel or DEFAULT!r} =="); show(a.get_by_parcel(args.parcel or DEFAULT))
    print(f"\nDone in {round(time.time()-t)}s.")
if __name__ == "__main__": sys.exit(main())
