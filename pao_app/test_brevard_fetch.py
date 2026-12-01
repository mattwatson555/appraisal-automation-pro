#!/usr/bin/env python3
"""
test_brevard_fetch.py — live verification for Brevard County (v70+)
===================================================================
Run from a machine with normal internet access (NOT the dev sandbox):

    python test_brevard_fetch.py                                # default parcel
    python test_brevard_fetch.py --parcel 24-36-22-00-794.2
    python test_brevard_fetch.py --parcel 2417048               # account number
    python test_brevard_fetch.py --owner "SNYDER"
    python test_brevard_fetch.py --addr "600 LUCAS PL"

The search API is plain HTTP; the full detail fetch goes through Playwright
(real Chromium) because bcpao.us WAF-blocks non-browser TLS on the detail
route. If Playwright/Chromium is unavailable the adapter degrades to
search-summary records (owner/site/parcel/yearBuilt/latest sale/market value).
Debug log: %TEMP%\\aap_brevard_debug.log
"""
from __future__ import annotations

import argparse
import sys

from duval_pao.counties import get_county_by_code

DEFAULT_PARCEL = "24-36-22-00-794.2"  # SNYDER — 600 LUCAS PL MERRITT ISLAND (account 2417048)


def show(rec):
    print(f"  PIN:        {rec.re_number}")
    print(f"  Owner:      {rec.owner_name}")
    print(f"  Mailing:    {rec.mailing_address} | {rec.mailing_city_state_zip}")
    print(f"  Site:       {rec.site_address} | {rec.site_city_state_zip}")
    print(f"  Use:        {rec.property_use_code} {rec.property_use_desc}")
    print(f"  District:   {rec.tax_district}   Acreage: {rec.total_area}")
    v = rec.values
    print(f"  Values:     just={v.just_value_certified} assessed={v.assessed_value_certified} "
          f"taxable={v.taxable_value_certified}")
    print(f"  Sales:      {len(rec.sales_history)}"
          + (f" (latest: {rec.sales_history[0].sale_date} {rec.sales_history[0].sale_price} "
             f"OR {rec.sales_history[0].book_page})" if rec.sales_history else ""))
    print(f"  Buildings:  {rec.num_buildings}", end="")
    if rec.buildings:
        b = rec.buildings[0]
        print(f"  [#1 {b.building_type} yr={b.year_built} stories={b.stories} "
              f"base={b.heated_area} gross={b.gross_area} ext={b.exterior_wall} roof={b.roofing_cover}]")
    else:
        print()
    print(f"  XF/Land:    {len(rec.extra_features)} features, {len(rec.land_records)} land lines")
    if not rec.values.taxable_value_certified:
        print("  NOTE: summary-fallback record (detail fetch unavailable — check Playwright)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--parcel", default=None)
    ap.add_argument("--owner", default=None)
    ap.add_argument("--addr", default=None)
    args = ap.parse_args()

    ad = get_county_by_code("brevard").make_adapter()
    print("== Brevard (Melbourne/Titusville) — bcpao.us API ==")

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
