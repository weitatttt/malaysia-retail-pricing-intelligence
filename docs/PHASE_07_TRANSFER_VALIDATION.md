# Phase 7 — Cross-month transfer validation

## Design freeze (29 November 2026)
October is the development snapshot. The separate November snapshot is available but the month is not complete. Fix the evaluation window to 7–28 November inclusive, matching the 22-calendar-day October 10–31 development span. Apply the original 14-day lookback and three-day follow-up (nine origins, six with full calendar follow-up). Keep the original October thresholds, exact item codes, district/format matching, two banner scenarios, and original lookup files. No threshold changes based on November results. This is retrospective transfer, not prospective testing: rules and identity review were created during November.

Source: https://data.gov.my/data-catalogue/pricecatcher (KPDN/DOSM, CC BY 4.0). Preserve downloaded source by SHA-256; later source revisions may differ. Check schemas, apply the existing quality/reconciliation module, use the existing SQL and independent Python benchmark checks, run the existing replay and independent membership checks. Known lookup outlets not included in the identity map remain unmapped. Unmatched lookup codes are quarantined, not treated as new competitors.

Report both cohorts' evaluable counts and persistence rates, all excluded outcomes, coverage, workload and missing dates. No minimum performance claim or arbitrary passing target. Negative or inconclusive transfer results must be published too; technical checks passing is not analytical success. Same frozen lookup and banner mappings do not establish historical identity or physical SKU equivalence. Overlapping windows make these descriptive rates, not independent accuracy estimates or causal impact. No price changes advised.

Outputs under `outputs/transfer_validation/`; October outputs and the working Power BI project are unchanged. Run `scripts/validate_november_transfer.py` and review `transfer_report.json` before any changes to the dashboard or rules.
