#!/usr/bin/env python3
"""
test_baker_fetch.py — live verification for Baker County (v69+)
===============================================================
Run from a machine with normal internet access (NOT the dev sandbox):

    python test_baker_fetch.py                                  # default improved parcel
    python test_baker_fetch.py --parcel 013S20000000000015      # single family
    python test_baker_fetch.py --owner "GIVENS RANDY"
    python test_baker_fetch.py --addr "13950 TONY GIVENS RD"

NOTE: bakerpa.com is a small county server — keep searches narrow.
Debug log: %TEMP%\\aap_baker_debug.log
"""
from __future__ import annotations

import argparse
import sys

from duval_pao.counties import get_county_by_code

# Known-good parcels (verified live June 2026):
#   013S20003100010080  GIVENS RANDY J & JEANNETTE — mobile home (fixture parcel)
#   013S20000000000015  GIVENS RANDY JULIUS — single family, 9604 ARLIE GIVENS LN
#   013S20003100010075  SMITH JEROME KELVIN — vacant
DEFAULT_PARCEL = "013S20003100010080"


def show(rec):
    print(f"  PIN:        {rec.re_number}")
    print(f"  Owner:      {rec.owner_name}")
    print(f"  Mailing:    {rec.mailing_address} | {rec.mailing_city_state_zip}")
    print(f"  Site:       {rec.site_address} | {rec.site_city_state_zip}")
    print(f"  Use:        {rec.property_use_code} {rec.property_use_desc}")
    print(f"  Map/Tile:   {rec.tile_number}   District: {rec.tax_district}   Area: {rec.total_area}")
    v = rec.values
    print(f"  Values:     land={v.land_value_market_certified} bldg={v.total_building_value_certified} "
          f"xf={v.extra_feature_value_certified} just={v.just_value_certified} "
          f"assessed={v.assessed_value_certified} taxable={v.taxable_value_certified}")
    print(f"  Sales:      {len(rec.sales_history)}"
          + (f" (latest: {rec.sales_history[0].sale_date} {rec.sales_history[0].sale_price} "
             f"OR {rec.sales_history[0].book_page})" if rec.sales_history else ""))
    print(f"  Buildings:  {rec.num_buildings}", end="")
    if rec.buildings:
        b = rec.buildings[0]
        print(f"  [#1 {b.building_type} yr={b.year_built} heated={b.heated_area} eff={b.effective_area}]")
    else:
        print()
    print(f"  XF:         {len(rec.extra_features)}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--parcel", default=None)
    ap.add_argument("--owner", default=None)
    ap.add_argument("--addr", default=None)
    args = ap.parse_args()

    ad = get_county_by_code("baker").make_adapter()
    print(f"== Baker (Macclenny) — bakerpa.com ==")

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
            pin = args.parcel or DEFAULT_PARCEL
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
