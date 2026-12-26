# NorthStar AI-Powered Data Pipeline Recovery & Reliability Platform

Incident console that detects six pipeline incidents, calculates business impact, explains causes,
plans safe recovery, simulates approved recoveries and verifies the results.

## Run in VS Code
Needs Python 3.10+. Unzip, then **File > Open Folder > northstar_reliability**, then **Terminal > New Terminal**.

Windows (PowerShell):

    py -m venv .venv
    .venv\Scripts\python -m pip install -r requirements.txt
    .venv\Scripts\python -m streamlit run app.py

Ubuntu / WSL / macOS:

    python3 -m venv .venv
    .venv/bin/python -m pip install -r requirements.txt
    .venv/bin/python -m streamlit run app.py

The browser opens at http://localhost:8501.

Other commands (use the same `.venv` python as above):

    python -m pytest -v          # acceptance tests
    python excel_report.py       # writes reports/NorthStar_Incident_Report.xlsx
    python generate_data.py      # recreate synthetic data

**Live AI (optional):** copy `.env.example` to `.env`, fill the three values, restart. Never commit `.env`.

## Architecture
```mermaid
flowchart LR
  A[CSV / JSON inputs - read only] --> B[loader.py]
  B --> C[checks.py + rules.py<br/>deterministic]
  C --> D[ai_assistant.py<br/>explain only + JSON contract]
  C --> E[planner.py]
  E --> F{Human approval}
  F --> G[recovery.py<br/>writes data/recovery only]
  G --> H[Verify with same checks]
  C --> I[Streamlit console / Excel]
  D --> I
  H --> I
  G --> J[Audit log]
```

## Incidents
| ID | Run | Detection rule | Recovery simulation |
|---|---|---|---|
| INC-01 Partial load | RUN-101 | FAILED and 0 < loaded < source | Restart from staging |
| INC-02 Duplicate batch | RUN-102 | Repeated (source_system, order_id) | Deduplicate staging |
| INC-03 Payment mismatch | RUN-103 | Missing / mismatched / duplicate / orphan payments | Quarantine duplicates (partial fix) |
| INC-04 Schema drift | RUN-104 | Columns/types differ from contract | Map and cast in staging |
| INC-05 Late data | RUN-105 | Event time <= watermark, not in target | Backfill temporary target |
| INC-06 Quality breach | RUN-106 | Bad-row rate above threshold | Quarantine invalid rows |

RUN-107 has too little evidence and is reported as **Needs investigation** on purpose. RUN-100 is a healthy control.

## Advanced requirements
Present these three: **A1 Idempotent processing** (batch registry + business key), **A5 Approval gate + audit trail**,
**A7 Drift detection**. Also implemented: A2 dependencies, A3 watermark backfill, A4 AI JSON contract,
A6 prioritisation, A8 effectiveness scorecard.

## Definitions
- Order value = quantity x unit_price x (1 - discount). Discount is a fraction.
- Variance = successful payments total - order total.
- Priority score = severity (10-40) + 20 x min(records/200, 1) + 25 x value/highest value + 15 x criticality/5.
- Value at risk is per incident; incidents use different synthetic batches except INC-01 and INC-03.

## Why INC-03 stays "partially resolved"
Removing duplicate payments makes the variance look larger (-34,712.80 to -50,296.60), because duplicates
were hiding part of the shortfall. Missing and mismatched payments need Finance, not an automatic fix.

## Data scale
500 orders, about 500 payments, plus separate incident batches (80-300 rows), inventory of 40 products.

## Known limitations
- Synthetic data and local files only; no real database or scheduler.
- Fallback mode uses prepared explanation text; it is not model output.
- The AI contract checks structure and evidence IDs, not whether every sentence is correct.
- `price` -> `unit_price` mapping comes from config; a rename that is not listed shows as added + removed.
- Approver name is typed, not authenticated. Single-user demo; no file locking.
- Recoveries do not change raw data, so incidents stay listed; recovery status is shown next to them.
