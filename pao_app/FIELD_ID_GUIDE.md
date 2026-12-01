# Appraise-It Pro Field ID Verification Guide

The RPTI generator pre-fills the FNMA 1004 form using field IDs that have now
been verified three ways:

1. **[CONFIRMED via SFREP sample]** — the ID appears in SFREP's official
   reference sample at https://api.sfrep.com/resources/StaticSample.rpti
2. **[CONFIRMED via FDP]** — the ID was verified by clicking the form field in
   Appraise-It Pro's Field Details Pane (some users confirmed visually).
3. **[GUESS]** — still unverified. Only 1 field is a [GUESS] in v53.

As of v53, **all 79 emitted field IDs have been diffed against SFREP's
StaticSample.rpti** and 78 of them match a real form field. Only the
subject-block's `HeatingFuel` text field remains a [GUESS] because the
sample didn't have it populated (Zillow returned only heating type, not
fuel, for the sample property).

---

## Field-routing rules (obeyed throughout `rpti_export.py`)

1. **County PAO data is source of truth.** It is NEVER overwritten.
2. **Zillow fills fields the county leaves blank,** or fields the county
   doesn't track at all (HOA, appliances, fireplaces, flood, etc.).
3. **Subjective / judgment fields are left blank for the appraiser:**
   Effective Age, Quality of Construction (Q1-Q6), Condition (C1-C6), View,
   Location, Functional Utility, all adjustments, all narratives,
   reconciliation, final value opinion, appraiser certifications.
4. **One tax-routing special case:** county publishes taxable VALUE, not
   annual TAXES PAID. The FNMA "R.E. Taxes $" field wants taxes paid, so
   Zillow's `taxHistory.taxPaid` is the authoritative source for
   `RealEstateTaxAmount`. (The 1004 has no field for the county's taxable
   or assessed value — those facts are rolled into the `DataSources` audit
   note instead.)

---

## How to find a Field ID in Appraise-It Pro (if you need to verify more)

1. Launch Appraise-It Pro
2. Go to **Settings → Advanced → check "Show Development tab"** → Save
3. Open or create an **FNMA 1004** report
4. Click the **Development** tab in the ribbon
5. Click **Field Details Pane**
6. Click inside any field on the report
7. The **Field ID** is shown in the pane

---

## Field ID Verification Table

### Subject identification

| Form field                | Data source                  | Field ID used             | Status |
|---------------------------|------------------------------|---------------------------|--------|
| Street address            | PAO site_address             | `StreetAddress`           | CONFIRMED ✓ |
| Second line address       | Derived "City, ST ZIP"       | `SecondLineAddress`       | CONFIRMED ✓ |
| City                      | PAO site_city_state_zip      | `City`                    | CONFIRMED ✓ |
| State                     | PAO site_city_state_zip      | `State`                   | CONFIRMED ✓ |
| Zip code                  | PAO site_city_state_zip      | `ZipCode`                 | CONFIRMED ✓ |
| County                    | "Duval" (hardcoded)          | `County`                  | CONFIRMED ✓ |
| Borrower name             | PAO owner_name               | `BorrowerName`            | CONFIRMED ✓ |
| Owner of Public Record    | PAO owner_name               | `OwnerName`               | CONFIRMED ✓ |
| File number               | PAO re_number                | `FileNumber`              | CONFIRMED ✓ |
| Legal description         | PAO legal_description        | `LegalDescription`        | CONFIRMED ✓ |
| Parcel / tax ID           | PAO re_number                | `AssessorsParcelNumber`   | CONFIRMED ✓ |
| Map reference             | PAO re_number                | `MapReference`            | CONFIRMED ✓ |
| Neighborhood name         | PAO subdivision_name         | `NeighborhoodName`        | CONFIRMED ✓ |
| Census Tract (v53)        | Census Geographies API       | `CensusTract`             | CONFIRMED ✓ |

### Objective checkboxes derivable without judgment (v53)

| Form field                | Rule used to set                   | Field ID                    | Status |
|---------------------------|------------------------------------|-----------------------------|--------|
| Occupant: Owner           | PAO mailing == site → Owner        | `OccupantOwnerCheckBox`     | CONFIRMED ✓ |
| Occupant: Tenant          | mailing ≠ site → Tenant (best guess) | `OccupantTenantCheckBox`  | CONFIRMED ✓ |
| Units: One                | PAO property_use_desc = SFR        | `UnitsCountOneCheckBox`     | CONFIRMED ✓ |
| Property Type: Detached   | Zillow home_type = SINGLE_FAMILY   | `PropertyTypeDetachedCheckBox` | CONFIRMED ✓ |
| Property Type: Attached   | Zillow home_type in TOWNHOUSE/CONDO/MULTI_FAMILY | `PropertyTypeAttachedCheckBox` | CONFIRMED ✓ |
| Property Type: Existing   | year built < current year          | `PropertyTypeExistingCheckBox` | CONFIRMED ✓ |
| Appraised Value Date (v53) | today's date                      | `AppraisedValueDate`        | CONFIRMED ✓ |

### Taxes (v52+ routing fixes the $177k assessment-vs-tax bug)

| Form field                | Data source                                  | Field ID              | Status |
|---------------------------|----------------------------------------------|-----------------------|--------|
| R.E. Taxes $              | **Zillow `tax_annual_amount`** (taxHistory)  | `RealEstateTaxAmount` | CONFIRMED ✓ |
| Tax Year                  | Zillow `tax_year`, else current year         | `RealEstateTaxYear`   | CONFIRMED ✓ |
| (PAO assessed/taxable)    | Rolled into `DataSources` audit note         | — no form field —     | — |

### Site

| Form field                | Data source                   | Field ID                  | Status |
|---------------------------|-------------------------------|---------------------------|--------|
| Zoning classification     | PAO land.zoning               | `SpecificZoningClassification` | CONFIRMED ✓ |
| Dimensions                | PAO total_area (+ Zillow lot) | `Dimensions`              | CONFIRMED ✓ |
| Area                      | PAO total_area (+ Zillow lot) | `Area`                    | CONFIRMED ✓ |

### FEMA flood (Zillow lat/lon or Census geocode → FEMA NFHL)

| Form field                     | Data source           | Field ID                                   | Status |
|--------------------------------|-----------------------|--------------------------------------------|--------|
| FEMA Flood Zone                | FEMA NFHL layer 28    | `NFIPFloodZoneIdentifier`                  | CONFIRMED ✓ |
| SFHA Yes (checkbox)            | FEMA NFHL             | `NFIPSpecialFloodHazardAreaYesCheckBox`    | CONFIRMED ✓ |
| SFHA No (checkbox)             | FEMA NFHL             | `NFIPSpecialFloodHazardAreaNoCheckBox`     | CONFIRMED ✓ |
| FEMA Map #                     | FEMA NFHL layer 3     | `NFIPMapNumber`                            | CONFIRMED ✓ |
| FEMA Map Panel Effective Date  | FEMA NFHL layer 3     | `NFIPMapPanelEffectiveDate`                | CONFIRMED ✓ |

### Improvements — Basics

| Form field                | Data source                   | Field ID                      | Status |
|---------------------------|-------------------------------|-------------------------------|--------|
| Year built                | PAO, else Zillow              | `YearBuiltDescription`        | CONFIRMED ✓ |
| Actual Age                | current year - year built     | `ActualAgeDescription`        | CONFIRMED ✓ |
| Effective Age             | **LEFT BLANK — appraiser**    | `EffectiveAge` (unused)       | — |
| Gross living area         | PAO heated_area, else Zillow  | `GrossLivingArea`             | CONFIRMED ✓ |
| Cost Approach GLA (v53)   | same as GLA above             | `CostApproachGrossLivingArea` | CONFIRMED ✓ |
| # of Stories              | PAO, else Zillow              | `StoriesCount`                | CONFIRMED ✓ |
| Design / Style            | PAO building_type, else Zillow | `DesignDescription`          | CONFIRMED ✓ |
| Room count bedrooms       | PAO, else Zillow              | `RoomCountBedrooms`           | CONFIRMED ✓ |
| Room count bathrooms      | PAO, else Zillow              | `RoomCountBathrooms`          | CONFIRMED ✓ |

### Improvements — Materials

| Form field                | Data source                   | Field ID              | Status |
|---------------------------|-------------------------------|-----------------------|--------|
| Exterior walls            | PAO exterior_wall             | `ExteriorWalls`       | CONFIRMED ✓ |
| Roof surface              | PAO, else Zillow roof_type    | `ExteriorRoofSurface` | CONFIRMED ✓ |
| Interior floors           | PAO, else Zillow flooring     | `InteriorFloors`      | CONFIRMED ✓ |
| Interior walls            | PAO interior_wall             | `InteriorWalls`       | CONFIRMED ✓ |

### Improvements — Heating/Cooling (checkboxes, not text)

PAO's raw heating code (e.g. "4 Forced-Ducted") is mapped through
`uad_mapping.map_heating_type()` to the UAD abbreviation (FWA) and the
corresponding checkbox is ticked.

| Form field                       | Field ID                             | Status |
|----------------------------------|--------------------------------------|--------|
| Heating — FWA                    | `HeatingTypeFWACheckBox`             | CONFIRMED ✓ |
| Heating — HWBB                   | `HeatingTypeHWBBCheckBox`            | CONFIRMED ✓ |
| Heating — Radiant                | `HeatingTypeRadiantCheckBox`         | CONFIRMED ✓ |
| Heating — Other checkbox (v53)   | `HeatingTypeOtherCheckBox`           | CONFIRMED ✓ |
| Heating — Other description (v53) | `HeatingTypeOtherDescription`       | CONFIRMED ✓ |
| Heating fuel                     | `HeatingFuel`                        | GUESS ⚠️ |
| Cooling — Central Air Yes        | `CoolingTypeCentralAirYesCheckBox`   | CONFIRMED ✓ |
| Cooling — Individual             | `CoolingTypeIndividualCheckBox`      | CONFIRMED ✓ |
| Cooling — Other                  | `CoolingTypeOtherCheckBox`           | CONFIRMED ✓ |
| Cooling — Other description      | `CoolingTypeOtherDescription`        | CONFIRMED ✓ |

### Improvements — Foundation (Zillow-only)

| Form field                   | Field ID                              | Status |
|------------------------------|---------------------------------------|--------|
| Concrete slab (checkbox)     | `FoundationConcreteSlabCheckBox`      | CONFIRMED ✓ |
| Crawl space (checkbox)       | `FoundationCrawlSpaceCheckBox`        | CONFIRMED ✓ |
| Full basement (checkbox)     | `FoundationFullBasementCheckBox`      | CONFIRMED ✓ |
| Partial basement (checkbox)  | `FoundationPartialBasementCheckBox`   | CONFIRMED ✓ |

### Appliances (Zillow-only)

| Form field                 | Field ID                             | Status |
|----------------------------|--------------------------------------|--------|
| Refrigerator (checkbox)    | `AppliancesRefrigeratorCheckBox`     | CONFIRMED ✓ |
| Range/Oven (checkbox)      | `AppliancesRangeOvenCheckBox`        | CONFIRMED ✓ |
| Dishwasher (checkbox)      | `AppliancesDishwasherCheckBox`       | CONFIRMED ✓ |
| Disposal (checkbox)        | `AppliancesDisposalCheckBox`         | CONFIRMED ✓ |
| Microwave (checkbox)       | `AppliancesMicrowaveCheckBox`        | CONFIRMED ✓ |
| Washer/Dryer (checkbox)    | `AppliancesWasherDryerCheckBox`      | CONFIRMED ✓ |

### Amenities (Zillow-only — note "Amenities" plural)

| Form field                 | Field ID                             | Status |
|----------------------------|--------------------------------------|--------|
| Fireplace count            | `AmenitiesFireplaceCount`            | CONFIRMED ✓ |
| Fireplace (checkbox)       | `AmenitiesFireplaceCheckBox`         | CONFIRMED ✓ |
| Patio/Deck (checkbox)      | `AmenitiesPatioDeckCheckBox`         | CONFIRMED ✓ |
| Pool (checkbox)            | `AmenitiesPoolCheckBox`              | CONFIRMED ✓ |
| Fence — Yes (checkbox)     | `AmenitiesFenceYesCheckBox`          | CONFIRMED ✓ |
| Fence description (v53)    | `AmenitiesFenceDescription`          | CONFIRMED ✓ |
| Porch (checkbox)           | `AmenitiesPorchCheckBox`             | CONFIRMED ✓ |
| Woodstove (checkbox)       | `AmenitiesWoodstoveCheckBox`         | CONFIRMED ✓ |

### Car Storage (Zillow-only — grouped checkbox + count pattern)

The "None" checkbox auto-ticks only when garage, carport, AND driveway
are all empty.

| Form field                 | Field ID                             | Status |
|----------------------------|--------------------------------------|--------|
| None (checkbox)            | `CarStorageNoneCheckBox`             | CONFIRMED ✓ |
| Driveway (checkbox)        | `CarStorageDrivewayCheckBox`         | CONFIRMED ✓ |
| Driveway # of Cars         | `CarStorageDrivewayCarsCount`        | CONFIRMED ✓ |
| Driveway Surface           | `CarStorageDrivewaySurface`          | CONFIRMED ✓ |
| Garage (checkbox)          | `CarStorageGarageCheckBox`           | CONFIRMED ✓ |
| Garage # of Cars           | `CarStorageGarageCarsCount`          | CONFIRMED ✓ |
| Carport (checkbox)         | `CarStorageCarportCheckBox`          | CONFIRMED ✓ |
| Carport # of Cars          | `CarStorageCarportCarsCount`         | CONFIRMED ✓ |
| Attached (checkbox)        | `CarStorageAttachedCheckBox`         | CONFIRMED ✓ |
| Detached (checkbox)        | `CarStorageDetachedCheckBox`         | CONFIRMED ✓ |
| Built-in (checkbox)        | `CarStorageBuiltInCheckBox`          | CONFIRMED ✓ |

### Current Prior Listing (prior 12 months) — from Zillow price history

| Form field                 | Field ID                             | Status |
|----------------------------|--------------------------------------|--------|
| Offered Yes (checkbox)     | `CurrentPriorListingYesCheckBox`     | CONFIRMED ✓ |
| Offered No (checkbox)      | `CurrentPriorListingNoCheckBox`      | CONFIRMED ✓ |
| Data sources (note)        | `CurrentPriorListingDataSources`     | CONFIRMED ✓ |

**Note:** There is NO separate "offering price" or "offering date" field on
the 1004 — that information is rolled into the `CurrentPriorListingDataSources`
text field along with current listing status / list price / days on market.

### Prior Sale/Transfer

| Form field                 | Data source                  | Field ID                             | Status |
|----------------------------|------------------------------|--------------------------------------|--------|
| Prior sale date            | PAO, else Zillow last_sold   | `TransferDate`                       | CONFIRMED ✓ |
| Prior sale price           | PAO, else Zillow last_sold   | `TransferPriceAmount`                | CONFIRMED ✓ |
| Transfers within 3 yrs: Yes (v53) | PAO sales_history dates | `TransfersWithin3YearsYesCheckBox`  | CONFIRMED ✓ |
| Transfers within 3 yrs: No  (v53) | PAO sales_history dates | `TransfersWithin3YearsNoCheckBox`   | CONFIRMED ✓ |

### Income Approach

| Form field                 | Data source           | Field ID                            | Status |
|----------------------------|-----------------------|-------------------------------------|--------|
| Estimated Monthly Market Rent | Zillow rent_zestimate | `EstimatedMonthlyMarketRentAmount` | CONFIRMED ✓ |

### Audit trail

| Form field                 | Data source                      | Field ID      | Status |
|----------------------------|----------------------------------|---------------|--------|
| Data sources               | Zestimate + rent + tax + flood + PAO assessed/taxable + URL | `DataSources` | CONFIRMED ✓ |

---

## Deliberately BLANK — appraiser judgment

The generator deliberately does NOT populate these fields. They require
professional judgment based on physical inspection and comp research and
must be filled by the appraiser:

- `EffectiveAge` — the Field ID exists and matches what I guessed, but
  remains unpopulated. Previously was auto-set equal to ActualAge; that
  was the "98=98" bug we fixed. Effective age requires observed-condition
  judgment.
- `QualityOfConstructionRating` (Q1–Q6 UAD codes)
- `ConditionRating` (C1–C6 UAD codes)
- `ViewRating` / `ViewType`
- `LocationRating`
- `FunctionalUtility`
- `HighestAndBestUse`
- `ZoningCompliance` (Legal / Legal-Nonconforming / etc.)
- All comparable-sale adjustments
- All neighborhood description / market conditions narratives
- Reconciliation and final value opinion

---

## Correcting a wrong Field ID

Open `duval_pao/rpti_export.py`. Find the line with the wrong field ID, e.g.:

```python
_tf(fields, "HeatingFuel", heating_fuel)   # GUESS
```

Replace `"HeatingFuel"` with the correct Field ID from the Field Details
Pane, then rebuild the exe (`INSTALL_AND_BUILD.bat`). For checkbox fields:

```python
_cb(fields, "CarStorageGarageCheckBox", has_garage)
```

---

## Form ID

Current generator: `FNMA-1004-0911` (Uniform Residential Appraisal Report,
March 2005). If your reports use a different form, click any field in that
form, check the **Form ID** at the top of Field Details Pane, and update
`form.set("Id", "FNMA-1004-0911")` in `rpti_export.py`.

---

## Questions?

Contact SFREP support: 800-644-4051 or visit support.sfrep.com
API documentation: api.sfrep.com
