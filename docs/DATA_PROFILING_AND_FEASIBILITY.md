# Data profiling and feasibility report
**Snapshot:** October 2026 | **Review:** 26 November 2026 | **Gate:** Conditional pass for an outlet-level prototype; verified external-chain investigations not yet approved.

## Executive decision
Use a supermarket-first Pricing Investigation Centre, initially at outlet level. Same-day exact-item matching has sufficient observed peer coverage to justify a prototype. Do not relax geography or outlet type just to increase the number of comparisons. Do not call outlet peers independent competitors until identities have been verified. Pilot product and chain verification before releasing external-competitor claims.

## Source quality and coverage
Inputs: official PriceCatcher monthly Parquet and item/premise lookup snapshots. Source URLs, dates, hashes and schemas are in `outputs/discovery/source_manifest.json` and both profiling outputs. Price surveillance is not a representative inflation or sales dataset.

| Measure | Observed |
|---|---:|
| Raw price records / bytes | 1,359,706 / 1,811,777 |
| Item lookup records / bytes | 797 / 16,977 |
| Premise lookup records / bytes | 3,932 / 142,455 |
| Retained observations | 1,339,908 (98.54%) |
| Quarantined | 19,798 (1.45605%) |
| Exact duplicate extras / conflicting keys | 0 / 0 |
| Missing raw field values / nonpositive or nonfinite prices | 0 / 0 |
| Unmatched item codes / premise codes | 14 / 0 |
| Retained items / premises | 325 / 2,141 |
| State labels / state-district markets / outlet types | 16 / 165 / 5 |
| Observed dates | 10–31 October; 22 of 31 calendar days |

All excluded records lack item lookup matches. Preserve them for reprocessing against verified future metadata; do not infer that their prices are corrupt. The item lookup was last modified 9 September, and premise lookup 2 November. No historical effective dates are available, so metadata accuracy at observation time is unverified. Missing 1–9 October is an unexplained source gap. Exact key uniqueness holds only for this snapshot. The distinct state/district labels are recorded source labels, not independently verified market boundaries.

## Same-day peer feasibility
Denominator: every retained outlet-item-day observation (1,339,908), including those without peers. Match exact item code, date, trimmed state and district, and trimmed premise type. Exclude the target outlet. One observation per outlet/item/day prevents repeat surveys weighting a daily benchmark. These are eligibility counts, not price gaps or commercial opportunities.

| Other outlets required | Eligible observations | Coverage |
|---|---:|---:|
| At least 2 | 944,154 | 70.46% |
| At least 3 | 762,546 | 56.91% |
| At least 5 | 478,901 | 35.74% |
| No peers | 191,890 | 14.32% |

### By outlet format
| Format | Target rows | ≥3 peers | ≥5 peers |
|---|---:|---:|---:|
| Hypermarket | 167,648 | 56,619 (33.77%) | 26,458 (15.78%) |
| Kedai Runcit | 53,636 | 21,637 (40.34%) | 12,978 (24.20%) |
| Pasar Basah | 250,578 | 86,645 (34.58%) | 43,128 (17.21%) |
| Pasar Mini | 143,387 | 81,181 (56.62%) | 53,906 (37.59%) |
| Pasar Raya / Supermarket | 724,659 | 516,464 (71.27%) | 342,431 (47.25%) |

Supermarkets offer the strongest coverage of the five formats and 516,464 of 762,546 observations with at least three other outlets. Across all formats, 111 of 165 markets have at least one observation with ≥3 peers; 81 have one with ≥5 peers. These counts do not establish comprehensive coverage within those markets. Johor Bahru reaches 95.95% at ≥3 across formats; Petaling reaches 91.35%. Petaling and Petaling Jaya are separate source labels, not merged. Within supermarkets, Petaling has 8 observed outlets and 94.72% coverage at ≥3; Petaling Jaya has 9 and 93.53%. Choose these as candidate local audit markets, not yet as verified commercial markets.

Different-normalized-name exclusion did not change overall ≥3 coverage in this snapshot. This is not proof of independent chain ownership; branch labels and spelling variants may mask affiliation. Same item code does not prove physical equivalence: item names such as MILO recur across codes and units. Use exact code plus manual product-specification review in the pilot.

## Repeat comparability and panel composition
235,830 outlet-item pairs; 135,840 have exactly 3 observed days. Median is 3 days. 
| Minimum peers | Pairs with ≥3 eligible days | Pairs with ≥7 eligible days | Pairs with ≥14 eligible days |
|---|---:|---:|---:|
| 2 | 125,967 | 30,460 | 27,543 |
| 3 | 101,085 | 24,694 | 22,149 |
| 5 | 62,655 | 15,508 | 13,872 |

Repeat eligibility is not evidence of persistent price differences. Report actual comparable observation days and dates, not uninterrupted calendar-day persistence. At ≥3 peers, only 24,694 pairs have ≥7 eligible days. Do not require 7 days of all products or forward-fill missing prices.

Median outlet-item panel Jaccard overlap is 0.89733 across 21 observed consecutive-day comparisons (min 0.161874) and 0.848416 across 15 observed seven-day-lag comparisons (min 0.66738). Monday observation totals exceed 195,000 on 12, 19 and 26 October versus around 39–40k on many other days. Survey cadence and composition vary; causes and selection probabilities are unknown. Avoid pooled raw averages across dates and market representativeness claims.

## Feature scope and next gate
| Feature | Decision |
|---|---|
| Same-day outlet-level benchmark | Feasible as a prototype; candidate median of other outlets, ≥3 peers baseline and ≥5 sensitivity, not final statistical assurance. |
| External-chain benchmark | Constrained; verified chain mapping needed, exclude entire target chain and unknown affiliations from certified external comparisons. |
| Investigation priority | Constrained; no price-gap distribution measured yet. Separate evidence coverage from priority and test thresholds. |
| Persistence | Constrained; repeat eligibility demonstrated; actual gap persistence and peer membership stability need testing. |
| Prior-only 3/7-day windows | Deferred; same-day coverage sufficient to begin, freshness tradeoff not evaluated. |
| Anomaly detection | Conditional; distinguish input errors from market movements; not yet tested. |
| Essential basket | Deferred; completeness and quantities not yet assessed. |
| Forecasting | Deferred; this 22-day snapshot and irregular cadence do not establish adequate series. |
| Actual price recommendations, revenue or margin gains | Unsupported without costs, volumes and demand evidence. |

Next: export a bounded audit table of observed supermarket premises and exact product codes for candidate markets; verify chain affiliations and product specifications using traceable sources. Then evaluate external-chain coverage and prototype the benchmark with synthetic median/self-exclusion tests and independent reconciliation. Unknown affiliations must stay unknown. Do not merge districts or infer competitor independence from differing names. Additional months are required for time-based robustness/backtesting before any claim of operational reliability. The present snapshot is historical, not a live alert feed.

## Validation and reproducibility
- `scripts/download_sources.py` → source manifest.
- `scripts/profile_data_quality.py` → `outputs/discovery/data_quality_profile.json`: synthetic fixture passed; independent source reconciliation and lookup cardinality passed. Runtime 16.123 s.
- `scripts/profile_market_feasibility.py` → `outputs/discovery/market_feasibility.json`: 10-row hand-labelled fixture passed; 120 deterministic stratified real targets cross-checked with direct filtering and distinct Python sets; reconciliation passed. Runtime 29.417 s including tests. These checks validate counts for the tested rules, not business outcomes.
- Review confirmed the uploaded quality JSON and the two local profiling scripts' SHA-256 digests agree with the feasibility output. Raw data and actual SQL executions were not independently rerun in the review environment. Runtime measured locally on Python 3.13.14 / DuckDB 1.5.6, 2 threads, 1 GB configured DuckDB memory limit; peak memory not measured. No comparative speed or cost claim.
- Reproduce in VS Code PowerShell from repository root using the existing environment:
  ` .\.venv\Scripts\python.exe scripts\profile_data_quality.py `, then
  ` .\.venv\Scripts\python.exe scripts\profile_market_feasibility.py `.
  Preserve exact snapshots and script versions. See the JSON outputs for per-item, market, format, date, panel and quarantine evidence.

**Gate result:** discovery review completed for initial outlet-level feasibility, with chain/product audit and longer history explicitly outstanding. No final threshold, validated commercial opportunity, production architecture or business effectiveness has been established.
