# PriceCatcher | Malaysia Retail Pricing Intelligence

A reproducible retail pricing decision-support pilot using Malaysian government price-surveillance data. It helps a pricing analyst decide which outlet–product price discrepancies warrant investigation, why, and what evidence supports them. It does not recommend automatic price changes.

![Case history in Power BI](screenshots/case-history.png)

## Results at a glance

| Metric | October pilot | November transfer |
|---|---:|---:|
| Nationwide raw observations | 1,359,706 | 1,678,123 |
| Retained observations | 1,339,908 | 1,651,798 |
| Quarantined observations | 19,798 | 26,325 |
| Eligible pilot observations | 2,017 | 2,010 |
| Coverage among mapped pilot observations | 99.80% | 99.85% |
| Final pricing investigation queue | 26 | 24 |
| Verification queue | 15 | 13 |
| Subsequent gap persistence, gate passed | 65/86 (75.58%) | 112/142 (78.87%) |
| Subsequent gap persistence, gate failed | 28/54 (51.85%) | 28/75 (37.33%) |

The pipeline processed **3,037,829 nationwide source observations** across two snapshots. The decision-support pilot is narrower: 17 observed outlets in two recorded districts, nine specified product categories, and 12 outlets with supported (provisional) banner identities. October data covers October 10–31; November is a partial snapshot through November 28, with a matched November 7–28 pilot window.

The persistence comparison is descriptive: repeated pairs and overlapping windows are dependent, and censored, extreme or insufficient-evidence follow-ups are excluded from the rate. These figures are not prediction accuracy, causal impact or evidence of profit improvement.

## How it works

```mermaid
flowchart TD
    A[Frozen PriceCatcher Parquet snapshots] --> B[DuckDB validation and quarantine]
    B --> C[Versioned fact and dimension Parquet tables]
    C --> D[Same-day external-banner median benchmark]
    D --> E[Rule-based investigation and verification queues]
    E --> F[Historical replay and cross-month transfer]
    E --> G[Browser dashboard and Power BI evidence pages]
    F --> G
```

The benchmark matches exact item code, date, recorded state/district and outlet format. It excludes unknown affiliations and the target banner, takes a median within each external banner, then a median across banners. At least three external banners are required. The primary investigation rules use a 14-calendar-day window, at least five eligible dates, 80% comparable observation coverage, a 10% and RM0.50 materiality threshold, 70% same-direction persistence and a maximum observation age of two days. Extreme gaps (at least 50%) route to verification. Evidence support is not a probability of correctness.

**Example (October 31, 2026):** imported garlic, 1kg, case `183:1564` had an observed price of RM5.99 against a RM9.80 external-banner benchmark (−38.88%), supported by five banners and 12/12 eligible days with a material same-direction gap. The recommended next step is to verify promotions, grade, unit and internal margin data, not to raise prices automatically.

![Historical replay and sensitivity in Power BI](screenshots/validation.png)

## Explore the project

- [Interactive browser report](outputs/dashboard/investigation_centre.html): download or clone and open locally in a browser (GitHub may show the HTML source rather than render it).
- [Investigation report](outputs/investigations/investigation_report.json) and [pricing queue](outputs/investigations/pricing_queue.csv).
- [Cross-month validation](outputs/transfer_validation/transfer_report.json).
- [Offline reproducibility evidence](evidence/automation_report.json).
- [Power BI template instructions](powerbi/README.md).
- [Data attribution and caveats](DATA_ATTRIBUTION.md).

## Reproduce the frozen results

Python 3.13 and DuckDB 1.5.6 were used on Windows. From a cloned repository in PowerShell:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts\run_reproducibility.py
```

No source download is necessary for this frozen replay. The included raw files retain their original hashes; the baseline reports and tables are retained so the replay can independently rebuild and compare them in a temporary workspace. A measured local run completed seven stages in 127.893 seconds: five Parquet tables matched exactly as row multisets, all twenty analytical CSVs were byte-identical, and the browser HTML was byte-identical. This is one measured local run, not a speed benchmark or remote CI result. Do not rerun individual builders over the frozen baselines; use the isolated runner. Its new report is written to `outputs/automation/`.

## Project limitations

- The source is price surveillance, not a representative measure of inflation or demand. National processing coverage is not national decision-support coverage.
- Retail banner affiliation is provisional, not verified historical legal ownership; the recorded district is not a verified trade area; physical SKU equivalence is unverified.
- Missing prices are not imputed. November data and lookups are frozen revisions, not a live service.
- Thresholds are trial operating rules; the November transfer used unchanged rules retrospectively, not a prospectively preregistered test.
- Costs, sales volumes, promotions and margins are unavailable; no commercial outcomes are measured.
- The Power BI template is a separately packaged, path-neutral version of the dashboard; its relocated refresh requires Power BI Desktop. No remote CI or scheduled production data refresh is claimed.

Data credit: Ministry of Domestic Trade and Department of Statistics Malaysia, via data.gov.my (CC BY 4.0). See the attribution file for source links and modifications.
