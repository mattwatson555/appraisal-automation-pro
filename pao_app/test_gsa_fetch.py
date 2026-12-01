#!/usr/bin/env python3
"""
test_gsa_fetch.py — live verification for GSA Corp platform counties (v68+)
===========================================================================
Run from a machine with normal internet access (NOT the dev sandbox):

    python test_gsa_fetch.py                          # Nassau, default parcel
    python test_gsa_fetch.py --county nassau --parcel 13-1N-23-0000-0004-0000
    python test_gsa_fetch.py --county nassau --owner "CRANE TRAVIS"
    python test_gsa_fetch.py --county nassau --addr "14877 HOWARD RD"

Debug log: %TEMP%\\aap_<county>_debug.log
"""
from __future__ import annotations

import argparse
import sys

from duval_pao.counties import get_county_by_code, GSA_COUNTIES

DEFAULTS = {
    # county_code: known-good parcel (display PIN — unified search resolves it)
    "nassau": "13-1N-23-0000-0004-0000",  # CRANE TRAVIS & AMELIA, 14877 HOWARD RD BRYCEVILLE
}


def show(rec, verbose: bool = True):
    print(f"  PIN:        {rec.re_number}")
    print(f"  Owner:      {rec.owner_name}")
    print(f"  Mailing:    {rec.mailing_address} | {rec.mailing_city_state_zip}")
    print(f"  Site:       {rec.site_address}")
    print(f"  Use:        {rec.property_use_code} {rec.property_use_desc}")
    v = rec.values
    print(f"  Values:     land={v.land_value_market_certified} bldg={v.total_building_value_certified} "
          f"just={v.just_value_certified} assessed={v.assessed_value_certified} taxable={v.taxable_value_certified}")
    print(f"  Sales:      {len(rec.sales_history)} (latest: "
          f"{rec.sales_history[0].sale_date if rec.sales_history else '-'} "
          f"{rec.sales_history[0].sale_price if rec.sales_history else ''})")
    print(f"  Buildings:  {rec.num_buildings}", end="")
    if rec.buildings:
        b = rec.buildings[0]
        print(f"  [#1 {b.building_type} yr={b.year_built} heated={b.heated_area} "
              f"beds={b.bedrooms} baths={b.baths} stories={b.stories}]")
    else:
        print()
    print(f"  XF/Land:    {len(rec.extra_features)} extra features, {len(rec.land_records)} land lines")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--county", default="nassau", choices=[c.code for c in GSA_COUNTIES])
    ap.add_argument("--parcel", default=None)
    ap.add_argument("--owner", default=None)
    ap.add_argument("--addr", default=None)
    args = ap.parse_args()

    cfg = get_county_by_code(args.county)
    ad = cfg.make_adapter()
    print(f"== {cfg.display_name} ({ad.base_url}) ==")

    try:
        if args.owner:
            print(f"-- owner search: {args.owner!r}")
            recs = ad.search_by_owner(args.owner)
            print(f"   {len(recs)} record(s)")
            for r in recs[:3]:
                show(r)
                print()
        elif args.addr:
            parts = args.addr.split(None, 1)
            num = parts[0] if parts and parts[0][0].isdigit() else ""
            name = parts[1] if num and len(parts) > 1 else args.addr
            print(f"-- address search: {args.addr!r}")
            recs = ad.search_by_address(street_number=num, street_name=name)
            print(f"   {len(recs)} record(s)")
            for r in recs[:3]:
                show(r)
                print()
        else:
            pin = args.parcel or DEFAULTS[args.county]
            print(f"-- parcel fetch: {pin}")
            rec = ad.get_by_parcel(pin)
            show(rec)
            ok = bool(rec.re_number and rec.owner_name)
            print("\nRESULT:", "PASS" if ok else "FAIL (empty pin/owner)")
            return 0 if ok else 1
    except Exception as e:
        print(f"ERROR: {type(e).__name__}: {e}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
