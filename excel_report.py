"""Build reports/NorthStar_Incident_Report.xlsx.   Run:  python excel_report.py"""
import io
import json

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill

from src import checks, recovery
from src.acceptance import run_all
from src.loader import ROOT, config, read, run_view
from src.planner import FIELDS, plan
from src.rules import detect

HEAD = PatternFill("solid", fgColor="1F4E78")
COLOURS = {"Critical": "F4A6A6", "High": "FAD7A0", "Medium": "FFF3B0", "Low": "D5F5E3",
           "PASS": "D5F5E3", "FAIL": "F4A6A6", "RESOLVED": "D5F5E3", "PARTIALLY RESOLVED": "FFF3B0",
           "STILL OPEN": "F4A6A6", "OPEN": "F4A6A6"}


def sheet(wb, title, headers, rows):
    ws = wb.create_sheet(title)
    ws.append(headers)
    for row in rows:
        ws.append(list(row))
    for cell in ws[1]:
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), HEAD
    for col in ws.columns:
        width = max(len(str(c.value if c.value is not None else "")) for c in col)
        ws.column_dimensions[col[0].column_letter].width = min(max(width + 2, 12), 60)
        for c in col:
            if c.row > 1:
                c.alignment = Alignment(wrap_text=True, vertical="top")
                if c.value in COLOURS:
                    c.fill = PatternFill("solid", fgColor=COLOURS[c.value])
    ws.freeze_panes = "A2"
    return ws


def build():
    """Return the workbook as bytes."""
    incidents, done = detect(), {r["incident_id"]: r for r in recovery.results()}
    wb = Workbook()
    wb.remove(wb.active)

    ws = sheet(wb, "Dashboard", ["Incident", "Title", "Run", "Stage", "Severity", "Priority score",
                                 "Value at risk (INR)", "Recovery status"],
               [[i["incident_id"], i["title"], i["run_id"], i["stage"], i["severity"], i["priority_score"],
                 i["impact"]["value_at_risk"], done.get(i["incident_id"], {}).get("status", "OPEN")]
                for i in incidents])
    last = len(incidents) + 1
    for r in range(2, last + 1):
        ws.cell(r, 7).number_format = "#,##0.00"
    ws.append(["Total", None, None, None, None, None, f"=SUM(G2:G{last})"])
    ws.cell(last + 1, 7).number_format = "#,##0.00"
    chart = BarChart()
    chart.title, chart.y_axis.title = "Priority score by incident", "Score"
    chart.add_data(Reference(ws, min_col=6, min_row=1, max_row=last), titles_from_data=True)
    chart.set_categories(Reference(ws, min_col=1, min_row=2, max_row=last))
    chart.legend = None
    chart.x_axis.delete = chart.y_axis.delete = False
    chart.width, chart.height = 22, 9
    ws.add_chart(chart, f"A{last + 4}")

    runs = run_view()
    sheet(wb, "Pipeline_Runs", list(runs.columns), runs.itertuples(index=False))
    sheet(wb, "Evidence", ["Incident", "Rule", "Severity condition", "Evidence", "Log lines"],
          [[i["incident_id"], i["rule"], i["severity_rule"], "\n".join(i["evidence"]),
            "\n".join(i["log_lines"])] for i in incidents])
    keys = list(incidents[0]["impact"])
    sheet(wb, "Business_Impact", ["Incident", *keys],
          [[i["incident_id"], *[", ".join(v) if isinstance(v, list) else v for v in i["impact"].values()]]
           for i in incidents])
    sheet(wb, "Recovery_Plans", ["Incident", *FIELDS],
          [[i["incident_id"], *[s[f] for f in FIELDS]] for i in incidents for s in plan(i)])

    f = config()["sources"]["RUN-103"]
    _, exc = checks.reconcile(read(f["orders"]), read(f["payments"]))
    ws = sheet(wb, "Reconciliation", list(exc.columns), exc.itertuples(index=False))
    last = len(exc) + 1
    for r in range(2, last + 1):
        ws.cell(r, 5, f"=D{r}-C{r}")          # live formula: paid - expected
    ws.append(["Net variance", None, None, None, f"=SUM(E2:E{last})"])

    sheet(wb, "Verification", ["Incident", "Operation", "Metric", "Before", "After", "Status"],
          [[r["incident_id"], r["operation"], k, r["before"].get(k, "-"), v, r["status"]]
           for r in done.values() for k, v in r["after"].items()]
          or [["Run a recovery in the dashboard first", "", "", "", "", ""]])
    log = recovery.audit_log()
    sheet(wb, "Audit_Trail", list(log.columns), log.astype(str).itertuples(index=False))
    tests = run_all()
    sheet(wb, "Acceptance_Tests", list(tests[0]), [list(t.values()) for t in tests])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


if __name__ == "__main__":
    out = ROOT / "reports" / "NorthStar_Incident_Report.xlsx"
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(build())
    print(f"Excel report written: {out}")
