# Screenshot guide
Windows: **Win + Shift + S**. Save all images in a folder named `screenshots`.
Start with page 3 > **Reset simulations**, and take the "before" shots first.

| # | Where | What to do | What must be visible | File name |
|---|---|---|---|---|
| 1 | VS Code | Open the project | Folder tree and terminal running Streamlit | 01_vscode_run.png |
| 2 | Page 1 | Open dashboard | Counters and ranked incident table | 02_dashboard.png |
| 3 | Page 1 | Scroll down | Priority chart and "Why INC-01 ranks first" | 03_priority.png |
| 4 | Page 1 | Scroll down | Consolidated run view | 04_run_view.png |
| 5 | Page 2 | Select INC-01 to INC-06 one by one (6 shots) | Rule, severity, impact, evidence | 05a-05f_incident.png |
| 6 | Page 2 | Click **Generate diagnosis** | Mode label and JSON output | 06_ai_diagnosis.png |
| 7 | Page 2 | Turn **AI assistant enabled** off, generate again | FALLBACK / DEMO MODE (AI switched off) | 07_ai_off.png |
| 8 | Page 2 | Scroll to Policy gate demo | DELETE proposal REJECTED | 08_rejected.png |
| 9 | Page 3 | Select INC-01, before running | Restart point, plan, approval gate (button disabled) | 09_approval.png |
| 10 | Page 3 | Enter name, tick box, run | Before/after, RESOLVED | 10_inc01_after.png |
| 11 | Page 3 | Repeat for INC-02 | Duplicates 150 -> 0 | 11_inc02_after.png |
| 12 | Page 3 | Repeat for INC-03 | PARTIALLY RESOLVED | 12_inc03_after.png |
| 13 | Page 3 | Repeat for INC-04, 05, 06 (3 shots) | Before/after | 13a-13c_after.png |
| 14 | Page 3 | Click **Load BATCH-102, then replay it** | LOADED then SKIPPED, 150 rows | 14_idempotent.png |
| 15 | Page 4 | Click **Run all tests** | 9 / 9 passed (2 shots if needed) | 15_acceptance.png |
| 16 | Terminal | Open a second terminal, run `python -m pytest -v` with the .venv python | All passed | 16_pytest.png |
| 17 | Page 5 | Scroll audit trail | Approver, action, time, before/after | 17_audit.png |
| 18 | Excel | Page 5 > Prepare > Download, open it | Dashboard sheet with chart | 18_excel_dashboard.png |
| 19 | Excel | Open other tabs | Reconciliation, Verification, Acceptance_Tests | 19a-19c_excel.png |

Download the Excel **after** running the recoveries, so Verification and Audit_Trail are filled.
