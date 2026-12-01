"""
Standalone live-fetch test for the qPublic counties (Clay, Levy).

This bypasses the GUI entirely and exercises the real fetch path:
    launch Chromium -> open qPublic -> accept the disclaimer -> load the
    datasheet -> parse it. It prints the parsed result and tells you where the
    debug log is.

Run it from a console so you can see output:

    python test_qpublic_fetch.py            # tests Clay with a known parcel
    python test_qpublic_fetch.py levy       # tests Levy with a known parcel
    python test_qpublic_fetch.py clay 062352-0000   # custom county + parcel
    python test_qpublic_fetch.py --headed   # show the browser window (helpful!)

Tip: add --headed to WATCH the browser drive the site. If the disclaimer
button isn't being clicked, you'll see exactly where it gets stuck.
"""
import os
import sys
import tempfile
import time

# Known-good sample parcels (the ones we verified parsing against).
DEFAULTS = {
    "clay": "38-06-26-017620-000-00",
    "levy": "0040200000",
    "stjohns": "0716210720",
    "alachua": "15484-000-000",
    "flagler": "07-11-31-7023-00500-0140",
    # Harvested live 2026-06 (real parcels confirmed rendering):
    "bay": "20197-000-000",
    "calhoun": "18-1S-08-0000-0009-0100",
    "dixie": "04-10-10-0423-00U2-0070",
    "franklin": "04-07S-01W-0000-0020-0010",
    "gadsden": "3-16-2N-5W-1190-00002-0010",
    "gilchrist": "09-10-15-0000-0021-0000",
    "glades": "S31-42-30-102-0059-0120",
    "gulf": "01795-000R",
    "hamilton": "2078-000",
    "hardee": "05-33-25-0115-0000H-0041",
    "hendry": "2 29 43 18 090 0000-031.0",
    "holmes": "0432.00-000-000-002.200",
    "indianriver": "32392900014000000012.0",
    "jackson": "33-5N-10-0436-00F0-0060",
    "jefferson": "15-1S-3E-0000-0156-0000",
    "lafayette": "11-05-11-0000-0000-00602",
    "liberty": "030-1N-7W-01195-002",
    "madison": "00-00-00-4702-000-000",
    "monroe": "00067310-000000",
    "okaloosa": "00-2S-22-0057-0000-0260",
    "sumter": "D10B080",
    "taylor": "09595-450",
    "wakulla": "07-6S-01W-028-04769-000",
    "walton": "23-3S-19-25040-006-00D0",
    "washington": "00000000-01-0125-0019",
}


def main():
    args = [a for a in sys.argv[1:]]
    headed = "--headed" in args
    args = [a for a in args if a != "--headed"]

    county = (args[0].lower() if len(args) >= 1 else "clay")
    parcel = (args[1] if len(args) >= 2 else DEFAULTS.get(county, ""))

    if not parcel:
        print(f"No default parcel for '{county}'. Pass one: "
              f"python test_qpublic_fetch.py {county} <PARCEL_ID>")
        return 2

    from duval_pao import get_adapter, get_county_by_code
    try:
        cfg = get_county_by_code(county)
    except KeyError:
        print(f"Unknown county code '{county}'. Known: clay, levy")
        return 2

    # headless=False shows the browser; great for diagnosing the disclaimer step.
    adapter = get_adapter(county, headless=not headed)

    log_path = os.path.join(tempfile.gettempdir(), f"aap_{county}_debug.log")
    # Start the log fresh for a clean read.
    try:
        open(log_path, "w").close()
    except Exception:
        pass

    print(f"County     : {cfg.display_name}")
    print(f"Parcel     : {parcel}")
    print(f"Datasheet  : {adapter._datasheet_url(parcel)}")
    print(f"Browser    : {'VISIBLE (headed)' if headed else 'headless'}")
    print(f"Debug log  : {log_path}")
    print("-" * 60)
    print("Fetching… (first run may take longer while Chromium starts)")

    t0 = time.time()
    try:
        rec = adapter.get_by_parcel(parcel)
    except Exception as e:
        import traceback
        print("\n✗ FETCH FAILED:")
        traceback.print_exc()
        print(f"\nRead the debug log for details: {log_path}")
        return 1

    dt = time.time() - t0
    print(f"\n✓ Fetched and parsed in {dt:.1f}s\n")
    print(f"  Parcel ID  : {rec.re_number}")
    print(f"  Owner      : {rec.owner_name}")
    print(f"  Site addr  : {rec.site_address}  |  {rec.site_city_state_zip}")
    print(f"  Mailing    : {rec.mailing_address}  |  {rec.mailing_city_state_zip}")
    print(f"  Use code   : {rec.property_use_code}  {rec.property_use_desc}")
    print(f"  Just value : {rec.values.just_value_certified}")
    print(f"  Buildings  : {len(rec.buildings)}")
    if rec.buildings:
        b = rec.buildings[0]
        print(f"     bld#1   : yr={b.year_built} heated={b.heated_area} "
              f"beds={b.bedrooms or '-'} baths={b.baths or '-'}")
    print(f"  Land lines : {len(rec.land_records)}")
    print(f"  Features   : {len(rec.extra_features)}")
    print(f"  Sales      : {len(rec.sales_history)}")

    # Sanity flag: if the core identity fields are empty, the fetch probably
    # hit the disclaimer/search page instead of the datasheet.
    if not (rec.re_number or rec.owner_name):
        print("\n⚠  Parsed record is empty — the page that loaded was probably")
        print("   NOT the datasheet (likely stuck on the disclaimer or a search")
        print("   page). Re-run with --headed to watch, and check the debug log.")
        return 1

    print("\nLooks good. If these values match the county website, the live "
          "fetch path works.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
