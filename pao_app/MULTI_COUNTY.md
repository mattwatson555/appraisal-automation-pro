## Multi-county architecture

AAP is now county-agnostic. The pipeline is:

```
County adapter  ->  PropertyRecord (normalized)  ->  Zillow merge  ->  FEMA flood  ->  .rpti / MISMO
   (per county)        (shared schema)               (shared)          (shared)         (shared)
```

Only the **adapter** is county-specific. Everything downstream — Zillow,
FEMA, the .rpti/MISMO export, and the GUI — works off the normalized
`PropertyRecord` and never needs to change when you add a county.

### Key files

| File | Role |
|------|------|
| `duval_pao/adapters/base.py` | `BasePAOAdapter` — interface every county implements |
| `duval_pao/adapters/duval.py` | Duval (Jacksonville) — custom in-house adapter |
| `duval_pao/adapters/qpublic.py` | **Generic qPublic host** — one adapter for all Schneider/qPublic counties |
| `duval_pao/adapters/qpublic_parser.py` | Shared parser for any qPublic datasheet |
| `duval_pao/adapters/parser.py` | Duval's HTML → `PropertyRecord` parser |
| `duval_pao/adapters/_template.py` | Skeleton for a *custom*-platform county |
| `duval_pao/counties.py` | **The registry** — one `CountyConfig` per county |
| `duval_pao/models/property.py` | The normalized `PropertyRecord` schema (shared) |

The GUI dropdown, search routing, and the State/County fields in the `.rpti`
all read from the registry, so a county is fully live once it's registered.

### Adding a custom-platform county (in-house sites)

For counties **not** on qPublic (in-house sites like Duval), you write an adapter:

1. **Copy the template:** `adapters/_template.py` → `adapters/<county>.py`, rename the class.
2. **Set the endpoints:** `BASE_URL`, `DETAIL_URL`, `SEARCH_URL` for that county's PAO site.
3. **Write `_parse_detail`:** open a known parcel's detail page, inspect the HTML, and map its
   fields into `PropertyRecord`. Use `adapters/parser.py` as the reference. Partial coverage is
   fine to start — Zillow/FEMA fill the gaps.
4. **(Optional) Implement search:** `search_by_address` / `search_by_owner`. ASP.NET postback
   sites need Playwright (copy Duval's approach); simpler sites may take a query-string GET.
5. **Register it** in `CUSTOM_COUNTIES` in `counties.py` — import the class, add one entry:

   ```python
   CountyConfig(
       code="<code>",
       display_name="<County> (<Seat>)",
       adapter_cls=<County>PAOAdapter,
       state="FL",
       county_name="<County>",
   ),
   ```

   Set `enabled=False` while it's still in progress to keep it out of the dropdown.

(If the county runs on qPublic, skip all of this — see the one-line method below.)

6. **Test:**

   ```
   python -c "from duval_pao import get_adapter; print(get_adapter('clay').get_by_parcel('KNOWN_PARCEL').owner_name)"
   ```

### Status

| County | Platform | Parser | Fetch | Notes |
|--------|----------|--------|-------|-------|
| Duval  | in-house (coj.net) | `parser.py` | HTTP (parcel) + Playwright (search) | original |
| Clay   | qPublic (generic host) | `qpublic_parser.py` | Playwright (disclaimer-gated) | govt-bldg sample verified |
| Levy   | qPublic (generic host) | `qpublic_parser.py` | Playwright (disclaimer-gated) | residential sample verified |
| St. Johns | qPublic (generic host) | `qpublic_parser.py` | Playwright | residential sample verified |
| Alachua | qPublic (generic host) | `qpublic_parser.py` | Playwright | federal-property sample verified |
| Flagler | qPublic (generic host) | `qpublic_parser.py` | Playwright | residential sample verified (record-card layout) |
| *any qPublic county* | qPublic (generic host) | `qpublic_parser.py` | Playwright | add via one `qpublic_county(...)` line |

The shared qPublic parser is **alias-driven**: it tolerates the different module
titles and field labels qPublic counties use (e.g. "Parcel Summary" vs "Summary",
"Buildings" vs "Building Information", "Year Built" vs "Actual Year Built", "Just
Market Value" vs "Just (Market) Value"). New qPublic counties usually need no
parser changes — if one uses a label not yet aliased, add it to the relevant
`_kv_get(...)` / `_money_first_col(...)` alias list.

### Completing the rest of Florida (batch workflow)

`harvest_counties.py` automates collecting what's needed for the 61 remaining
counties. Run it **on a machine with internet** (from the pao_app folder):

```
python harvest_counties.py            # all remaining counties (~few minutes)
python harvest_counties.py --headed   # watch the browser work
python harvest_counties.py --only citrus,nassau   # retry specific counties
```

It visits each county's qPublic app by name, accepts the disclaimer, pulls one
sample datasheet, and writes `qpublic_harvest.zip` containing the HTML samples
plus a `manifest.json` of AppID/LayerID/PageID per county. Counties not on
qPublic (custom in-house sites) are flagged `not_qpublic` — those each need a
custom adapter like Duval's. Re-running resumes; it only retries failures.

Send the zip back and the counties get verified + registered in one batch.

### Adding a qPublic county (one line)

~30+ Florida counties run on qPublic and share one generic host adapter
(`qpublic.py`) plus one shared parser (`qpublic_parser.py`). You don't write any
code — you add a single line to `QPUBLIC_COUNTIES` in `counties.py`:

```python
qpublic_county(
    code="stjohns",
    display_name="St. Johns (St. Augustine)",
    app_id="...",            # from the datasheet URL
    layer_id="...",          # from the datasheet URL
    datasheet_page_id="...", # the PageID where PageTypeID=4
    county_name="St. Johns",
),
```

To get the three IDs, open any property's datasheet on that county's qPublic
site and read them off the URL:

```
Application.aspx?AppID=830&LayerID=15008&PageTypeID=4&PageID=6756&KeyValue=...
                        ^app_id     ^layer_id                  ^datasheet_page_id
```

That's the whole job — the generic host handles fetching, the disclaimer splash,
and parsing.

> ⚠️ qPublic verification caveat: the Clay sample used to build the parser is a
> *county government building* (multi-building, no bedrooms). Before relying on
> any qPublic county for real residential 1004s, spot-check one normal house —
> the residential fields (beds/baths, single building, design style) should be
> confirmed once.


If a county only supports parcel lookup (no address/owner search), just don't override those
methods — `BasePAOAdapter` reports them as unsupported via `supports_address_search` /
`supports_owner_search`, and the GUI surfaces a clean "not implemented yet" message instead of
an error.

### Note on PAO site platforms

Florida's 67 counties run on a handful of platforms (in-house like Duval, plus Grizzly/GSA,
Thomson Reuters/Aumentum, qPublic/Schneider, Tyler). Counties on the *same* platform can often
share most parser logic — once you've written one qPublic parser, the next qPublic county is
mostly endpoint changes. Grouping counties by platform is the fastest path to statewide coverage.

## v66 — Full qPublic coverage (2026-06-09)
All 30 qPublic/Schneider Florida counties are now registered (verified live via
browser session against real datasheets; roster cross-checked against the qPublic
portal's own county directory and Beacon). New in v66 (25): Bay, Calhoun, Dixie,
Franklin, Gadsden, Gilchrist, Glades, Gulf, Hamilton, Hardee, Hendry, Holmes,
Indian River, Jackson, Jefferson, Lafayette, Liberty, Madison, Monroe, Okaloosa,
Sumter, Taylor, Wakulla, Walton, Washington.

Layer traps fixed during harvest (TPP/personal-property layers masquerading as
defaults): Indian River -> 27655, Okaloosa -> 15999, Sumter -> 36374.

Parser upgrades: "Mailing Address"/"Owners" owner-module aliases; Taylor-style
lstOwners owner format; Site Location/Site Address/Location Addr address rows;
Sumter City+Zip row assembly; Property Usage / Tax Area / Millage Group /
Brief Description aliases; Base (Heated/Cooled) Area, Roofing, HVAC building
aliases; Bathrooms+Half Bathrooms combining (exact-match half lookup); widened
multi-building split trigger (Building # / Card).

Remaining 36 counties are confirmed custom platforms (Baker, Bradford, Brevard,
Broward, Charlotte, Citrus, Collier, Columbia, DeSoto, Escambia, Hernando,
Highlands, Hillsborough, Lake, Lee, Leon, Manatee, Marion, Martin, Miami-Dade,
Nassau, Okeechobee, Orange, Osceola, Palm Beach, Pasco, Pinellas, Polk, Putnam,
St. Lucie, Santa Rosa, Sarasota, Seminole, Suwannee, Union, Volusia) — each needs
a Duval-style custom adapter.

## v67 — GrizzlyLogic cluster: 6 counties, one shared HTTP adapter (37 total)

New platform adapter: `adapters/grizzly.py` + `adapters/grizzly_parser.py` for
counties on the GrizzlyLogic /gis/ platform (self-hosted or *.floridapa.com).
Pure HTTP — no Playwright, no disclaimer gate:

    SEARCH  GET  {base}/gis/gisSideMenu_2_Search/quickSearch/?search=<q>&searchBy=NAME|STREET|PIN|ALL
    RECORD  POST {base}/gis/gisSideMenu_3_Details/showDetails/   (body: tempPIN=<pin>)

Counties added (registry: GRIZZLY_COUNTIES, one `grizzly_county(...)` line each):

| county     | base_url                            | sample parcel            |
|------------|-------------------------------------|--------------------------|
| bradford   | https://www.bradfordappraiser.com   | 04391-0-00200            |
| union      | https://union.floridapa.com         | 3105201600001700         |
| columbia   | https://columbia.floridapa.com      | 365S1500486013           |
| suwannee   | https://www.suwanneepa.com          | 3302S11E11157002001      |
| desoto     | https://www.desotopa.com            | 183725024400000080       |
| okeechobee | https://www.okeechobeepa.com        | 115373500700000D0200     |

Parser keys on the platform's stable element ids (gisDetails_OwnerContent,
gisDetails_ValuesContent x2, gisDetails_SalesContent, gisBuilding_Characteristics,
gisExtra_Features, gisLand_Breakdown). Maps to PropertyRecord: PIN/owner/mailing,
site + city, use code/desc, acreage, legal, Working Values (land/bldg/XFOB/just/
assessed/county-taxable), full sales history (date/price/OR book-page/deed/V-I/Q-U),
buildings (type/year/heated SF/actual SF/value), extra features (dims split to
L x W), land lines (units + AC/LT type). Beds/baths are NOT in the GIS panel
(PRC link is a PDF) — Zillow remains the beds/baths source, same as thin qPublic
counties. official_record_book_page = most recent sale's book/page.

Adapter behaviors: PIN normalization (strip punctuation), unknown-PIN fallback
(resolve via searchBy=PIN then re-fetch), search results capped at 12 and
hydrated to full records (one POST each — these are small county servers).
Live-debug script: `python test_grizzly_fetch.py [county] [parcel]`, also
`--owner SMITH` / `--addr "1008 COLLEY RD"`. Log: %TEMP%\aap_<county>_debug.log

Validation: 31-field assertion suite vs a byte-perfect Bradford fixture captured
live; mocked-HTTP adapter tests (normalization, fallback, caps, query shapes);
vacant/none-message/header-variant edge tests; qPublic 5-sample regression PASS;
GUI smoke 37-entry dropdown PASS. Search + record endpoints verified live on
Bradford, Union, Columbia (full record), Suwannee, DeSoto, Okeechobee (search).

---

## v68 — GSA Corp platform + Nassau (38 counties)

**New platform: GSA, Government Software Assurance Corp** (`gsacorp.io`) — pattern
`{county}-search.gsacorp.io`, usually county-branded (Nassau = `search.ncpafl.com`).
Pure HTTP GET, no session, no disclaimer. **Richest platform yet: PAO-sourced
bedrooms, bathrooms, stories, roof, AC, heating** (no Zillow dependence for these).

### Protocol
- **Unified search:** `GET {base}/search/u?search_str=<PIN | name | address>`
  - exactly one match → server returns the **parcel page directly**
  - multiple → results with hrefs `/parcel/{packed key}` (packed keys contain
    spaces — URL-quote the path; display PINs 404 on `/parcel/` but resolve via search)
- **Record:** `GET {base}/parcel/{packed key}`

### Record page (heading-anchored semantic HTML)
`h1 Parcel <display PIN>` · `h2 Owners` (div.ownership: names then `<p>`mailing) ·
`h2 Parcel Summary` (th/td: Situs, Use Code "5000: IMPROVED AG", Tax District,
Acreage, S/T/R, Subdivision, Exemptions — **no situs city anywhere**) ·
`h2 Short Legal` · `h2 Values` (transposed; year columns, **latest = last col**;
labels carry `(+)/(=)/(-)` prefixes + footnote stars — both stripped) ·
`h2 Document/Transfer/Sales History` (7 cells: deed+book/page, ISO date, Q/U, V/I,
$, grantor, grantee) · `h2 Buildings` (per-building h3 "Building # 1, …, TYPE";
mini table Heated/Year/Value; h4 Structural Elements — **BDR/BTH/STR values live
in the Code column**; h4 Sub Areas — gross/adjusted summed into
gross_area/effective_area) · `h2 Extra Features` · `h2 Land Lines`
(land_type from Rate/Unit suffix, e.g. "$13,000.00/AC" → AC).

Parser heading matches are **exactly anchored** (`^Buildings$` etc.) so missing
sections on vacant parcels degrade cleanly to empty lists / `num_buildings="0"`.

### Files
- `duval_pao/adapters/gsa.py` — `GSAAdapter(base_url=…)`, MAX_SEARCH_RESULTS=12,
  search hydrates full records, `/print` links excluded
- `duval_pao/adapters/gsa_parser.py` — `parse_gsa_record(html)`
- `counties.py` — `gsa_county()` factory + `GSA_COUNTIES`;
  merge order CUSTOM + GRIZZLY + GSA + QPUBLIC
- `test_gsa_fetch.py` — live verification (`--parcel/--owner/--addr`)

### Counties on this platform
| County | base_url | test parcel |
|---|---|---|
| Nassau (Fernandina Beach) | https://search.ncpafl.com | 13-1N-23-0000-0004-0000 (CRANE TRAVIS & AMELIA, 14877 HOWARD RD BRYCEVILLE) |

Other FL `*-search.gsacorp.io` instances found (suwannee, madison, franklin) are
already covered by Grizzly/qPublic adapters. Candidate subdomains for remaining
counties (baker-, citrus-, hernando-, putnam-search) still to be probed.

### Validation (sandbox)
41/41 fixture assertions (byte-perfect 9,979-char real-HTML fixture,
`/home/claude/gsa/nassau_record.html`); 6/6 mocked-HTTP adapter tests incl.
vacant + multi-owner edges; qPublic 5-sample + Grizzly fixture regressions PASS;
GUI xvfb smoke (38-county dropdown) PASS. Live fetch from Matt's machine pending
(`python test_gsa_fetch.py`).

---

## v69 — Baker County custom adapter (39 counties)

**Baker (Macclenny)** — `bakerpa.com`, an older GrizzlyLogic-style site with its
own markup. Pure HTTP, no session/disclaimer. Origin can be flaky (Cloudflare
521s when its backend is down) — keep searches narrow.

### Protocol
- **Record:** `GET /propertydetails.php?parcel={PIN}` (PIN normalized to alnum)
- **Search:** `POST /searchresults.php` — form fields
  `parcel, name, site_add, prop_use, sec, twp` → results table with
  `propertydetails.php?parcel=…` links (server caps at 100; adapter caps at 12
  and hydrates full records)

### Record markup
Label/value rows: `div.row.mailingadd` → `span.subhead` / `span.subhead_val`
label + `div.mailwrapper` value. Owner names in `span.namespan` (multi-owner =
`<br>`-separated). Mailing = street span + `div.citystz`. **The site emits the
malformed entity `&nbsp` (no semicolon)** — `_clean()` strips both forms, and
the site-address street/city split keys off those separators *before* cleaning
("13950 TONY GIVENS RD&nbspSANDERSON,&nbspFL"). Parcel ID in
`span.colorparcel`. Map Number → `tile_number`.

Values (subhead_val): Land / Ag Land / Extra Feat. / Building / Total Just /
Assessed Non-School & School / Differential / Exemptions / Taxable County &
School → county-side values mapped to ValueSummary (single-column → *_certified).

Tables (plain `tr/th`, class `attr_table`): **Building Information**
`# | Desc. | Yr Built | Yr Effective | Heated Area | Effective Area | Value`
(header-mapped; "effective area" needle, not "effective", to dodge the
Yr Effective column); **Recents Sales** `# | Date of Sale (ISO) | Instrument |
Qualification | Vac/Imp? | OR Book | OR Page | Price` (date converted to
m/d/yyyy, book/page joined); Extra Features table or `span.noresults` message.

### Files
- `duval_pao/adapters/baker.py` — `BakerAdapter` (GET record / POST search)
- `duval_pao/adapters/baker_parser.py` — `parse_baker_record(html)`
- `counties.py` — registered in CUSTOM_COUNTIES as "Baker (Macclenny)"
- `test_baker_fetch.py` — live verification

### Test parcels (verified live June 2026)
| parcel | what |
|---|---|
| 013S20003100010080 | GIVENS RANDY J & JEANNETTE — mobile home (fixture) |
| 013S20000000000015 | GIVENS RANDY JULIUS — single family, 9604 ARLIE GIVENS LN |
| 013S20003100010075 | SMITH JEROME KELVIN — vacant |

### Validation (sandbox)
28/28 assertions vs slimmed live-capture fixture; vacant edge (no-buildings
message → `num_buildings="0"`); 4 mocked-HTTP adapter tests (PIN normalization,
owner/address POST field mapping, 3-record hydration, cap 12); registry 39 +
GUI smoke PASS. Live POST search verified from Matt's machine via PowerShell
(name=GIVENS RANDY → 10 results).

### Recon notes (this session)
- **PowerShell via Windows-MCP** is the preferred recon channel: raw HTML,
  POST, file ops from Matt's machine (Chrome-extension chunking no longer
  needed for HTTP-reachable sites).
- **Brevard (bcpao.us):** `/api/v1/search` is OPEN to plain HTTP with a browser
  UA — params `lastname=`, `address=`, `account=` (+ `activeonly`, `size`,
  `page`), returns JSON summaries (owner, parcel, site, use, district,
  yearBuilt, latest sale, marketValue, acreage, subdivision, mailFormatted1-5).
  `/api/v1/account/{id}` (full detail) is WAF-403 to plain HTTP — needs a real
  browser (Playwright in-page fetch). Hybrid adapter planned.

---

## v70 — Brevard County hybrid JSON-API adapter (40 counties)

**Brevard (Melbourne/Titusville)** — `bcpao.us`. First pure-JSON adapter:
no HTML parsing at all.

### Protocol (verified live June 2026)
- **Search (plain HTTP, browser UA required):**
  `GET /api/v1/search?owner=|address=|parcel=|account=&activeonly=true&size=N&page=1`
  → JSON summaries (account, parcelID, owners, siteAddress, landUseCode,
  taxingDistrict, yearBuilt, latest sale + OR book/page, marketValue, acreage,
  subdivision, mailFormatted1-5, poolFlag).
  **Gotchas:** unknown params are silently ignored and return the ENTIRE roll
  (totalCount ≈ 395k) — the owner param is `owner=` (NOT lastname/name, both
  ignored); the adapter guards by treating totalCount > 250k as "no match".
- **Detail:** `GET /api/v1/account/{account}?activeonly=true` → full JSON
  (3 roll years of values, full sales history w/ qualification, buildings with
  construction elements + sub areas + extra features, landInfo, exemptions,
  legal). **WAF-blocked by TLS fingerprint** — plain HTTP 403s regardless of
  headers/cookies; must be fetched through real Chromium (Playwright
  `page.goto` → `<pre>` text → `json.loads`). Headless Brave/Chrome passes.

### Adapter design
`BrevardAdapter` = HTTP search + Playwright detail hydration:
- `get_by_parcel` accepts parcelID (`24-36-22-00-794.2`) or account number
  (6-8 digits) and routes to `parcel=` / `account=`.
- Searches hydrate up to `MAX_DETAIL_HYDRATIONS=6` full records through ONE
  shared Playwright session; the rest (and any Playwright failure) degrade
  gracefully to summary records (`parse_brevard_summary`) — still usable for
  pick-lists, missing assessed/taxable/legal.
- Detail JSON has NO land/building value split — only market/assessed/taxable
  (+ school variants). Floats are formatted `$1,000,660`-style. Sales:
  `qualified` bool → Q/U; `vacantOrImproved` true=V/false=I/null="".
  No beds/baths anywhere (Zillow covers, as usual).

### Files
- `duval_pao/adapters/brevard.py`, `duval_pao/adapters/brevard_parser.py`
  (`parse_brevard_detail` + `parse_brevard_summary`)
- `test_brevard_fetch.py` — live verification (`--parcel/--owner/--addr`;
  account numbers accepted)

### Test parcel
24-36-22-00-794.2 (account 2417048) — SNYDER, 600 LUCAS PL MERRITT ISLAND:
just $1,000,660 / assessed $977,870 / taxable $927,148; 4 sales (latest
4/29/2021 $1,000,000 WD 9105/1399 Q/I); SFR 1972, 1 story, base 2951 /
gross 4484, STUCCO, ENAMEL METAL roof; 6 XF incl. POOL; 1 land line 1.22 AC.

### Validation (sandbox)
33/33 detail-fixture + 7/7 summary-fixture assertions (fixtures from live
capture via headless Brave `--dump-dom` through the WAF); 6 mocked-HTTP adapter
tests (param routing, account routing, summary fallback, unfiltered-roll
guard, owner/address searches); full 8-county parser regression sweep PASS;
GUI smoke (40-county dropdown) PASS. Live verification pending on Matt's
machine (`python test_brevard_fetch.py`).

### Recon channel note
Headless Brave/Chrome `--dump-dom` with a custom UA (run via Windows-MCP
PowerShell) defeats TLS-fingerprint WAFs that block Invoke-WebRequest —
the new standard trick for protected county sites.

---

## v71 — Tyler iasWorld platform adapter; Citrus live (41 counties)

### New platform: Tyler Technologies iasWorld ("Datalet" sites)
`adapters/tyler.py` (`TylerAdapter(base_url)`) + `adapters/tyler_parser.py`
(`parse_tyler_record`, `extract_result_indexes`) + `tyler_county()` registry
factory. First county: **Citrus (Inverness)** — citruspa.org.

### Protocol (verified live June 2026)
1. `{base}/_web/search/commonsearch.aspx?mode=owner|address|realprop`
2. Disclaimer → click `#btAgree` (ASP.NET session; plain-HTTP agree POST
   loops — Playwright end-to-end, per the UpdatePanel lesson)
3. Fields: owner `#inpOwner`; address `#inpNumber` + `#inpStreet`;
   parcel `#inpParid` (accepts parcel ID or altkey) → `#btSearch`
4. Results: `tr.SearchResults` rows,
   `onclick="selectSearchRow('../Datalets/Datalet.aspx?sIndex=0&idx=N')"`;
   a single exact match auto-opens the record (detect `Datalet.aspx` in URL)
5. Record `Datalet.aspx?sIndex=0&idx=N` — the default view IS the full
   Summary (= mode=profileall): profile, mailing, All Owners, Value History
   (first row = latest year), Sales, Land & Agricultural, Residential
   (per building — **includes PAO bedrooms/baths** as
   "Bedrooms/Full Baths/Half Baths" `2/1/` → beds 2, baths full+0.5×half),
   Miscellaneous Improvements.

### Markup (stable Tyler classes)
`td.DataletHeaderTop` "Altkey: N" → tile_number; `td.DataletHeaderBottom`
parcel/owner/"STREET , CITY, ZIP"; label rows `DataletSideHeading`+
`DataletData`; grids via `DataletTopHeading`. Main profile table id is
county-branded → located by its "PC Code" row. Section ids matched with
anchored regexes (`^sales$`, `^land( |&|$)` …); grid columns matched
exact-header-first (single-letter `L`/`W` cols would otherwise substring-hit
"Line"). Coded values "NN - DESC" → after-dash.

### Test parcel
`17E19S15 2B000 0060` (altkey 1121493) — SMITH, 8325 W AMELIA CT HOMOSASSA:
0200 MOBILE HOME; land $11,200 / impr $54,116 / just $65,316 / assessed &
taxable $47,384; 3 sales (latest 12/01/1997 $100 corrective, WD 09/01/1996
$10,000 1152/1175); R5 1971, 672/672 sqft, 2 bed / 1 bath, METAL SIDING WD
FRAME; 7 misc improvements; 1 land line 0208 U-UNIT 65×160 LDRMH.

### Validation (sandbox)
40/40 record-fixture assertions (fixture rebuilt byte-perfect from live
Playwright capture on Matt's machine, datalet-div extraction + attr strip);
results-idx extraction tests; vacant edge (0 buildings / no sales / no
features) PASS; registry 41 + Duval default PASS; GUI smoke PASS. Live
verification pending: `python test_tyler_fetch.py` (log
`%TEMP%\aap_citrus_debug.log`).

### Platform probe results (for routing future counties)
`/_web/` Tyler path NOT found on: Hernando, Manatee, Polk, Pasco, Charlotte,
Martin, Highlands. Homepage fingerprints: Charlotte = classic ASP
(`RPSearchEnter.asp` — likely plain-HTTP win); Seminole `/search/parcels` and
Manatee `/search/` = modern apps (probe for JSON APIs à la Brevard); Volusia
has `/search/real-property-classic` (scrapeable variant?); Marion =
`SearchAgree.aspx` custom ASP.NET; Lake = `property-search.aspx`;
Putnam = apps.putnam-fl.com/pa/property AJAX/XML; Hernando/Polk homepages are
JS-rendered (re-probe via headless Brave).

### Sandbox note
Filesystem reset twice this cycle; project restored from
`/mnt/user-data/outputs/AAP_Windows_v70.7z`. Pre-v71 HTML fixtures
(qPublic/Grizzly/GSA/Baker/Brevard) were lost — their parsers are unchanged
and shipped, but sandbox regression sweeps for them need fixtures refetched
before the next parser-touching change. Citrus fixture lives at
`/home/claude/citrus/citrus_record.html` (17,176 bytes).

---

## v72 — Charlotte (classic ASP) + Manatee (JSON hybrid); 43 counties

### Charlotte (ccappraiser.com) — plain HTTP, classic ASP
`adapters/charlotte.py` + `charlotte_parser.py`. No Playwright, no ViewState.
- Search: POST `RPSearchQuery.asp` with `owner` (last-name-first) /
  `ParcelID_number` / `PropertyAddressNumber`+`PropertyAddressStreetName`
  plus section flags gen/tax/bld/lnd/sal/oth/leg=T. **`CurrentLandUse="Any"`
  is mandatory** — empty string silently returns zero rows (cost three
  probes to find).
- Results: rows link `Show_Parcel.asp?acct=NNNN` (trailing space in href).
  "Sorry, your selection returned no properties." on no match.
- Record: GET `Show_Parcel.asp?acct=..&gen=T&tax=T&bld=T&oth=T&sal=T&lnd=T&leg=T`.
  Carries **PAO bedrooms** (Building Information table), per-building
  components (exterior wall / roofing / heating-cooling / floor cover),
  certified just/assessed/taxable values, land lines, and a **FEMA flood
  zone table** (not modeled yet — candidate for future flood enrichment).
- Test parcel `402101353020` — LINZEY/SMITH, 17096 URSULA AVE PORT CHARLOTTE:
  SINGLE FAMILY 0100, just $238,584 / assessed $157,602 / taxable $132,602;
  10 sales (latest 7/21/2021); bldg 1 SFR 1988, 3 bed, 1265 heated / 2032
  gross, Masonry/Stucco, Metal Preformed roof; land $68,000 (2 lines).
- Validation: 40/40 fixture + results-helper assertions PASS.

### Manatee (manateepao.gov) — plain HTTP, JSON + HTML-fragment hybrid
`adapters/manatee.py` + `manatee_parser.py`. Cookie-jar opener; a warm-up
GET `/search/` establishes the WP session the model endpoints require
(without it the datatable GETs return empty rows — the key gotcha).
- Search: POST `…/models/pao-model-parcel-search-results.php` with
  `SearchQ=<url-encoded JSON array of {name,value}>`. Owner =
  `OwnLast`+`OwnFirst`; address = `Address`; parcel = `ParcelId`; always
  append `{"name":"RollType[]","value":"REAL PROPERTY"}`. Returns
  {cols, rows}; row[0] = parid.
- Record assembled from 5 endpoints sharing the session:
  owner (POST `pao-model-owner.php`, HTML fragment with situs/mailing/
  use-code/sec-twp-rge/legal/land-size), and GET datatables sales /
  value-history (row[0]=newest year) / buildings / land.
  Buildings carries **PAO Rooms "3/2/1"** → 3 bed, 2 full + 0.5×half baths,
  plus Const/ExtWall, RoofMaterial, RoofType.
- Test parcel `1063001307` — JOHNSON, 4515 BARRACUDA DR BRADENTON: 0100
  SINGLE FAMILY, land $171,700 / impr $606,484 / just $778,184 / assessed
  $402,254 / taxable $351,532; 8 sales; RES 1998, 3 bed / 2.5 bath, 2633
  living / 3442 under-roof, MASONRY/STUCCO, SHINGLES COMP, HIP/GABLE;
  1 land line 0.226 ac.
- Validation: 37/37 parser assertions + search-results helper PASS; **full
  live protocol verified plain-HTTP on Matt's machine** (search→owner→sales
  →value→buildings→land all populated via cookie-jar).

### Platform routing notes (probed this session)
- Tyler `/_web/` path NOT on Hernando/Manatee/Polk/Pasco/Charlotte/Martin/
  Highlands.
- Seminole (scpafl.org) = Blazor/SignalR app — needs live WebSocket tracing,
  parked.
- Charlotte classic-ASP and Manatee JSON-hybrid both plain-HTTP wins (done).
- Volusia has `/search/real-property-classic` — investigate next.
- Marion = `SearchAgree.aspx` custom ASP.NET; Lake = `property-search.aspx`;
  Putnam = apps.putnam-fl.com/pa/property AJAX/XML.

---

## v73 — Volusia (server-rendered HTML, disclaimer-cookie gated); 44 counties

### Volusia (vcpa.vcgov.org) — plain HTTP, no Playwright
`adapters/volusia.py` + `volusia_parser.py`. Cookie-jar opener; the
breakthrough was the **`acceptedNewDisclaimer=true` cookie** — without it the
summary page renders a "Parcel Not Found" / disclaimer stub and the data
sections never appear, regardless of session state. With it, the full
server-rendered HTML (~200-250 KB) carries every section.

- **Session**: GET `/search/real-property-classic` (establishes WP cookies),
  then inject `acceptedNewDisclaimer=true` into the jar.
- **Search**: POST `/api/search/real-property-classic` — DataTables
  server-side body (`draw`/`start`/`length` + the search-form fields:
  `short_parcel_id`, `altkey`, `ownername`, `streetnum`, `streetname`,
  `streetunit`, `zipcode`, `section`, `township`, `range`, `sublot`, `block`,
  `lot`, `subdivision`, `subdivision_search`). The site JS appends `*` to text
  fields for prefix matching; the adapter does the same (skipping the
  no-wildcard fields streetnum/streetdir/luc/millage_group/streetsuffix/
  cityname/subdivision). Returns clean JSON
  `{data:[{ALTKEY,PARCEL,OWNER,STREET,CITY,PC}], recordsTotal}`.
- **Detail**: GET `/parcel/summary/?altkey={ALTKEY}` (query string, NOT a path
  segment — `/parcel/summary/{id}` 404s). Server-rendered HTML.
- **Parsing** — every section ships in BOTH `.nomobile` (desktop) and
  `.mobile` layouts, so the parser always scopes to `.nomobile` to avoid
  double-reading. Header = `col-sm-5` `<strong>`label + `col-sm-7` value pairs
  (Alternate Key, Parcel ID, Township-Range-Section, Subdivision-Block-Lot,
  Physical Address, Owner(s), Mailing Address, Building Count, Property Use,
  Tax District, Homestead, Short Description). Values = `#section-values`
  label-col + per-year data-cols, newest first ("YYYY Working" = in-progress,
  "YYYY Final" = certified); Improvement/Land/Just only. Assessed + Taxable
  come from the `#taxAuthority` rows ($ cells = Just/Assessed/Ex/Taxable/Est;
  Assessed is uniform across authorities). Buildings = `col-sm-6` pairs under
  the "Building(s)" heading (Style, Year Built, Total SFLA, # Stories,
  # Bedrooms, Exterior Wall, Roof Cover/Type, HVAC; **fixture-bath counts** —
  3-Fixture = full bath, 2-Fixture = half). Land = `#section-land` grid.
  Sales = `#section-sales` grid (Book/Page, Instr No [absent on older deeds],
  Sale Date, Deed Type, Qualified, Vacant/Improved, Sale Price) — column
  mapping is pattern-based (date + price) to survive the missing-instrument
  case.
- **re_number** = the human Parcel ID (e.g. 803409010110); the altkey lives in
  `source_url` (`?altkey=…`). `get_by_parcel` accepts either: ≤8-digit pure
  altkey → direct summary fetch; otherwise → `short_parcel_id` search.
- Test parcels: altkey `2431768` / parcel `803409010110` — SMITH JOHN GREGORY,
  40 MONROE AVE DEBARY: 0100 SINGLE FAMILY, land $64,120 / impr $156,127 /
  just $220,247 (2026 Working) / assessed $78,259 / taxable $53,259; RANCH
  1955, 3 bed / 2 bath, 1428 SFLA, CINDER BLOCK, ASPHALT ROLLED / GABLE;
  1 land line 0.5171 ac; latest sale 07/15/2005 $26,000 QC. Vacant control:
  altkey `2279206`.
- **Validation**: 43/43 production-parser assertions (record + building +
  search-results, incl. missing-instrument sale); every parse function also
  verified against the real ~250 KB live HTML; **full live protocol confirmed
  plain-HTTP on Matt's machine** (session + disclaimer cookie → owner search
  22 records → summary fetch 249 KB with all sections present). 44 counties;
  GUI imports clean.

### Routing notes
- Volusia's `/api/search/real-property-classic` JSON + disclaimer-gated
  server-rendered summary = a clean plain-HTTP win (done).
- Still ahead (~25): Broward, Collier, Escambia, Hernando, Highlands,
  Hillsborough, Lake, Lee, Leon, Marion, Miami-Dade, Orange, Osceola, Palm
  Beach, Pasco, Pinellas, Polk, Putnam, St. Lucie, Santa Rosa, Sarasota,
  Seminole (Blazor/SignalR, parked), plus qPublic stragglers.

---

## v74 — Putnam (server-rendered PHP, lazy-loaded tabs); 45 counties

### Putnam (apps.putnam-fl.com/pa/property) — plain HTTP, no Playwright
`adapters/putnam.py` + `putnam_parser.py`. A server-rendered GrizzlyLogic-style
PHP app (`main.php`, every form posts to `./`). No disclaimer gate, but a
**cookie session is mandatory** because the detail tabs lazy-load and
*accumulate* in the session.

- **Session**: GET `{BASE}/` sets the PHP session cookie (cookie-jar opener,
  same pattern as Volusia/Manatee).
- **Search**: POST `{BASE}/` `action=Search.parcelSearch` with
  `search_by=Owner|Address|Parcel` + the matching field
  (`owner_name` / `search_address` / parcel `parcel_section`+`_township`+…).
  Results are `div.result-card[data-parcel-number]` cards carrying
  `data-parcel-pid` + `data-parcel-number` (the dashed 2-2-2-4-4-4 PIN).
- **Detail**: GET `{BASE}/?type=api&parcel={dashed}` renders the **Main** tab +
  the always-present **"Certified Parcel Details"** summary card and carries the
  internal `parcel_pid`. The other tabs (Value, Land, Sales, Improvements,
  Features) lazy-load via POST `action=Search.parcelDetails` +
  `parcel_pid`/`parcel_number`/`tab=<Tab>`. **The key gotcha**: each POST returns
  the *full page* with that tab now rendered, and loaded tabs accumulate in the
  session — so loading the tabs in sequence makes the **final** response contain
  every section, and the adapter parses just that one page (≈165 KB).
  `?type=api` is NOT a JSON API — it's a deep-link render. The `PRC` print report
  (`?Xaction=print&report=PRC`) is a 1.7 MB PDF, not used.
- **Parsing** — summary card = `col-4 font-weight-bold` label + value rows
  (Parcel/Owner/VID/911 Address/Mailing/Subdivision/Description=legal); 911 +
  mailing put street and "CITY [FL] ZIP" on separate lines (get_text("\n")
  split). Values from the `#details-Value` **Taxing Authorities** County row
  (Assessed Value = just/market, Assessed/Limited = assessed, Taxable Value);
  land value = sum of the `#details-Land` **Just Value** column; building value =
  `just − land` (Putnam shows no roll improvement-value column — the building's
  Depreciated Replacement Cost is cost-based and stored in
  `BuildingDetail.building_value` instead). Buildings from
  `#details-Improvements` label/value tables — **PAO Bed/Bath "3.0 / 2.0"**,
  Exterior Walls, Roof Framing/Cover, Floor Finish, Heating & Air (coded
  "NN - Desc" → text after dash); Area & Additions table → Base SF = living,
  sum of all Square Feet = gross. Extra features from `#details-Features`. No DOR
  use code is published — `property_use_desc` = building type, code left blank.
- **Parcel ids**: dashed `17-10-26-0000-0640-0010`; an 18-digit no-dash run is
  re-formatted automatically. `parcel_pid` (e.g. 80529) is the internal VID.
- Test parcel `17-10-26-0000-0640-0010` (VID 80529) — ALLEN THELMA R LIFE ESTATE,
  112 NOBLES TER PALATKA: Single Family 1980, 3 bed / 2 bath, 1853 living / 2526
  gross, Common Brick, Composition Shingle / Gable-Hip, land $17,700 / just
  $124,970 / assessed $124,970 / taxable $68,559; 4 sales (latest 10/13/2014 Life
  Estate WD 1391/1211); 6 extra features (gazebo, dock, fireplace…).
- **Validation**: parser verified against the live 169 KB all-tabs fixture (all
  fields), then **full protocol confirmed plain-HTTP on Matt's machine** —
  parcel fetch (dashed + 18-digit normalization), owner search (hydrated), and
  address search ("NOBLES TER" → 3 distinct houses with correct beds/baths/roof/
  HVAC/values/sales/multi-land-line). `.rpti` round-trip OK (Report.xml carries
  Putnam/owner/values/year/exterior). 45 counties; GUI imports clean; Duval
  still default. Debug log `%TEMP%\aap_putnam_debug.log`.
- Each record costs ~6 requests (deep-link + 5 tab POSTs); `MAX_SEARCH_RESULTS`
  is 12 so a full owner/address search can be heavy on the small county server.
  Known limitation: a multi-building parcel currently merges into one
  `BuildingDetail` (count is correct via the "N of M" header; the fixture and
  all live tests were single-building).

### Routing notes (still ahead, ~24)
Broward, Collier, Escambia, Hernando, Highlands, Hillsborough, Lake
(`property-search.aspx`, terms-of-use gate), Lee, Leon, Marion (`SearchAgree.aspx`,
agreement gate — both Lake/Marion are custom ASP.NET, likely Playwright), Miami-Dade,
Orange, Osceola, Palm Beach, Pasco, Pinellas, Polk, St. Lucie, Santa Rosa, Sarasota,
Seminole (Blazor/SignalR, parked), plus qPublic stragglers.

---

## v75 — Lake (ASP.NET WebForms, disclaimer-cookie gated); 46 counties

### Lake (lakecopropappr.com) — plain HTTP, no Playwright
`adapters/lake.py` + `lake_parser.py`. Classic ASP.NET WebForms behind a
disclaimer cookie gate. **The terms-of-use gate is just a cookie** (like
Volusia), and — the key finding — the search button is a real
`<input type=submit>`, NOT a `__doPostBack` LinkButton, so the ViewState search
replicates over plain HTTP (no Playwright despite being ASP.NET). One of the
richest plain-HTTP counties so far: PAO beds / full+half baths / living area /
exterior wall / year / Central A/C, plus market/assessed/taxable.

- **Session**: GET `property-disclaimer.aspx?to=%2fproperty-search.aspx%3f`,
  then POST it back (its `__VIEWSTATE` + the image-button `name.x`/`.y`) →
  server sets a **`TermsOfUse` cookie** that unlocks search + detail. Cookie-jar
  opener; gate accepted once per adapter instance.
- **Search**: GET `property-search.aspx` for a fresh `__VIEWSTATE`, then POST
  with `ctl00$cphMain$btnSearch=Search` + criteria fields `txtOwnerName` /
  `txtStreet`+`txtCity` / `txtAltKey` / `txtSection`+`txtTownship`+`txtRange`+
  `txtSubdivisionNum`+`txtBlock`+`txtLot`. Results render inline in the
  `cphMain_gvParcels` GridView (cols: view | Owner | Parcel Number |
  Alternate Key | City | Property Use); each row links
  `property-details.aspx?AltKey=N`.
- **Detail**: GET `property-details.aspx?AltKey=N`. Parsed from stable
  ASP.NET ids/classes: `table.property_head` header card (Name=owner /
  Alternate Key / Mailing Address / Parcel Number / Property Location=situs /
  Property Description=legal — the two address cells split street vs
  "CITY[,] FL[,] ZIP" on a `<br>`, so multi-word cities like MOUNT DORA / LADY
  LAKE survive); `cphMain_gvLandData` (line-1 Land Use "SINGLE FAMILY (0100)"
  carries the DOR use code; Land Value summed); `property_building_summary`
  per building (Year Built / Total Living Area / Central A/C / Bedrooms /
  Full + Half Bathrooms; the enclosing card has "Building Value: $..." and a
  Section grid whose FINISHED LIVING AREA row gives exterior wall + stories,
  floor areas summed to gross); `cphMain_gvImprovements` (extra features);
  `cphMain_gvSalesHistory` (Book/Page, date m/d/Y, Instrument=deed,
  Qualified/Unqualified→Q/U, Vacant/Improved→V/I, price);
  `cphMain_gvEstTax` (first/county row = Market=just / Assessed / Taxable).
  Coded values render "DESC (NN)" → code-in-parens stripped for display.
- **Parcel ids**: numeric **Alternate Key** (e.g. 3903065) is primary →
  `get_by_parcel` fetches the record directly. A full parcel strap
  `08-22-26-0301-000-12700` is split Section-Township-Range-SubdivisionNum-
  Block-Lot and searched (verified: returns the exact altkey). Privacy-redacted
  owners ("Not public record per F.S. 119.071", empty mailing) parse cleanly.
- Test parcel altkey `3903065` / strap `08-22-26-0301-000-12700` — A SMITH
  FAMILY TRUST, 2109 LULA RD MINNEOLA: 0100 SINGLE FAMILY, Residential 2017,
  5 bed / 4 bath, 3177 living / ~4058 gross, BRICK/BLOCK STUCCO, Central A/C;
  land $129,600 / just $561,147 / assessed $405,340 / taxable $353,929; 5 sales
  (latest 04/22/2021 QCD 5706/2299); 3 extra features (pool, deck, screen).
- **Validation**: parser verified against the live 91 KB detail fixture (all
  fields), then **full protocol confirmed plain-HTTP on Matt's machine** —
  altkey fetch, parcel-strap fetch, owner search (hydrated), address search
  ("LULA RD"/MINNEOLA → 12 distinct houses, varied beds/baths/values/sales).
  `.rpti` round-trip OK (Report.xml carries Lake/owner/taxable/year/exterior/
  city). 46 counties; GUI imports clean; Duval still default. Debug log
  `%TEMP%\aap_lake_debug.log`.
- Known limit: roof cover/framing isn't on Lake's detail page (Zillow fills, as
  usual). Stories reported from the FINISHED-LIVING-AREA section row.

### Routing notes (probed this session)
- **Marion (pa.marion.fl.us) = DevExpress** (`DXR.axd`, `ASPx*` controls,
  colorbox). The `SearchAgree.aspx` splash has no plain submit/agree button —
  the gate + the property search run on DevExpress callbacks (`__DXCallback`,
  encrypted control state), NOT a replayable WebForms postback. This is **not**
  a plain-HTTP win like Lake; it needs Playwright + DevExpress callback handling
  (or finding an underlying data endpoint behind the grid). Parked for a
  dedicated browser-driven session. (The earlier "Lake/Marion both custom
  ASP.NET, likely Playwright" note was half-right: Lake was a plain-HTTP cookie
  gate; Marion genuinely needs a browser.)
- **Lake — DONE this session** (plain HTTP, cookie gate + replayable ViewState).
- Still ahead (~23): Broward, Collier, Escambia, Hernando, Highlands,
  Hillsborough, Lee, Leon, Marion (DevExpress), Miami-Dade, Orange, Osceola,
  Palm Beach, Pasco, Pinellas, Polk, St. Lucie, Santa Rosa, Sarasota,
  Seminole (Blazor/SignalR, parked), plus qPublic stragglers.

### Big-county API/site recon (this session — for the next builder)
Probed the large remaining counties to map the landscape:
- **Lee (leepa.org) — BEST next target, ~half-reconned, plain-HTTP feasible.**
  Search `POST /Search/PropertySearch.aspx` is a **replayable ViewState POST**
  (NOT __doPostBack): send the hidden fields + `...$tmpl0$OwnerNameTextBox`
  (or `...$AddressTextBox` / the STRAP/Folio boxes) +
  `...$tmpl0$SubmitPropertySearch=Search`; results (≈360 KB) link
  `Display/DisplayParcel.aspx?FolioID=N` and show STRAPs
  (e.g. `07-46-24-19-00000.0689`). Detail `GET /Display/DisplayParcel.aspx?FolioID=N`
  (≈69 KB) is open, no gate. **Remaining work**: the detail layout is
  `div.sectionTitle` / `sectionSubTitle` + `textPanel`/`textField` (Owner Of
  Record, Site Address, Just, Property Description, building "Total Bedrooms /
  Bathrooms" in `table.appraisalDetails`) and is heavily interleaved with
  help-text tooltips — needs a careful section-scoped parser and a genuine
  RESIDENTIAL fixture (SMITH-owner results were mostly vacant lots; search a
  street/subdivision to get houses). FolioID is the internal key; STRAP is the
  public parcel id → get_by_parcel should resolve STRAP→FolioID via search.
- **Miami-Dade — PARKED (browser needed).** The public JSON API
  `/Apps/PA/PApublicServiceProxy/PaServicesProxy.ashx?Operation=GetPropertySearchByFolio|...`
  is fronted by a **NetScaler bot gate** (`NS_CSM_*` auto-submit interstitial →
  `Messages.aspx`); replaying the form just sets NSC_* cookies and the API still
  returns the gate. Needs Playwright/headless Chrome to clear it, then the JSON
  API is clean.
- **Sarasota (sc-pa.com)** reachable, no gate; backed by ArcGIS
  (`ags3.scgov.net/server/rest/...`) — probe the parcel FeatureServer layer for
  a rich CAMA-joined JSON win.
- **Orange (ocpaweb.ocpafl.org)** = Angular SPA + REST API (find the real
  `/api/...` data path, not the client route). **Pinellas (pcpao.gov)** modern
  site, reachable (quick-search likely calls a JSON endpoint). Both no gate.
- **Polk (polkpa.org)** CamaDisplay.aspx guess 404'd — re-probe the real path.

---

## v76 — Hillsborough (Tampa): plain-HTTP JSON API; 47 counties

Found via a parallel 8-county scout workflow (see the scout intel below). Lee was
confirmed **thin** (no beds/baths — public page always renders 0); the scout
surfaced four richness-10 winners. Built the cleanest first.

### Hillsborough (gis.hcpafl.org) — plain-HTTP JSON API, no browser
`adapters/hillsborough.py` + `hillsborough_parser.py`. The HCPA property-search
SPA is backed by a **public JSON web service** (`CommonServices`). No bot gate,
no cookies, no ViewState, no Referer — cold `requests` GETs return JSON. The
cleanest and richest county to date (beds/baths/year/living+gross SF/exterior
wall/roof structure+cover/HVAC/stories all native, plus full values + sales +
extra features). Marquee county (Tampa).

- **Search**: `GET {BASE}BasicSearch?owner=|address=|folio=|pin=&pagesize=N&page=1`
  → JSON array of rows `{pin, folio, displayFolio, owner, address, landUse,...}`.
  Owner search is the most reliable; address search is finicky (must match the
  indexed site-address form). `pin` is the detail key.
- **Detail**: `GET {BASE}ParcelData?pin={PIN}` — **MUST be the full pin**
  (e.g. `172701001000000000122U`), NOT the folio (folio→pin returns an empty
  stub, so resolve folio→pin via BasicSearch first). Returns the full record.
- `BASE = https://gis.hcpafl.org/CommonServices/property/search/`
- **Parsing** (pure JSON → PropertyRecord): owner is "LAST FIRST; ...;"
  (semicolons trimmed); siteAddress "STREET, CITY" split (zip borrowed from
  mailing when the mailing addr1 is the home); `buildings[]` — **skip the
  leading `{noData:true}` placeholder card** — gives yearBuilt, bedrooms,
  bathrooms (floats → trimmed), heatedArea (living), grossArea, stories, value,
  type, and `constructionInfo[]` decoded by element description (Exterior Wall /
  Roof Structure / Roof Cover / Interior Walls / Interior Flooring / Heat-Ac);
  `valueSummary[]` per district (marketVal=just, assessedVal, taxableVal — county
  taxable = the non-school district row, picked by max exemptions); `landLines[]`
  summed to land value; `salesHistory[]` (saleDate ISO→m/d/Y, deedType, book/page
  or docnum, qualified→Q/U, vacOrImp→V/I); `extraFeatures[]`. building_number is
  HCPA's real cardNumber (kept so extraFeatures' `building` ref stays consistent).
- **Parcel ids**: `get_by_parcel` accepts a 10-digit **folio** (→ BasicSearch
  folio→pin) or the long **pin** (→ direct/BasicSearch pin). Folio is stored as
  re_number, pin as tile_number.
- Test folio `0000190020` / pin `172701001000000000122U` — SMITH TRUSTEE,
  7006 JONES RD ODESSA: 0100 SINGLE FAMILY R, 2004, 4 bed / 3 bath, 2287 heated /
  3230 gross, 1 story, Masonry Frm: Stucco, Asphalt/Comp. Shingle / Gable Or Hip,
  Central; land $108,070 / impr $271,974 / XF $4,516 / just $384,560 / assessed
  $209,637 / taxable $158,226; 7 sales; 3 extra features.
- **Validation**: parser verified against the live ParcelData JSON, then **full
  protocol confirmed plain-HTTP on Matt's machine** — folio fetch, pin fetch,
  address exact-match, owner search ("JOHNSON ROBERT" → 12 records incl.
  single-family + townhouse, 2-story 2.5-bath, varied walls/years/values).
  `.rpti` round-trip OK (Report.xml carries Hillsborough/owner/living-SF/year/
  taxable/Stucco/city). 47 counties; GUI imports clean; Duval still default.
  Debug log `%TEMP%\aap_hillsborough_debug.log`.

### Scout intel — remaining richness-10 targets (build queue)
A parallel scout assessed 8 big counties. Confirmed clean plain-HTTP, beds/baths
present, exact protocols banked (see the scout run / this session's notes):
- **St. Lucie (paslc.gov)** — JSON API. search `GET api.paslc.gov/searchdata/api/
  propertylocation/realsimple/{ADDRESS}?skip=0&take=50` **with header Referer:
  https://apps.paslc.gov/** (without it returns body "404"); detail fans out
  `GET api.paslc.gov/recordcarddata/api/re/{building|assessmentvalue|sale|
  baserecordcard|totalArea|sfyi|exemption}/{propertyId}` (no Referer needed).
  Full beds/baths/year/SF/walls/roof/values/sales. Sample propertyId 25028.
- **Sarasota (sc-pa.com)** — ArcGIS JSON. `ags3.scgov.net/server/rest/services/
  Hosted/ParcelAppraisal2/FeatureServer/0/query?where=account='{acct}'&outFields=*&f=json`
  (building chars + values) + `Hosted/ParcelProperty/FeatureServer/0` (beds +
  mailing). HTML detail `sc-pa.com/propertysearch/parcel/details/{account}` for
  full sales. Filter stcd LIKE '01%'. Sample account 0056130025.
- **Polk (polkflpa.gov — domain moved from polkpa.org!)** — ASP.NET ViewState
  POST `CamaSearch.aspx?cookie_test=true` (echo ALL hidden fields + radio
  rblRealTangible="Real" + searchRE_name/searchRE_address/searchRE_id) →
  stateless `GET CamaDisplay.aspx?OutputMode=Display&SearchType=RealEstate&ParcelID={20-digit}`.
  Rich HTML (beds/baths/year/SF/walls/roof/stories/values/sales). Sample
  252801306000000060.
- **Orange (ocpaweb.ocpafl.org)** — Azure JSON API (richness 9, no roof).
  search `GET ocpa-mainsite-afd-standard.azurefd.net/api/QuickSearch/
  GetSearchInfoByAddress?address=...`; detail fan-out `api/PRC/*?pid={15-digit}`
  (GetPRCPropFeatBldg = beds/baths/year/SF/walls/stories). Current-year just_value
  is -1 until certification → use GetPRCStats + GetPRCCertifiedTaxes.
- **Pinellas** richness 8 (no beds/baths), **Collier** 6.5, **Lee** 6 — thinner.

---

## v77 — St. Lucie (Fort Pierce): plain-HTTP JSON record-card API; 48 counties

### St. Lucie (api.paslc.gov) — plain-HTTP JSON API, no browser
`adapters/stlucie.py` + `stlucie_parser.py`. Two .NET JSON backends, no
ViewState/bot gate. Very rich residential data (beds, full/¾/half baths, year +
effective year, finished/gross SF, exterior+interior wall, roof cover+structure,
frame, story height, heat type/fuel, A/C, multi-year land/building/assessed/
appraised(just)/taxable values, full sales history, outbuildings).

- **Search**: `GET api.paslc.gov/searchdata/api/propertylocation/realsimple/{ADDRESS}?skip=0&take=N`
  (address) and `propertylookup/real?filter=...` (parcel) — **both REQUIRE header
  `Referer: https://apps.paslc.gov/`** (without it the endpoint returns the literal
  body "404"). The detail API needs no Referer.
- **Detail**: `GET api.paslc.gov/recordcarddata/api/re/{resource}/{propertyId}`
  for resource in baserecordcard | building | assessmentvalue | sale | totalArea |
  sfyi | exemption — each a JSON list (pick the latest `YearID`); assembled into
  one record. propertyId (int, e.g. 25028) is the key; parcelId is the public
  dashed strap.
- **Parser** maps: baserecordcard → owner(Owner1-3)/mailing(Street1-2/City/State/
  Zip)/site(SiteAddress+SiteCity)/legal/LUC/SecTnRng; building → year/beds/baths
  (Full + 0.75·¾ + 0.5·Half)/finished+gross SF/wall/roof/frame/story/heat/floors;
  assessmentvalue (latest year) → land/building/SFYI(extra-feature)/just(
  TotalAppraisedValue)/assessed/taxable; totalArea → acres/lot SF; sale →
  date(ISO→m/d/Y)/price/deed/book-page/NALCodeDescription (as the qualification
  text); sfyi → outbuildings (no $ published).
- **Gotchas handled**: (1) the Kendo `~contains~` filter **truncates a value at
  its first "-"**, so a dashed parcel strap is resolved by ANDing a
  `parcelId~contains~{segment}` per dash-segment, then exact-matching client-side
  (a naive contains returns the wrong parcel). (2) The search API returns
  **duplicate rows per propertyId** — deduped. (3) **Owner search is NOT exposed**
  (propertyownership endpoints 404) — `search_by_owner` is intentionally left
  unsupported so the GUI reports it cleanly rather than returning empty.
- **Parcel ids**: `get_by_parcel` accepts a short **propertyId** (direct) or a
  dashed **parcelId** strap (AND-contains resolve + exact match).
- Test propertyId `25028` / parcel `2415-703-0130-200-0` — BURNEY/AVERY,
  1707 OLEANDER BLVD FORT PIERCE: 0100, Single Family Average 1987, 2 bed / 2 bath,
  960 living / 1301 gross, 1 story, Vinyl Siding, Metal/Gable, FrcdHotAir/Central;
  land $70,700 / impr $112,800 / XF $1,100 / just $184,600 / assessed $43,394;
  WD 3/5/2009 $80,000; 3 outbuildings.
- **Validation**: parser verified against the live record-card JSON, then **full
  protocol confirmed plain-HTTP on Matt's machine** — propertyId fetch, parcel
  fetch (corrected to exact match), address search ("EDGEWOOD" → 10 unique records
  incl. vacant lot, 1945 SFR 3bd/2ba, multi-family). `.rpti` round-trip OK. 48
  counties; GUI imports clean; Duval still default. Debug log
  `%TEMP%\aap_stlucie_debug.log`.

---

## v78 — Sarasota: plain-HTTP ArcGIS CAMA JSON; 49 counties

### Sarasota (ags3.scgov.net) — plain-HTTP ArcGIS FeatureServer JSON, no browser
`adapters/sarasota.py` + `sarasota_parser.py`. The county's public ArcGIS server
hosts two CAMA layers queried with `f=json` — no bot gate, no auth. Rich
residential data (year/baths/SF/roof/wall/pool + self-consistent value breakdown
from one layer, **bedrooms + mailing** from the other).

- **Layers**: `Hosted/ParcelAppraisal2/FeatureServer/0` (primary — account/strap,
  name1, locn+locd+locs situs, stcd use, subname, yrbl/effyearblt, living,
  grossarea, bath, halfbath, storyhgt, roofcover_desc, roofstruct_desc,
  primewall_desc, pool, lsqft, legal1, land_val/improvemt/just/assessed/taxable
  with **land+building=just**, xfob_val, sale_amt/sale_date epoch-ms/qual_code,
  prv_sal_am/prv_sal_dt prior sale — NO bedroom). `Hosted/ParcelProperty/
  FeatureServer/0` (supplement — `bedr` bedrooms, name_add2..5/city/state/zip
  mailing, fulladdress situs incl city/state/zip, zoning, municipality).
- **Query**: `{layer}/query?where=<sql>&outFields=*&returnGeometry=false&f=json`.
  address → ParcelProperty `where fulladdress LIKE '%...%'`; owner →
  ParcelAppraisal2 `where name1 LIKE '%...%'`; parcel → `where account='{acct}'`.
  account = 10-digit zero-padded (== strap without dashes); `get_by_parcel`
  zero-pads the input. Each record = one query per layer, merged.
- **Parser** uses ParcelAppraisal2 for the value summary (self-consistent roll —
  ParcelProperty's just/assd are a different roll year and would break the
  land+building=just identity) and building chars, and ParcelProperty for
  bedrooms + mailing + situs CSZ. stcd→use-desc via a small map (0100 Single
  Family, etc.). baths = bath + 0.5·halfbath.
- **Gotchas handled**: (1) sale_date is epoch-ms here but a string elsewhere —
  `_date_any`; **0/negative/out-of-range epochs crash `datetime.fromtimestamp`
  on Windows** → guarded to "". (2) situs city/state/zip is parsed from
  fulladdress AFTER stripping the situs street prefix (else a multi-word city is
  swallowed into the street). (3) Search dedupes accounts.
- **Scope note**: ArcGIS carries only current + prior sale (2 rows) and a total
  extra-features value (xfob_val), not itemized. Full sales history + itemized
  features would need the PAO HTML detail (`sc-pa.com/propertysearch/parcel/
  details/{account}`) — not built; the 2-sale + total-XF coverage is sufficient
  for a 1004 reference.
- Test account `0056130025` — WALK TRUST, 2201 WEBBER ST SARASOTA: 0100 Single
  Family 1953, 4 bed / 3.5 bath, 2267 living / 3281 gross, 1 story, Stucco,
  Metal galvanized / Gable; land $346,400 / impr $208,500 / XF $51,800 / just
  $554,900; sale 11/16/2020 $665,000.
- **Validation**: parser verified against both live ArcGIS layers, then **full
  protocol confirmed plain-HTTP on Matt's machine** — parcel fetch, owner search,
  address search ("WEBBER ST" → 12 records, varied beds/baths/year/walls/roof/
  values incl. a commercial parcel). `.rpti` round-trip OK. 49 counties; GUI
  imports clean; Duval still default. Debug log `%TEMP%\aap_sarasota_debug.log`.

---

## v79 — Polk (Bartow): plain-HTTP CAMA HTML; 50 counties 🎉

### Polk (polkflpa.gov) — plain HTTP, no Playwright
`adapters/polk.py` + `polk_parser.py`. **Domain moved from polkpa.org →
polkflpa.gov** (old domain serves a "domain changed" stub). Classic ASP.NET CAMA
site. Very rich residential HTML (beds/full+half baths/year/living+under-roof SF/
exterior wall/roof structure/frame/story/values/sales).

- **Detail**: `GET /CamaDisplay.aspx?OutputMode=Display&SearchType=RealEstate&
  ParcelID={id}` — **STATELESS** (no cookies/session), ~116 KB HTML. ParcelID is
  the parcel strap with dashes stripped (25-28-01-306000-000060 → 252801306000000060).
- **Search**: ASP.NET WebForms, replayable. GET `/CamaSearch.aspx` for session
  cookies + `__VIEWSTATE`/`__VIEWSTATEGENERATOR`/`__EVENTVALIDATION` (parse inputs
  with **BeautifulSoup**, not regex — the ViewState value is too big/quote-heavy
  for a naive regex and gets dropped, silently no-opping the search). POST to
  `/CamaSearch.aspx?cookie_test=true` echoing ALL hidden fields +
  `ctl00$mainCopy$rblRealTangible=Real` + `searchRE_name` (owner) /
  `searchRE_address` (address) / `searchRE_id` (parcel) + `submitSearch`. Results
  link `CamaDisplay.aspx?...ParcelID=N`.
- **Parsing** — owners + mailing come from the **nested table rows** (which keep
  the street/csz line breaks the flat get_text loses — a flat-text split
  mis-segments mailing street vs city when mailing≠site). Site address from the
  clean "Physical Street Address" / "Postal City and Zip" labels. Use code from
  "Property (DOR) Use Code" = "DESC (Code: NNNN)". Building chars: Living Area /
  Total Under Roof / Actual Year Built / Building Value from a text block, plus an
  **Element/Units/Information table** (BEDROOM/FULL BATH/HALF BATH in the Units
  col; STYLE/EXTERIOR WALL/ROOF STRUCTURE/FRAME/SUBSTRUCT/STORY HEIGHT in the
  Information col). Values: a Desc/Value table (LAND/BUILDING/EXTRA FEATURES) +
  the per-district value-summary table — located by **header substring** (its
  headers are `<br>`-joined, e.g. "FinalAssessed Taxes", and there are 9 cols),
  taking the county row's Just/Assessed/Taxable by header index. Sales and Land
  from their captioned tables. Values reconcile (land+building+XF = just).
- Test parcel `25-28-01-306000-000060` — HAACK/WHITNEY, 1006 LAKESHORE DR
  AUBURNDALE: 0180 Res. Lakefront, SINGLE FAMILY 1925, 3 bed / 2 bath, 2460 living
  / 2690 under-roof, 2 story, COMMON BRICK, GABLE-SHINGLE, WOOD FRAME, Central;
  land $64,000 / impr $305,190 / XF $3,000 / just $372,190 / assessed $344,226 /
  taxable $293,504; 9 sales.
- **Validation**: parser verified against the live 116 KB detail fixture, then
  **full protocol confirmed plain-HTTP on Matt's machine** — parcel fetch (dashed
  normalized), address search ("LAKESHORE DR" → 12 records incl. SFRs of varied
  era/wall/roof, vacant municipal lots use 8089, mobile home), owner search
  ("HAACK" → 4 records across Polk cities w/ correct mailing splits). `.rpti`
  round-trip OK. **50 counties**; GUI imports clean; Duval still default. Debug
  log `%TEMP%\aap_polk_debug.log`.

> **Milestone: 50 / 67 Florida counties live.** This session added Putnam (v74),
> Lake (v75), Hillsborough (v76), St. Lucie (v77), Sarasota (v78), Polk (v79).

---

## v80 — Orange (Orlando): plain-HTTP Azure JSON API; 51 counties

### Orange (ocpafl.org) — plain-HTTP JSON API, no browser
`adapters/orange.py` + `orange_parser.py`. The OCPA Angular site is backed by an
**unauthenticated JSON API on Azure Front Door**. No bot gate, cookies, or auth.
Rich residential data (beds/baths/year/living+gross SF/exterior+interior wall/
stories/values/sales) — **the only gap is roof material** (OCPA publishes none).

- **API base**: `https://ocpa-mainsite-afd-standard.azurefd.net/`. (A second host
  `ocpa-web-api-ams.azure-api.net` is MSAL-protected — ignore it; all parcel data
  is on the afd-standard host and is open.) Send Referer/Origin
  `https://ocpaweb.ocpafl.org/`.
- **Search**: `GET api/QuickSearch/GetSearchByOwnerName?ownerName=` /
  `GetSearchInfoByAddress?address=` / `GetSearchInfoByParcel?pid=`
  (+`&page=1&size=N&sortBy=&sortDir=`) → rows {ownerName, propertyAddress,
  parcelId, ...}. `parcelId` = the 15-digit pid.
- **Detail**: fan out `api/PRC/*` by pid — GetPRCGeneralInfo (owner/addresses/
  dorCode/prcTaxYear), GetPRCPropFeatBldg (beds/baths/dateBuilt/livingArea/
  grossArea/extWall/intWall/floors), GetPRCPropFeatLand, GetPRCPropFeatLandArea,
  GetPRCPropFeatLegal, GetPRCPropFeatXfob, GetPRCPropertyValues, GetPRCCertifiedTaxes,
  GetPRCSales. **NB: param case differs** (`?pid=` on some, `?PID=` on others).
- **Value gotcha**: the CURRENT roll year is uncertified pre-October → all
  `GetPRCPropertyValues` numbers are **-1**. The adapter refetches
  `GetPRCPropertyValues?...&taxYear={prcTaxYear}` (the latest certified year from
  GeneralInfo) for real land/building/market(just)/assessed values, and takes
  county taxable from the `GetPRCCertifiedTaxes` **CTY** (General County) row.
- **Parsing**: baths float→trimmed; sales saleDate ISO→m/d/Y, vacImpCode→V/I,
  book/page or instrNum; roof left blank (not published). `MAX_SEARCH_RESULTS=8`
  (each record fans out ~10 API calls).
- Test parcel `272003843803710` — SMITH, 4834 HAVILLAND DR MOUNT DORA: 0103
  SINGLE FAM CLASS III, 2015, 4 bed / 3 bath, 1927 living / 2476 gross, 1 story,
  Cb.Stucco; land $65,000 / impr $288,960 / just $353,960 (certified 2025) /
  assessed $215,067 / taxable $164,345; sale 10/31/2015 $193,000 SWD.
- **Validation**: parser verified against the live PRC JSON, then **full protocol
  confirmed plain-HTTP on Matt's machine** — parcel fetch, address exact-match,
  owner search (certified prior-year values resolved; land+building=just). `.rpti`
  round-trip OK. 51 counties; GUI imports clean; Duval still default. Debug log
  `%TEMP%\aap_orange_debug.log`.

---

## v81 — Pinellas (Clearwater): plain-HTTP JSON search + HTML detail; 52 counties 🎉

### Pinellas (pcpao.gov) — plain HTTP, no Playwright
`adapters/pinellas.py` + `pinellas_parser.py`. Drupal site, Cloudflare passive
(cold `requests` works). Rich values/SF/structural-elements/sales but **no
bed/bath counts published** (Zillow fills those, like the thin qPublic counties).
- **Search**: POST `https://www.pcpao.gov/dal/quicksearch/searchProperty`
  (urlencoded, header `X-Requested-With: XMLHttpRequest`, Origin/Referer pcpao):
  body `input={q}` + `search_option={mode}` + `searchsort={mode}` (mode =
  address|owner|parcel_number — **both keys required or recordsTotal=0**) +
  `url=https://www.pcpao.gov` + `draw=1&start=0&length=10` + DataTables
  `columns[0..2][...]` scaffolding. Response JSON `{data:[row,...]}`; each row is
  11 HTML-string cells — extract the STRAP from the detail href in cell [2]/[4]
  (`property-details?s={17-digit STRAP}`); cell [5]=site, [7]=DOR use
  (filter '0110' for SFR), [8]=legal, [10]=GIS link w/ dashed parcel.
- **Detail**: GET `https://www.pcpao.gov/property-details?s={STRAP}` (~180 KB).
  "Parcel Summary" flat text: `Parcel Number {p} Owner Name {owner} More
  Property Use {code desc} Site Address {street CITY, FL ZIP (Unincorporated)}
  Mailing Address {...}` (owner/mailing render `***** *****` when privacy-masked;
  owner ids `#owner_details`/`#first_second_owner`). Building block:
  `Year Built {y} Living SF {l} Gross SF {g} Living Units {u} Buildings {n}`.
  Structural Elements: Foundation / Floor System / Exterior Walls / Roof Frame /
  Roof Cover / Floor Finish / Heat / Quality / Building Type. Value-history table
  (TH `Year | Just/Market Value | Assessed Value/SOH Cap | County Taxable Value |
  School Taxable Value | Municipal Taxable Value`; newest row first). Land table
  (TH `Property Use | Land Dimensions | Unit Value | Units | Method | Total
  Adjustments | Adjusted Value`). Sales table (TH `Sale Date | Price | Qualified
  / Unqualified | Vacant / Improved | Grantor | Grantee | Book / Page`).
- **Parsing**: site/mailing/owner come from dedicated ids — `label#site_address`,
  `div#mailling_add` (note the site's misspelling), `span#first_second_owner` +
  `span#third_owner` (owner; `<br>`-split names; renders "***** *****" when
  privacy-masked → emitted as empty owner). Use code/desc + Year Built/Living SF/
  Gross SF from flat text. Structural Elements from a label:value table
  (Exterior Walls, Roof Frame, Roof Cover, Heating, Unit Stories, Building Type,
  Floor Finish, Interior Finish). Values from the value-history table (newest row
  = County Taxable). Land + Sales (Q/U, V/I) from their captioned tables.
- **Parcel ids**: STRAP (reordered parcel digits — section/range swap) is the key.
  `get_by_parcel` fetches a bare 17/18-digit STRAP directly, or resolves a dashed
  parcel number via a `parcel_number` search.
- Test STRAP `153016647570050080` / parcel `16-30-15-64757-005-0080` —
  ALLEN/JOHNSON, 10865 117TH LN SEMINOLE: 0110 Single Family, 1979, Living 2,005 /
  Gross 2,741, 1 story, Cb Stucco/Cb Reclad, Shingle Composition / Gable Or Hip,
  Central Duct; land $183,864 / just $431,980 / assessed $272,371 / taxable
  $221,649; 7 sales. (Masked-owner control: STRAP 152735199080010140.)
- **Validation**: parser verified against a live non-masked fixture, then **full
  protocol confirmed plain-HTTP on Matt's machine** — strap fetch, dashed-parcel
  fetch (resolves to strap via search), address search ("117TH LN" → 12 records).
  `.rpti` round-trip OK. 52 counties; GUI imports clean; Duval still default.
  Debug log `%TEMP%\aap_pinellas_debug.log`.

> **Milestone: 52 / 67 Florida counties live.** This session added 8: Putnam (v74),
> Lake (v75), Hillsborough (v76), St. Lucie (v77), Sarasota (v78), Polk (v79),
> Orange (v80), Pinellas (v81).

---

## v82 — Palm Beach (West Palm Beach): plain-HTTP PAPA HTML; 53 counties

A second parallel scout (Palm Beach, Broward, Pasco, Escambia, Leon, Osceola,
Santa Rosa, Hernando, Highlands) found all 9 buildable plain-HTTP — ranked
Palm Beach=10, Santa Rosa=10, Osceola=9.5, Highlands=9.5, Leon=9, Broward=8,
Pasco=8, Hernando=8(arcgis), Escambia=7.5. Built the richest first.

### Palm Beach (pbcpao.gov / PAPA) — plain HTTP, no browser
`adapters/palmbeach.py` + `palmbeach_parser.py`. ASP.NET MVC PAPA site, no bot
gate/ViewState/cookies. **The richest HTML county** — full structural element
table (beds/full+half baths/year/exterior wall/roof structure+cover/interior
wall/floor/AC/heat/stories), value history, sales, extra features, land.

- **Search**: `POST {ROOT}/AutoComplete/SearchAutoComplete` urlencoded
  `propertyType=RE&searchText={term}` (min 3 chars). **propertyType MUST be RE**
  ("REAL" silently returns tangible/TPP junk — the #1 trap). → JSON
  `[{"text":"<addr/owner>, <city>","pcn":"P:<17-digit PCN>"}]`; strip the "P:".
  Matches address OR owner. Dedupe PCNs (trust/title-holder entries repeat).
- **Detail**: `GET {ROOT}/Property/Details?parcelId={17-digit PCN}` → ~150 KB HTML.
- **Parsing**: merge every `TH=[Field,Value]` table into one label→value dict
  (location/municipality/PCN/sqft/acres/use + the building structural block);
  owner+mailing from the `Owner(s)|Mailing Address` table (owner = first
  `<br>`-line; mailing split on the municipality name); value history table
  (newest = column 1: Improvement/Land/Total Market=just); assessed table
  (Assessed/Exemption/Taxable); `#salesTable`; Description|Year Built|Units
  extra features; Land Line table. **Gotcha**: fields embed U+FFFD as a separator
  ("0100<FFFD>SINGLE FAMILY", "MSY: CB STUCCO") — use-code split on `\W`.
  living = "Area Under Air"; gross = "Total Square Feet*".
- **Parcel ids**: PCN, accepted dashed (08-43-45-29-03-002-0180) or undashed.
- Test PCN `08434529030020180` — KINGSLEY, 100 NW 10TH CT BOYNTON BEACH: 0100
  SINGLE FAMILY, SFR 1969, 3 bed / 2 bath, 1358 living / 1730 gross, 1 story,
  MSY: CB STUCCO, CONCRETE TILE / GABLE-HIP; land $101,199 / impr $144,860 /
  just $246,059 / assessed $101,795 / taxable $46,073; 6 sales, 4 extra features.
- **Validation**: parser verified against the live 150 KB fixture, then **full
  protocol confirmed plain-HTTP on Matt's machine** — parcel fetch (dashed +
  undashed), owner search (deduped), address search ("100 NW 10TH" → 4 distinct
  parcels incl. a vacant one). `.rpti` round-trip OK. 53 counties; GUI imports
  clean; Duval still default. Debug log `%TEMP%\aap_palmbeach_debug.log`.

---

## v83 — Santa Rosa (Milton): plain-HTTP Remix JSON; 54 counties

### Santa Rosa (srcpa.gov) — plain-HTTP JSON, no browser
`adapters/santarosa.py` + `santarosa_parser.py`. Two Remix apps on nginx, no bot
gate/cookies/ViewState. Very rich (exterior wall / roof cover+structure / frame /
foundation / interior wall / floor / HVAC, beds/baths/year/SF, full value
breakdown, sales, extra features).

- **Search**: `POST search.srcpa.gov/property/query` (urlencoded `street=` |
  `name=` | `parcelId=`) → JSON `{results:[{parcelKey, parcelNumber, ownerName,
  situsAddress, homestead, vacantImproved, zoning}]}`.
- **Detail**: `GET parcelview.srcpa.gov/?parcel={dashed parcelNumber}` → HTML
  embedding `window.__remixContext`; parse `state.loaderData['routes/_index']`.
- **Parsing** (JSON): parcelInformation (number/situs "STREET, CITY, ZIP"/
  propertyUsage "SINGLE FAMILY (000100)"→code 0100/acreage/legal);
  ownerInformation (name/address/city/state/zip5-zip4); valuation.values[] keyed
  by valueType.description for the latest taxYear (Just (Market) Value / Co.
  Assessed Value / Co. Taxable Value / Land Value / Building Value / Extra
  Feature Value); buildings.units[] (stories/yearBuilt.actual/squareFeet.actual
  =gross/heated=living/bedrooms/bathrooms/value) + buildings.components[] mapped
  by category (EXTERIOR WALL/ROOF COVER/ROOF STRUCTURE/INTERIOR WALL/FLOOR[highest
  %]/HEATING/AIR CONDITIONING); land.segments[]; sales[].record (ISO date→m/d/Y,
  qualification, improved→I/V); extraFeatures[].
- Test parcel `36-2N-29-0000-00212-0000` — NORRED, 5169 OLD BERRYHILL RD MILTON:
  0100 SINGLE FAMILY, SFR 1973, 3 bed / 2.3 bath, 1844 living / 3667 gross, 1
  story, BRICK, TIMBERLINE SHINGLE / HIGH PITCH, CENTRAL; land $79,200 / impr
  $183,344 / XF $32,000 / just $294,544 / assessed $172,945 / taxable $122,223;
  4 extra features (pool, pool screen, fireplace, shed). (Santa Rosa stores baths
  as a decimal, e.g. "2.3" — passed through raw.)
- **Validation**: parser verified against the live remix JSON, then **full
  protocol confirmed plain-HTTP on Matt's machine** — parcel fetch, address
  search ("Berryhill" → 10 records incl. cemetery/timberland/vacant). `.rpti`
  round-trip OK. 54 counties; GUI imports clean; Duval still default. Debug log
  `%TEMP%\aap_santarosa_debug.log`.

---

## v84 — Osceola (Kissimmee): plain-HTTP OData JSON; 55 counties

### Osceola (property-appraiser.org) — plain-HTTP OData v4 JSON, no browser
`adapters/osceola.py` + `osceola_parser.py`. Open OData v4 API at
`search.property-appraiser.org/api/v1/` — no auth/cookie/token/ViewState
(reCAPTCHA guards only the feedback form). Rich (beds/baths/year/SF/exterior
wall/roof cover+structure/floor/heat/values/sales/extra features).

- **Search**: `GET ParcelMarket?$filter=indexof(Owners,'{NAME}') gt -1` (owner) /
  `startswith(Situs,'{ADDR}')` (address) / `strap eq '{strap}'` (parcel) →
  `{"value":[{strap, dsp_strap, Owners, Situs, ...}]}`. Terms must be UPPERCASE.
- **Detail**: fan out by trimmed strap — `ParcelMarket` (Owners/Situs/Mail/
  dorCode-dorDesc/ayb/HeatedArea/grossBldArea/currJustValue/currassessedvalue/
  currTaxable/tot_lnd_val/tot_bld_val/tot_xf_val/Legals/totalAcres/subName),
  `Bld` (Bedrooms/Bathrooms/HalfBathrooms/YearBuilt/BuildingSqFeet/HeatedSqFeet/
  BuildingValue — uses capitalised field `Strap`; RoofCover/ExteriorWall usually
  null here), `struct_el` (rows tp_dscr→cd_dscr: ROOF COVER / ROOF STRUCTURE /
  EXTERIOR WALL / INTERIOR WALL / FLOOR COVERING / HEATING TYPE — the real source
  for roof/wall), `sales` (dos ISO/price/trans_dscr/or_bk-or_pg/qu_flg Q-U/vi I-V),
  `xfob` (l_dscr/units/asd_val), `Lnd_c` (land_type/uts/unit_type/val).
- **Parcel ids**: strap (18-char alnum, e.g. 0125285099000I0200); dashed display
  01-25-28-5099-000I-0200 (get_by_parcel strips non-alnum).
- Test strap `0125285099000I0200` — NASRI, 4652 EGG HARBOR DR KISSIMMEE: 0111
  SINGLE FAMILY-IMPROVED, 2016, 4 bed / 3 bath, 3294 living / 4289 gross,
  CONCRETE BLOCK STUCCO, COMPOSITE SHINGLE / GABLE-HIP, CARPET, H/C SPLIT AC;
  land $85,000 / impr $405,700 / XF $4,600 / just $495,300 / assessed $495,300 /
  taxable $363,713; 3 extra features.
- **Validation**: parser verified live, then **full protocol confirmed plain-HTTP
  on Matt's machine** — parcel fetch (dashed normalized), owner search ("SMITH" →
  8 records, varied roof/wall/beds). `.rpti` round-trip OK. 55 counties; GUI
  imports clean; Duval still default. Debug log `%TEMP%\aap_osceola_debug.log`.

---

## v85 — Highlands (Sebring): plain-HTTP CAMA HTML; 56 counties

### Highlands (hcpao.org) — plain HTTP, no browser
`adapters/highlands.py` + `highlands_parser.py`. ASP.NET MVC, server-rendered
HTML, no bot gate/JS/ViewState/cookies. Rich (beds/year/SF/exterior wall/roof
structure+cover/floor/HVAC/values/sales) — **no bath COUNT** (publishes a Bath
Fixtures count only, which is plumbing fixtures not baths → baths left blank).

- **Search**: `POST {ROOT}/Search` urlencoded — owner
  `SearchMode=RealEstate-OwnerName&RealEstateOwnerName=` / address
  `SearchMode=RealEstate-Address&RealEstateStreetName=` (+RealEstateStreetNumber)
  / parcel `SearchMode=RealEstate-ParcelId&RealEstateParcelId=`. Results table
  rows link `/Search/Parcel/{ParcelID}`.
- **Detail**: `GET {ROOT}/Search/Parcel/{ParcelID}` (~30 KB HTML; detail contains
  a U+22C5 char — decode utf-8).
- **Parsing**: site address = the `<p>` after the h2 (street`<br>`CITY,FL ZIP);
  owner/mailing/"DOR Code: NN - DESC" from header text (bound the DOR desc before
  the "Neighborhood" label); Value Summary + Taxable Value Summary label/value
  tables (Total Building/XF/Land/Just; Total Assessed (Capped)/Exemptions/
  Taxable); Element|Code|Description table (Exterior Wall, Roof Structure, Roof
  Cover, Interior Wall/Flooring, Heating Fuel/Type, Air Cond. Type, Bedrooms
  "3.0"→3); Subareas Totals row (Gross Area=gross, Adjusted Area=living);
  Buildings block AYB = year built. **Sales table has a TWO-row header** with
  Book|Page|Month|Year sub-columns — data rows are 9 fixed `td` cells
  (Book|Page|Month|Year|TypeInst|Qual|Vac/Imp|ReasonCode|Price); date=Month/Year.
  Land Lines + Extra Features from their tables (skip the `th` header rows).
- **Parcel ids**: ParcelID = dense 19-char no-dash form WITH a trailing class
  letter (29343207000300270S), taken from the result href — the dashed display
  (S-32-34-29-070-0030-0270) is NOT the URL key; a dashed/partial id is resolved
  via a parcel search.
- Test ParcelID `29343207000300270S` — POLLIO, 1039 LAKEVIEW DR SEBRING: 01
  SINGLE FAMILY, 2005, 3 bed, 2848 living / 3508 gross, C.B. Stucco, Modular
  Metal / Gable or Hip, Carpet, Central; land $126,948 / impr $356,792 / XF
  $21,176 / just $504,916 / assessed $307,180 / taxable $255,769; 4 sales,
  7 extra features.
- **Validation**: parser verified against the live 30 KB fixture (sales/land
  header-row bugs fixed), then **full protocol confirmed plain-HTTP on Matt's
  machine** — parcel fetch, address search ("LAKEVIEW" → 12 records). `.rpti`
  round-trip OK. 56 counties; GUI imports clean; Duval still default. Debug log
  `%TEMP%\aap_highlands_debug.log`.

---

## v86 — Leon (Tallahassee): plain-HTTP CAMA HTML (terms-gated); 57 counties

### Leon (search.leonpa.gov) — plain HTTP, no browser
`adapters/leon.py` + `leon_parser.py`. ASP.NET Core, terms-cookie gate +
antiforgery token + DataTables JSON search. Rich (beds/baths/year/SF/exterior
wall/roof frame+cover/stories/values/sales).

- **Session**: GET `/Terms?requestedAction=Property` → `__RequestVerificationToken`;
  POST `/Terms/Agree` {redirectTarget:Property, token} → sets `lcpa-public-terms`.
- **Search**: GET `/Search/Property` for a FRESH token; POST
  `/Search/ExecutePropertySearch` (X-Requested-With:XMLHttpRequest) with the
  DataTables scaffolding (columns ParcelId/Owners/Address/PropertyUse/Acreage/View)
  + token + **ONLY the populated field** (OwnerName / Address). **CRITICAL: do
  NOT send empty search fields — model binding silently breaks → 0 rows.** →
  JSON `{data:[{ParcelId, Owners, Address, PropertyUse, Acreage}]}`.
- **Detail**: GET `/Property/Details/{ParcelId}` (URL-encode the internal spaces;
  ParcelId e.g. `111730  D0080`) → ~2.5 MB HTML.
- **Parsing**: summary via label elements (Location=site, Owner(s), Mailing
  Address — use the **parent text** for the complete value, a sibling holds only
  the street; Property Use "0100 - DESC"; Subdivision; Acreage trimmed to the
  number); Buildings table (Yr Built / Heated-Cooled SqFt=living / Auxiliary SqFt;
  gross=heated+aux); Characteristics table (Stories / Exterior Wall / Roof Frame /
  Roof Cover / **Bed/Bath/Half "6/4/0"** → beds 6, baths full+0.5·half); Value
  History table (latest row Land/Building/Total Market=just); Certified Taxable
  table (county row Assessed/Taxable); Sales table.
- Test ParcelId `111730  D0080` — ROBBINS, 1037 BETTON RD TALLAHASSEE: 0100
  SINGLE FAMILY RESIDENTIAL, 1938, 6 bed / 4 bath, 3110 living / 4865 gross, 1
  story, Siding Average, Composition Shingle / Wood Framed-Truss; land $200,000 /
  impr $375,573 / just $575,573 / assessed $386,626 / taxable $335,904; 4 sales.
- **Validation**: parser verified against the live 2.5 MB fixture (mailing-csz +
  acreage over-capture fixed), then **full protocol confirmed plain-HTTP on
  Matt's machine** — parcel fetch (terms-gated), owner search ("ROBBINS GEORGE" →
  7 records). `.rpti` round-trip OK. 57 counties; GUI imports clean; Duval still
  default. Debug log `%TEMP%\aap_leon_debug.log`.

---

## v87 — Broward (Fort Lauderdale): plain-HTTP page-method JSON; 58 counties

### Broward (web.bcpa.net) — plain-HTTP page-method JSON, no browser
`adapters/broward.py` + `broward_parser.py`. AngularJS front end, but the data is
an ASP.NET page-method JSON API on `search.aspx` (POST Content-Type
application/json; responses wrapped `{"d":{...k__BackingField}}`). No bot gate.
Rich on values/beds/baths/year/SF/sales; **no exterior wall / roof / stories /
extra features** (BCPA doesn't publish construction detail).

- **Search**: `POST {BASE}/GetData` {value, cities:"", orderBy:"NAME",
  pageNumber:"1", pageCount, arrayOfValues:"", selectedFromList:"false",
  totalCount:"Y"} → `d.resultListk__BackingField[{folioNumber, ownerName1/2,
  siteAddress1/2}]`. Single-box (owner or address).
- **Detail**: `POST {BASE}/getParcelInformation` {folioNumber, taxyear:"2025",
  action:"CURRENT", use:""} → `d.parcelInfok__BackingField[0]`.
  `BASE = https://web.bcpa.net/BcpaClient/search.aspx`.
- **Parsing**: ownerName1/2; situsAddress1+situsCity+situsZipCode; mailingAddress1/2;
  useCode "01-01 Single Family"; actualAge=year; beds; baths; bldgUnderAirFootage
  =living; bldgTotSqFootage=gross; bldgValue/landValue/justValue (land+building=
  just); sohValue=assessed; taxableAmountCounty=taxable; sales in **parallel
  arrays 1..5** (saleDate{i}/stampAmount{i}=price/deedType{i}/bookAndPageOrCin{i}=
  CIN/saleVerification{i}→Q); legal.
- **Parcel ids**: 12-digit folio (484125211340; get_by_parcel strips non-digits).
- Test folio `484125211340` — HUNTER, 6660 NW 12 ST MARGATE: 01-01 Single Family,
  1970, 2 bed / 1 bath, 1061 living / 1454 gross; land $26,810 / impr $245,220 /
  just $272,030 / assessed $101,770 / taxable $46,048; 5 sales.
- **Validation**: parser verified live, then **full protocol confirmed plain-HTTP
  on Matt's machine** — folio fetch, address search. `.rpti` round-trip OK.
  58 counties; GUI imports clean; Duval still default. Debug log
  `%TEMP%\aap_broward_debug.log`.

---

## v88 — Pasco + Hernando + Escambia (parallel-built); 61 counties 🎉

The final three build-ready counties, **built in parallel by a 3-agent Workflow**
(each agent recon-verified live, wrote its adapter+parser, and self-validated;
the registry edit + live re-verification + `.rpti` checks were done in the main
loop). All plain-HTTP, no browser. All value-reconciled (land+building+XF = just).

### Pasco (search.pascopa.com) — plain-HTTP HTML
`adapters/pasco.py` + `pasco_parser.py`. IIS WebForms but **GET-driven** (no
ViewState). Search GET `default.aspx?pid=add|nam&key=GWI&...&recs=100` → rows
`parcel.aspx?parcel=(19char)`; detail GET `parcel.aspx?parcel=<19char>`.
**Gotcha**: the 19-char URL id REVERSES the first three 2-digit groups of the
dashed display id (display SS-TT-RR-... → URL RR TT SS ...) — `_url_id()` handles
it; there is no parcel-search mode so get_by_parcel reorders + GETs directly.
Building info is a label-then-value TEXT run (regex-parsed); living=BAS01 Sub
Lines row, gross=sum of Sub Lines Sq.Feet. **No bedrooms published** (baths yes,
e.g. 1.5). Sample `2025110040000000370` — STUBBS, 11825 MAGNOLIA ST SAN ANTONIO:
00100 Single Family 1981, 1.5 bath, 1245 living / 1896 gross, Average wall, Metal
roof; just $223,457 / assessed $97,710 / taxable $46,299.

### Hernando (services2.arcgis.com) — plain-HTTP ArcGIS JSON
`adapters/hernando.py` + `hernando_parser.py`. Public AGOL org `x5zvhhxfUuRDntRe`,
no token (the Blazor site itself is NOT scrapeable). **Correction to the scout
protocol**: the value fields live on `ESRI_PropSearch/FeatureServer/6` (not
NewPropSearch/6) — that layer has core + values, used for all search+detail.
Values: CER_JUST_VALUE/CER_LAND_VALUE/CER_BLDG_VALUE/CER_FEAT_VALUE/
CER_ASSESSED_CNTY/CER_TAXABLE_CNTY. Deep tables key on **ALT_KEY == PARCEL_KEY
plain int**: layer 31 BLDG_CHARACTERISTICS (BED_ROOMS/BTH_ROOMS/STORIES/BASE_AREA),
layers 11+10 SALES (unioned; EFF_DAY is yyyy-mm-dd on both), layer 32 features.
Exterior wall/roof left blank (ELEMENT01..12 are internal codes with no published
domain). Sample `PARCEL_KEY=214547` — PEREZ, 6385 SPRING HILL DR: Single Family
1969, 2 bed / 2 bath, 1148 living / 2012 gross; just $159,984 / assessed
$138,378; 9 sales.

### Escambia (escpa.org/CAMA) — plain-HTTP HTML
`adapters/escambia.py` + `escambia_parser.py`. IIS WebForms. **Gotcha**: the
search POST 302-redirects to a server-SESSION-keyed page, so a **cookie-jar
opener** (like lake.py) is required for owner/address search; the detail page is
cookieless. Search: GET `Search.aspx` for ViewState → POST (txtValue + btnSubmit
+ hfMode='REAL ESTATE SEARCH') → `SearchResultList` grid `ctl00_MasterPlaceHolder_grdv`
(col 3 = Parcel ID); detail GET `Detail_a.aspx?s=<16-digit>` (Detail.aspx 404s).
Parsed label-then-next-line; Assessments grid top row (latest year) Land/Total
(=just)/Cap Val (=assessed); taxable = total − exemptions; structural elements
(EXTERIOR WALL, ROOF COVER, NO. STORIES, HEAT/AIR); Areas (gross + BASE=living).
**No beds/baths** (only plumbing fixtures). Sample `021S291004000000` — SHIRAZI,
10090 SCENIC HWY: SINGLE FAMILY RESID 1984, 1602 living / 2949 gross, BRICK-FACE/
VENEER, COMPOSITION SHG; just $268,133 / assessed $268,133 / taxable $268,133;
6 sales, extra features (carport, metal building, tennis court).

- **Validation**: each agent self-validated against a live fixture; then **the
  main loop re-verified all three live on Matt's machine** — parcel fetch + owner/
  address search (Pasco owner→12, Hernando address→12, Escambia owner→2) +
  `.rpti` round-trip, all clean. 61 counties; GUI imports clean; Duval still
  default. Debug logs `%TEMP%\aap_{pasco,hernando,escambia}_debug.log`.

> **Milestone: 61 / 67 Florida counties live.**

---

## v89 — Miami-Dade (Miami): plain-HTTP JSON API; 62 counties 🎉

**Florida's LARGEST county — and it turned out NOT to need a browser.** The old
NetScaler bot gate was on `www.miamidade.gov`; the PA app **moved to
`apps.miamidadepa.gov`**, whose PaServicesProxy JSON API has **no gate** — plain
`requests` works. (Confirmed by driving the SPA with Playwright to capture its
real calls, then verifying plain-HTTP.)

### Miami-Dade (apps.miamidadepa.gov) — plain-HTTP JSON, no browser
`adapters/miamidade.py` + `miamidade_parser.py`.
- **API base**: `https://apps.miamidadepa.gov/PApublicServiceProxy/PaServicesProxy.ashx`.
- **Search**: `GET ?Operation=GetAddress&clientAppName=PropertySearch&myAddress=
  {addr}&myUnit=&from=1&to=N` → `{MinimumPropertyInfos:[{Strap, Owner1,
  SiteAddress}], Total}`. **The operation is `GetAddress`, NOT
  GetPropertySearchByAddress** (that one ignores the address and returns a
  default — cost real time). Owner search: `GetOwner` does NOT honor an
  owner-name param → `search_by_owner` left unsupported.
- **Detail**: `GET ?Operation=GetPropertySearchByFolio&folioNumber={13-digit}` →
  full record: PropertyInfo (FolioNumber formatted, DORCode/Desc, YearBuilt,
  BedroomCount, BathroomCount, HalfBathroomCount, FloorCount=stories,
  BuildingHeatedArea=living, BuildingGrossArea=gross, LotSize),
  OwnerInfos[].Name, MailingAddress, SiteAddress[].Address, Assessment.
  AssessmentInfos[] (newest first: TotalValue=just/LandValue/BuildingOnlyValue/
  ExtraFeatureValue/AssessedValue), Taxable.TaxableInfos[].CountyTaxableValue,
  SalesInfos[] (DateOfSale/SalePrice/SaleInstrument/OR book-page/QualifiedFlag/
  VacantFlag/grantor-grantee), Land.Landlines[] (filtered to latest RollYear),
  ExtraFeature.ExtraFeatureInfos[], LegalDescription (pipe-separated). No
  exterior wall / roof material in the JSON.
- **Parcel ids**: 13-digit folio; strap display NN-NNNN-NNN-NNNN.
- Test folio `0351060000080` — KOURAKOS, 4884 SW 88 ST CORAL GABLES: 0101
  RESIDENTIAL - SINGLE FAMILY, 1997, 5 bed / 7 bath, 5564 living / 9151 gross;
  land $3,774,008 / impr $2,084,938 / XF $79,280 / just $5,938,226 / assessed
  $4,904,171 / taxable $4,853,449; 5 sales.
- **Validation**: parser verified against the live folio JSON (values reconcile
  exactly), then **confirmed plain-HTTP on Matt's machine** — folio fetch +
  address search. `.rpti` round-trip OK. 62 counties; GUI imports clean; Duval
  still default. Debug log `%TEMP%\aap_miamidade_debug.log`.

> **Milestone: 62 / 67 Florida counties live.**

---

## v90 — Lee (Fort Myers): plain-HTTP NAL-field HTML; 63 counties

### Lee (leepa.org) — plain HTTP, no browser (THIN county)
`adapters/lee.py` + `lee_parser.py`. Infragistics WebForms. **Thin** — no
bedrooms/bathrooms/exterior-wall/roof, and sales carry a price but no reliable
date (Zillow fills, like the other thin counties). FL's 8th-largest county.

- **Key insight**: the on-page $ value tables are AJAX-loaded and ABSENT from the
  static GET, but the page embeds a static **"NAL File Data Fields" block**
  (Florida DOR NAL standard, `FNN:  value <br/>`, F01..F92) with everything we
  need — parse that instead.
- **Search**: POST `/Search/PropertySearch.aspx` — scrape __VIEWSTATE + the WebTab
  `clientState`, then POST with **`__EVENTTARGET = ...$tmpl0$SubmitPropertySearch`**
  (REQUIRED to fire the postback), `SearchSouceGroup` = SiteRadioButton |
  OwnerRadioButton | STRAPRadioButton, and AddressTextBox / OwnerNameTextBox /
  STRAPTextBox → results grid links `Display/DisplayParcel.aspx?FolioID=N`.
- **Detail**: GET `/Display/DisplayParcel.aspx?FolioID=N`; parse the NAL block.
- **NAL map**: F02 parcel/strap (compact → 19-44-24-C4-00737.0320), F08 just,
  F11 assessed, F13 taxable, F14 land (building = just−land), F38 latest sale
  price, F41 land sqft, F44 year built, F46 DOR use code (first 2 = class →
  description), F47 total building area, F51 owner, F52/F54/F56 site, F65
  subdivision, F75/F76/F77 township/range/section, F79/F81/F82 mailing.
- **Parcel ids**: FolioID (numeric internal key) → direct GET; a strap is
  resolved via a STRAP search.
- Test FolioID `10169794` / strap `19-44-24-C4-00737.0320` — HUNT, 1002 SE 16TH
  ST CAPE CORAL: 0119 Single Family 1990, 4494 SF; land $95,535 / impr $274,458 /
  just $369,993 / assessed $146,257 / taxable $121,257; CAPE CORAL UNIT 22.
- **Validation**: parser verified against the live fixture (values reconcile
  land+building=just), then **confirmed plain-HTTP on Matt's machine** — folio
  fetch, owner search ("HUNT KENNETH" → 5 records). `.rpti` round-trip OK. 63
  counties; GUI imports clean; Duval still default. Debug log `%TEMP%\aap_lee_debug.log`.

> **Milestone: 63 / 67 Florida counties live.**

---

## v91 — Martin (Stuart): plain-HTTP embedded-JSON + detail HTML; 64 counties

### Martin (pamartinfl.gov) — plain HTTP, no browser (RICH county)
`adapters/martin.py` + `martin_parser.py`. The overlooked 4th missing county —
turned out a clean plain-HTTP win, richer than Lee. The PAO site referenced a
dead GovernMax host (`fl-martin-appraiser.governmax.com`, DNS fails) and a public
ArcGIS (`geoweb.martin.fl.us`, sales-only) — both red herrings. The live data is
a Joomla-fronted `.gov` app.

- **Key insight**: the search-results page **embeds the full records as JSON** in
  the HTML — `...,"results":{"records":[ {...} ]}`. No API key, POST, or cookies.
- **Search**: GET `/app/search/real-property?search={q}&searchField=all` →
  `extract_records()` balances braces after `"results"` and reads `.records[]`.
  searchField=all matches owner/address/parcel/subdivision. Each record carries
  AIN (internal id), PIN (parcel), PrimaryOwner/SecondaryOwner, Situs*, Mail*,
  PropertyUseClass, Land/Improvement/Total market, Assessed, Exemptions,
  CountyTaxable, the most-recent sale (SaleDate/SalePrice/Grantor/DeedType/
  FullBookPage), LegalDescription, Subdivision, LegalAcres, District.
- **Detail (enrich)**: GET `/app/search/view/{AIN}` — server-rendered card; its
  "Building Information" block is label/value lines parsed into construction
  detail (Building Type, Year Built, Bedrooms, Full/Half Baths, Finished Area,
  Wall, Exterior Cover, Roof Cover, Stories). `build_record()` merges JSON core +
  detail building.
- **ids**: PIN public parcel (01-38-40-011-000-00040-3); AIN internal id.
- Sample PIN `01-38-40-011-000-00040-3` (JONES, 2790 SW MURPHY RD PALM CITY):
  0100 Single Family, 2003, 3bd/2ba, 2,196 SF concrete block / stucco / metal
  roof / 1 story; land $247,500 + impr $278,820 = just $526,320 (reconciles),
  assessed $214,884, taxable $164,162; sale 03/01/2002 $60,000; 2.285 AC; HIDDEN BAY.
- **Validation**: parser verified vs live fixtures, then **confirmed live on
  Matt's machine** — parcel fetch, owner search ("JONES JAMES" → 8 enriched
  records), address search ("OCEAN BLVD" → 12 results). `.rpti` round-trip OK. 64
  counties; GUI imports clean; Duval still default. Debug `%TEMP%\aap_martin_debug.log`.

> **Milestone: 64 / 67 Florida counties live.**

---

## v92 — Seminole (Sanford): Playwright DOM-scrape of a Blazor/SignalR app; 65 counties

### Seminole (scpafl.org) — Playwright-runtime adapter (RICH county)
`adapters/seminole.py` + `seminole_parser.py`. The project's FIRST adapter for a
Blazor WASM + SignalR site. Data flows over a SignalR WebSocket (NOT in static
HTML), but the app **renders the full record into the DOM**, so the adapter
drives headless Chromium (the Brevard/Duval `_find_chromium()` pattern) and parses
the rendered page — no WS tracing needed.

- **Search flow (verified live June 2026)**: goto `https://www.scpafl.org/` →
  type the query into the single "Search for Property By Anything" box with REAL
  keystrokes (`page.keyboard`/`inp.type(delay=…)` — a Playwright `fill()` does NOT
  fire the Syncfusion typeahead) → wait ~3.5s for the dropdown → press
  **ArrowDown then Enter** to open the top suggestion (an ElementHandle.click() is
  intercepted by the fixed nav bar; keyboard selection is the reliable path) →
  app navigates to `/search/parcels/details/?APPRID={internal id}` → parse
  `page.content()`.
- **Suggestion line** (used for owner/address result lists): `"<owner> <parcel>
  <address> <city> <zip> [TD:.., DOR:..]"` — `parse_suggestion()` splits it.
- **Detail DOM** (`parse_seminole_detail`): header summary (Market/Assessed/
  Taxable; Use, Living Area, Bedrooms, Bathrooms, Land Size, Tax District,
  Zoning); detail block (Owner, Mailing, Legal, Property Use Code "01:Single
  Family", Subdivision); Value Summary with a Certified|InProgress column pair
  (take the FIRST $: Just/Market, Land Value (Market), Building Value, Depreciated
  Other Features); Building table (Use, Construction, Year Built, Floors, Base/
  Total Area). Living Area→heated, Total Area→gross, construction→exterior_wall.
- **ids**: public parcel `##-##-##-XXX-XXXX-XXXX`; APPRID is the internal detail id.
- **get_by_parcel** types the exact parcel → ArrowDown+Enter. **Search** reads the
  suggestion list then re-opens each match (capped 6) — slow (~15s/parcel; the
  cost of driving a SignalR app) but complete. One headless browser per call.
- Sample parcel `19-21-32-501-0000-2840` (SMITH, 597 WHISPER OAKS CT OVIEDO): 01
  Single Family, 1994, 3bd/2ba, 1,888 SF living / 2,353 gross, CB/STUCCO FINISH;
  land $95,000 + building $282,470 + features $29,792 = just $407,262 (reconciles),
  assessed $301,774, taxable $250,363.
- **Validation**: parser verified vs live fixture, then **live on Matt's machine**
  — get_by_parcel; full-address search; owner search (3 enriched parcels); and an
  **adversarial pass across 4 diverse parcels** (3 single-family + 1 VACANT
  waterfront) — all reconcile (land+building+features = just), vacant correctly
  carries no building. `.rpti` round-trip OK. 65 counties; GUI imports clean;
  Duval still default. Debug `%TEMP%\aap_seminole_debug.log`.
- **Hardened after a multi-agent adversarial code review** (3 lenses × verify):
  goto uses `domcontentloaded` not `networkidle` (SignalR WS never goes idle);
  search box matched by placeholder not "first visible input";
  `page.set_default_timeout(15000)`; ArrowDown+Enter result is checked against the
  requested parcel (logged on mismatch); fractional baths (`2.5`) parsed; the
  same-line site-address regex made greedy-street/lazy-city; multi-word cities
  (Winter Springs, Lake Mary, Altamonte Springs) handled in the suggestion parser;
  the Building table parses **all** rows (one `BuildingDetail` per building);
  legal-description line cap raised; risky bare `<n> SF` living-area fallback
  removed; `source_url` taken from the real `page.url`.

> **Milestone: 65 / 67 Florida counties live.**

---

## v93 — Marion (Ocala): plain-HTTP DevExpress WebForms PRC; 66 counties

### Marion (pa.marion.fl.us) — plain HTTP, no browser (RICH county)
`adapters/marion.py` + `marion_parser.py`. The "DevExpress = needs Playwright"
assumption was WRONG — re-probing (Miami-Dade lesson) showed the site is ASP.NET
**WebForms** (server-rendered), so the Property Record Card is a plain GET. Also
the county hosts a public **ArcGIS Parcels layer**. FAST (get_by_parcel ~1s).

- **Search**: GET `PropertySearch.aspx?SearchBy={Name|Address}&Parms={query}` —
  server-rendered results grid linking `PRC.aspx?key={ALT_KEY}`
  (`extract_prc_keys`). (The DevExpress *parcel* search needs a callback, so…)
- **get_by_parcel**: resolve parcel→ALT_KEY via the public ArcGIS layer
  `…/MCPA_Services/Parcels/MapServer/0/query?where=PARCEL='{p}'&outFields=ALT_KEY`
  (ALT_KEY == the PRC key), then fetch the card. ArcGIS Parcels also carries
  owner/situs/mailing/PC (no values — those are on the card).
- **Detail**: GET `PRC.aspx?key={ALT_KEY}` → Property Record Card.
  `parse_marion_prc` reads: header (parcel after "{year} Property Record Card",
  Prime Key, owner+mailing from "Property Information" block, PC use code, Acres,
  Situs); the value block (8 positional $ after "Certified Value": land / buildings
  / misc / total just / assessed / exemptions / taxable / school — land+bldg+misc
  == just); building (Year Built, Bedrooms, **fixture baths** [3-Fixture = full,
  2-Fixture = half], and the 10-col sections grid's first RES row →
  Exterior Walls / Stories / Total Flr Area = living); legal ("Property
  Description"); sales ("Property Transfer History"); land ("Land Data").
- **Gotchas**: the whole PRC is ONE nested layout table → parse the building
  sections **positionally from text lines**, not as a `<table>`. The parcel# regex
  must anchor to "{year} Property Record Card" (else it grabs the appraiser's name
  "Jimmy H. Cowan"). `_money($0)` must return "" (a vacant lot's $0 buildings
  otherwise emit an empty BuildingDetail). Income-valued parcels (commercial /
  large multi-family) show land/buildings/misc = **N/A** (breakdown won't
  reconcile, by design — just/assessed/taxable still captured).
- Sample parcel `8003-0338321` (ROBINSON, 329 MARION OAKS BLVD OCALA): PC 01,
  2021, 3bd / 2 full baths, 1,351 SF, CONC BLK-STUCO; land $10,296 + buildings
  $217,306 + misc $684 = just $228,286 (reconciles); taxable $228,286.
- **Validation**: parser verified vs SF + vacant fixtures, then **live on Matt's
  machine** — get_by_parcel (~1s), address search (10 results), owner search (2),
  and an **adversarial pass across PC codes** 00/01/02/03/04 (vacant→0 buildings,
  single-family, mobile home all reconcile; multi-family is income-valued N/A;
  condo was a county-side "unavailable" parcel — handled gracefully). `.rpti`
  round-trip OK. 66 counties; GUI clean; Duval default. Debug `%TEMP%\aap_marion_debug.log`.

> **Milestone: 66 / 67 Florida counties live.**

---

## v94 — Collier (Naples): county-GIS thin adapter; 67 counties — ALL OF FLORIDA

### Collier (Naples) — official Collier County GIS, plain HTTP (THINNEST county)
`adapters/collier.py` + `collier_parser.py`. The appraiser site
(collierappraiser.com) puts a **deliberate anti-automation gate** on its Real
Property search: a direct `goto`, AND a legitimate frameset click-through to
`/Main_Search/search_rp.html`, both redirect to
`Main_Search/Security/blocked.html`; every plain-HTTP URL returns the same 3056-byte
shell. The CAMA data (values/building/sales) is intentionally not scrapeable and
**we do not bypass that gate** (no stealth/evasion — it's an explicit access
control). Tangible Personal Property and non-search pages are NOT gated, but the
Real Property search specifically is.

- **Legitimate source used instead — the Collier *County* government GIS**
  (services2.arcgis.com/SlIq32SqARUHIhSx, found via the ArcGIS/AGOL Hub):
  - parcels: `Parcel/FeatureServer/2` → ParcelId, Folio, OwnerLine1, SiteCity,
    SiteZipCode, SiteStreetAddress.
  - acres: `Parcels/FeatureServer/42` (FOLIO → TOTALACRES).
- **It publishes ONLY** owner + site address + folio + acres — no values, year,
  beds/baths, or sales (those are the appraiser's gated data). So Collier is the
  project's **thinnest** county by design: those fields stay empty and **Zillow
  fills them downstream** (same pattern as the other thin counties, just thinner).
- get_by_parcel(folio) `where Folio='…'` (ParcelId fallback); search_by_owner
  `UPPER(OwnerLine1) LIKE`; search_by_address `UPPER(SiteStreetAddress) LIKE`.
- Sample folio `78532904842`: JACKSON JOSHUA THOMAS, 15441 CORTONA WAY NAPLES
  34120, 0.19 AC.
- **Validation**: live on Matt's machine — folio fetch, address search (12),
  owner search. `.rpti` round-trip OK. 67 counties; GUI clean; Duval default.
  Debug `%TEMP%\aap_collier_debug.log`.

> # 🎉 Milestone: 67 / 67 — EVERY Florida county is live.
>
> Coverage of all 67 Florida county Property Appraiser sites is complete. 66
> carry full county CAMA data (values reconciling land+building≈just); Collier is
> intentionally thin (owner/site/folio/acres from the county GIS + Zillow) because
> its appraiser site blocks automation. Verified by diffing the 67-county list
> against `counties.py`.

### (historical) Batch-2 build queue — all built ✓
  plain-http-html · **Broward** 8 json-api (page-method `search.aspx/GetData` +
  `getParcelInformation` {folioNumber,taxyear,action:CURRENT}; sample 484125211340;
  no wall/roof/stories) · **Pasco** 8 plain-http-html · **Hernando** 8 arcgis-json
  · **Escambia** 7.5 plain-http-html. (Full protocols in the scout run output.)
