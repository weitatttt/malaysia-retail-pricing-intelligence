# Native Power BI report

The source template contains the repaired and layout-adjusted four-page report. For portability, its seven CSV paths have been replaced by a placeholder. Do not open the template directly.

On Windows, from the cloned repository:

```powershell
.\.venv\Scripts\python.exe scripts\prepare_portable_powerbi.py
Invoke-Item .\outputs\powerbi_portable\PriceCatcher.pbip
```

Open Power BI Desktop, refresh and accept data-source permissions if required. This creates a local copy without modifying the template or baseline data. All seven data tables use the included dashboard CSVs. The relocated version must be runtime-verified in Desktop. The original local report was tested separately.

Acceptance: page 1 totals 153, 26, 11, 15, 15, 112; page 2 case 183:1564 shows RM5.99, RM9.80, −38.9%, −RM3.81 and a populated price history; page 3 select the same case and date (2026-10-31), check five external banners and five outlet observations; page 4 shows 65/86 and 28/54. No live data.
