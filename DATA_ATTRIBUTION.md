# Data attribution

PriceCatcher transactional records, Item Lookup and Premise Lookup are provided by the Ministry of Domestic Trade and Department of Statistics Malaysia via Malaysia's official open data portal. All three catalogue pages specify Creative Commons Attribution 4.0 International (CC BY 4.0), checked 2026-11-29.

- https://data.gov.my/data-catalogue/pricecatcher
- https://data.gov.my/data-catalogue/lookup_item
- https://data.gov.my/data-catalogue/lookup_premise
- https://creativecommons.org/licenses/by/4.0/

The four source Parquet files under `data/raw/` are unmodified frozen copies, identified by SHA-256. Source URLs and snapshot provenance are recorded in `outputs/discovery/source_manifest.json`, `outputs/foundation/build_report.json` and `outputs/transfer_validation/transfer_report.json`. The October raw price dates are 2026-10-10 to 2026-10-31; the November raw price dates are 2026-11-01 to 2026-11-28. Derived tables, analytical CSVs, dashboards, provisional banner classifications and reports contain transformations and interpretations by this portfolio project: validation, quarantine, joins, selection, aggregation, comparison and historical replay. Attribution applies to underlying government data in those outputs too.

The project is independent and does not imply government or retailer endorsement. CC BY 4.0 applies to the source data, not automatically to project code or third-party Power BI assets. No separate software license has been selected. PriceCatcher observations are not representative CPI data; no price, ownership, SKU or margin claims beyond the stated pilot evidence are warranted.
