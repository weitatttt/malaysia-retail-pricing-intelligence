# Phase 2 — Versioned analytical foundation (first slice)

## Decision and evidence
October 2026 banner feasibility: 12 supported outlets, 8 distinct banner IDs across two recorded district labels, not certified owners. With 9 specified-category candidates, 2,017 of 2,879 all-target observations (70.059%) and 2,017 of 2,021 mapped targets (99.8021%) have at least three other supported banners. 107 outlet-item series have at least five eligible dates. These are coverage measures, not price discrepancies or outcomes. Including secondary evidence yields 2,363 of 2,879 (82.0771%) but is a sensitivity scenario only. Source: `outputs/discovery/banner_feasibility.json`; fixture and reconciliation passed, 101 independent sampled checks per mapping scenario.

Proceed with a historical, specified-category pilot in Petaling and Petaling Jaya supermarkets. Use supported affiliations for primary analysis; unknowns excluded from primary benchmarks, retained in coverage denominators. Distinct banner is a proxy, not independent legal ownership. Current metadata is not verified for historical dates; physical equivalence, promotions, freshness and quality cannot be established by item code alone. No pricing recommendations or live claims. Keep October as historical replay until new sources and identity review are verified.

## Engineering objective
Persist the already tested quality contract as a reusable monthly analytical snapshot rather than rebuilding temporary tables for each analytical feature. DuckDB writes Parquet with ZSTD compression; see https://duckdb.org/docs/stable/data/parquet/overview and https://duckdb.org/docs/current/sql/statements/copy. A database server is not needed for this slice.

`data/curated/<month>/<snapshot-id>/` contains:
- `fact_price.parquet`: one retained observation per date/premise/item, price (source double), original multiplicity.
- `dim_item.parquet`: unique retained item codes with source descriptions and units.
- `dim_premise.parquet`: unique retained premises with source geography and format, not verified banner mapping.
- `dim_date.parquet`: all calendar dates including missing dates; flag whether any retained observations exist in the national snapshot, not outlet-level availability.
- `quarantine.parquet`: exact rejected observation groups and source multiplicities, reason and lookup statuses. Raw inputs remain unchanged.
- `snapshot_manifest.json`: input and output hashes, code versions, schema, counts, validation, build timing and source lineage. Join only within a single snapshot unless historical mapping is explicitly designed.

Snapshot ID depends on month, all three source hashes, both transformation script hashes and DuckDB version. Changed price or lookup bytes create a new snapshot; unchanged input verifies source and output hashes and reuses the previous validated snapshot. The original manifest is preserved in lineage. The output manifest is not a cryptographically signed security control. Staging and rename keep partial outputs out of the final namespace for a single local writer. Interrupted runs can leave staging directories; these are never treated as completed snapshots. A corrupt published snapshot fails closed; investigate before rebuilding. No automatic deletion of older versions.

## Acceptance criteria
1. Synthetic fixture: 8 input rows; 2 retained keys, 1 duplicate removed, 5 quarantined rows; calendar 31 days with two observed dates.
2. Match reviewed source/disposition counts (1,359,706 source, 1,339,908 retained, 19,798 quarantined, 0 duplicates) for the exact discovery manifest.
3. Every exported table matches source query schema and multiset both ways (EXCEPT ALL). Fact keys and dimension keys unique. Star join reconstructs the retained dataset; raw observation multiplicities reconstruct exactly from fact plus quarantine.
4. Execute twice: build report and reuse report must name the same snapshot ID and manifest hash. Second invocation rechecks source and output hashes. Record elapsed time; no speed claims until measured. First build includes fixture and validation; reuse includes fixture and source verification.
5. Do not build pricing engine until this gate passes. Subsequent analytical slice: per-banner median of same-day other-outlet prices, then median across distinct external banners, at least three supported external banners as provisional floor, explicit suppression reasons and peer evidence. Compare outlet-weighted benchmark as sensitivity, later validate thresholds and persistent gap rules on separate time periods. No need to demand five outlets for initial floor; sensitivity can test it.

## Scope not yet delivered
Multi-month ingestion/backfill orchestration, source refresh scheduling, historical metadata validity, concurrent writers, remote state persistence for GitHub Actions, performance profiling (peak memory), independent business outcome labels, dashboard, AI. `--manifest` supports processing another saved monthly manifest individually; multi-month operation is not yet tested. No changes to discovery scripts or raw files. Generated data remain ignored by Git. Full DuckDB execution is pending local run; authoring environment syntax-checked only.
