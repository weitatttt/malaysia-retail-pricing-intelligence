# Phase 8 — Offline reproducibility automation

## November transfer findings (29 November 2026)
- November snapshot: 1,678,123 source observations, 1,651,798 retained, 26,325 quarantined. All technical reconciliation and synthetic checks passed.
- Frozen comparison window 7–28 November (22 calendar days; 20 pilot observed dates). 2,010/2,880 primary pilot targets eligible (69.79% overall); 2,010/2,013 mapped (99.85%). All 17 reviewed outlet codes and nine product codes present.
- Final day: 24 pricing investigations (13 premiums and 11 discounts), 13 verification cases. 2,754 independent queue membership and 2,754 prefix-invariance checks.
- Three-day follow-up, fully evaluable occurrences only: October gate-pass 65/86 (75.58%), gate-fail 28/54 (51.85%); November gate-pass 112/142 (78.87%), gate-fail 28/75 (37.33%). Descriptive differences +23.73 and +41.54 percentage points respectively. No threshold tuning. Different follow-up availability and repeated/overlapping cases prevent independent accuracy or causal claims. November is a partial retrospective transfer, not prospective testing.
- See `outputs/transfer_validation/transfer_report.json` and `docs/PHASE_07_TRANSFER_VALIDATION.md`.

## Purpose and operating procedure
Rebuild the reviewed October data foundation, exercise its verified reuse path, then run benchmark, investigations, historical replay and dashboard export. Re-execute November transfer using the exact downloaded November bytes, rather than retrieving a mutable source again. This is offline reproducibility automation, not a live scheduler.

From the project root using the existing virtual environment:
```
.\.venv\Scripts\python.exe scripts\run_reproducibility.py
```

The runner checks pinned baseline report hashes, the source files, configuration, scripts and exported output hashes. It copies only frozen inputs into a fresh temporary workspace outside the project. It does not copy curated tables or analytical outputs. Seven subprocess stages run in order, failing closed on any nonzero exit. The frozen November source substitution is confined to the acquisition function in that subprocess; the reviewed transfer implementation is unchanged.

Acceptance criteria:
- Original DuckDB version and pinned inputs match.
- New build and verified reuse share a manifest and snapshot identity.
- All five curated Parquet tables match exact row multisets using SQL EXCEPT ALL in both directions.
- Core report metrics, decisions and sensitivity match (JSON float tolerance 1e-10).
- All twenty analytical CSVs match header order and exact row multisets, including duplicates. CSV byte identity is separately recorded; row order does not determine acceptance.
- Generated HTML checksum verified, byte equality reported separately. Native Power BI is not rebuilt or modified.
- The published report records steps, timings, comparisons and any error. Per-run logs under `outputs/automation/runs/` remain available. Temporary workspace is removed where possible.

On success or failure, upload `outputs/automation/automation_report.json`. Do not overwrite baseline files to force a pass. If a pinned report changed, inspect the error and reconcile the source revision explicitly.

## Remaining scope
Local execution against the complete dataset is pending. Synthetic helper fixtures and Python syntax pass. Full DuckDB execution not available in the authoring environment. Source acquisition is intentionally excluded from offline replay; provenance starts at the saved discovery inputs. No production scheduler, remote CI, general multi-month pipeline, or automated Power BI validation is claimed. GitHub publication and a portable demo are next.
