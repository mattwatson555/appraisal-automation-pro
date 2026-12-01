"""Live fetch test for Collier County (Naples) — Collier County public GIS.
Debug: %TEMP%\aap_collier_debug.log

THIN county: the appraiser site blocks automation, so this uses the county GIS,
which publishes only owner / site address / folio / acres. Values, building
characteristics and sales come from Zillow downstream.

    python test_collier_fetch.py                       # default folio
    python test_collier_fetch.py --parcel 78532904842
    python test_collier_fetch.py --owner "JACKSON, JOSHUA"
    python test_collier_fetch.py --addr "CORTONA WAY"
"""
from __future__ import annotations
import argparse, sys
from duval_pao.counties import get_county_by_code
DEFAULT = "78532904842"
def show(rec):
    print(f"  folio  : {rec.re_number}")
    print(f"  owner  : {rec.owner_name}")
    print(f"  site   : {rec.site_address} | {rec.site_city_state_zip}")
    print(f"  acres  : {rec.total_area}")
    print(f"  values : (county GIS does not publish — Zillow fills downstream)")
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parcel"); ap.add_argument("--owner"); ap.add_argument("--addr")
    args = ap.parse_args()
    a = get_county_by_code("collier").make_adapter(); did = False
    if args.owner:
        print(f"\n== owner: {args.owner!r} =="); rs = a.search_by_owner(args.owner); print(len(rs), "record(s)")
        for r in rs[:5]: show(r); print("  --")
        did = True
    if args.addr:
        print(f"\n== address: {args.addr!r} =="); rs = a.search_by_address(street_name=args.addr); print(len(rs), "record(s)")
        for r in rs[:5]: show(r); print("  --")
        did = True
    if args.parcel or not did:
        print(f"\n== folio: {args.parcel or DEFAULT!r} =="); show(a.get_by_parcel(args.parcel or DEFAULT))
    print("\nDone.")
if __name__ == "__main__": sys.exit(main())
