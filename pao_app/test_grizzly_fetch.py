"""
Standalone live-fetch test for the GrizzlyLogic counties
(Bradford, Union, Columbia, Suwannee, DeSoto, Okeechobee).

Bypasses the GUI and exercises the real fetch path — pure HTTP, no browser:
    GET quickSearch (only when resolving a PIN) -> POST showDetails -> parse.

Run from a console so you can see output:

    python test_grizzly_fetch.py                       # Bradford, known parcel
    python test_grizzly_fetch.py union                 # Union, known parcel
    python test_grizzly_fetch.py columbia 365S1500486013
    python test_grizzly_fetch.py bradford --owner SMITH    # owner search
    python test_grizzly_fetch.py union --addr "SW 5TH ST"  # address search

Debug log: %TEMP%\\aap_<county>_debug.log
"""
import sys
import tempfile

# Known-good sample parcels (harvested + verified live, June 2026).
DEFAULTS = {
    "bradford": "04391-0-00200",            # SMITH AMANDA E, 1008 COLLEY RD, STARKE
    "union": "3105201600001700",
    "columbia": "365S1500486013",
    "suwannee": "3302S11E11157002001",
    "desoto": "183725024400000080",
    "okeechobee": "115373500700000D0200",
}


def show(rec):
    print(f"  PIN:        {rec.re_number}")
    print(f"  Owner:      {rec.owner_name}")
    print(f"  Mailing:    {rec.mailing_address} | {rec.mailing_city_state_zip}")
    print(f"  Site:       {rec.site_address} | {rec.site_city_state_zip}")
    print(f"  Use:        {rec.property_use_desc} ({rec.property_use_code})  area={rec.total_area}")
    v = rec.values
    print(f"  Values:     land={v.land_value_market_certified} bldg={v.total_building_value_certified} "
          f"xfob={v.extra_feature_value_certified} just={v.just_value_certified} "
          f"assessed={v.assessed_value_certified} taxable={v.taxable_value_certified}")
    print(f"  Buildings:  {rec.num_buildings}", end="")
    if rec.buildings:
        b = rec.buildings[0]
        print(f"  [{b.building_type} yr={b.year_built} heated={b.heated_area} "
              f"actual={b.gross_area} val={b.building_value}]", end="")
    print()
    print(f"  Sales:      {len(rec.sales_history)}", end="")
    if rec.sales_history:
        s = rec.sales_history[0]
        print(f"  [latest {s.sale_date} {s.sale_price} {s.deed_type} "
              f"{s.vacant_improved}/{s.qualified} OR {s.book_page}]", end="")
    print()
    print(f"  XF / Land:  {len(rec.extra_features)} extra features, "
          f"{len(rec.land_records)} land lines")
    if rec.legal_description:
        print(f"  Legal:      {rec.legal_description[0][:75]}...")


def main():
    args = list(sys.argv[1:])
    county = args[0].lower() if args and not args[0].startswith("-") else "bradford"

    owner = addr = None
    if "--owner" in args:
        owner = args[args.index("--owner") + 1]
    if "--addr" in args:
        addr = args[args.index("--addr") + 1]

    pos = [a for a in args[1:] if not a.startswith("-")]
    pos = [a for a in pos if a not in (owner, addr)]
    parcel = pos[0] if pos else DEFAULTS.get(county, "")

    from duval_pao.counties import get_county_by_code
    cfg = get_county_by_code(county)
    adapter = cfg.make_adapter()
    print(f"=== {cfg.display_name}  ({adapter.base_url}) ===")
    print(f"Debug log: {tempfile.gettempdir()}\\aap_{county}_debug.log\n")

    if owner:
        print(f"Owner search: {owner!r}")
        recs = adapter.search_by_owner(owner)
        print(f"-> {len(recs)} result(s)\n")
        for i, r in enumerate(recs[:5], 1):
            print(f"[{i}]")
            show(r)
            print()
    elif addr:
        parts = addr.split()
        num = parts[0] if parts and parts[0][:1].isdigit() else ""
        name = " ".join(parts[1:]) if num else addr
        print(f"Address search: num={num!r} name={name!r}")
        recs = adapter.search_by_address(street_number=num, street_name=name)
        print(f"-> {len(recs)} result(s)\n")
        for i, r in enumerate(recs[:5], 1):
            print(f"[{i}]")
            show(r)
            print()
    else:
        if not parcel:
            print(f"No default parcel for {county!r}; pass one explicitly.")
            sys.exit(1)
        print(f"Parcel fetch: {parcel!r}")
        rec = adapter.get_by_parcel(parcel)
        show(rec)

    print("\nDone.")


if __name__ == "__main__":
    main()
