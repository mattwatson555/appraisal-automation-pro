"""
Live fetch test for Miami-Dade County (apps.miamidadepa.gov). Debug: %TEMP%\aap_miamidade_debug.log

    python test_miamidade_fetch.py                          # default folio
    python test_miamidade_fetch.py --parcel 03-5106-000-0080
    python test_miamidade_fetch.py --addr "4884 SW 88 ST"
"""
from __future__ import annotations
import argparse, sys
from duval_pao.counties import get_county_by_code

DEFAULT_FOLIO = "0351060000080"   # KOURAKOS, 4884 SW 88 ST (SFR 1997)


def show(rec, verbose=False):
    v = rec.values
    print(f"  folio  : {rec.re_number}")
    print(f"  owner  : {rec.owner_name}")
    print(f"  site   : {rec.site_address} | {rec.site_city_state_zip}")
    print(f"  mail   : {rec.mailing_address} | {rec.mailing_city_state_zip}")
    print(f"  use    : {rec.property_use_code} {rec.property_use_desc}   bldgs: {rec.num_buildings}")
    print(f"  values : land {v.land_value_market_certified} | impr {v.total_building_value_certified} | "
          f"XF {v.extra_feature_value_certified} | just {v.just_value_certified} | "
          f"assessed {v.assessed_value_certified} | taxable {v.taxable_value_certified}")
    if rec.sales_history:
        s = rec.sales_history[0]
        print(f"  sale   : {s.sale_date} {s.sale_price} {s.deed_type} OR {s.book_page} {s.qualified}{s.vacant_improved}")
    for b in rec.buildings:
        print(f"  bldg {b.building_number}: {b.building_type} {b.year_built} | living {b.heated_area} "
              f"gross {b.gross_area} beds {b.bedrooms} baths {b.baths} stories {b.stories}")
    for l in rec.land_records:
        print(f"  land {l.line}: {l.use_description} {l.land_type} units {l.land_units} -> {l.land_value}")
    if verbose:
        for ln in rec.legal_description:
            print(f"  legal : {ln[:80]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parcel"); ap.add_argument("--addr"); ap.add_argument("-v","--verbose",action="store_true")
    args = ap.parse_args()
    adapter = get_county_by_code("miamidade").make_adapter()
    did = False
    if args.addr:
        print(f"\n== address search: {args.addr!r} ==")
        recs = adapter.search_by_address(street_name=args.addr); print(f"{len(recs)} record(s)")
        for r in recs[:5]:
            show(r, args.verbose); print("  --")
        did = True
    if args.parcel or not did:
        p = args.parcel or DEFAULT_FOLIO
        print(f"\n== folio fetch: {p!r} ==")
        show(adapter.get_by_parcel(p), args.verbose)
    print("\nDone.")


if __name__ == "__main__":
    sys.exit(main())
