"""NorthStar incident operations console.   Run:  streamlit run app.py"""
import pandas as pd
import streamlit as st

import generate_data
from excel_report import build
from src import ai_assistant, recovery
from src.acceptance import run_all
from src.loader import RAW, config, raw_fingerprint, run_view
from src.planner import plan, restart_point
from src.rules import SEVERITY_RULES, detect

st.set_page_config(page_title="NorthStar Reliability Console", layout="wide")
if not (RAW / "pipeline_runs.csv").exists():
    generate_data.main()

ICON = {"Critical": "🔴", "High": "🟠", "Medium": "🟡", "Low": "🟢"}
cfg, incidents = config(), detect()
done = {r["incident_id"]: r for r in recovery.results()}


def pick():
    label = {f"{i['incident_id']} | {i['title']} | {i['run_id']}": i for i in incidents}
    return label[st.selectbox("Incident", list(label))]


def table(data):
    st.dataframe(pd.DataFrame(data), hide_index=True, width="stretch")


st.sidebar.title("NorthStar DRE")
page = st.sidebar.radio("Page", ["1. Incident Dashboard", "2. Diagnosis & Impact",
                                 "3. Recovery & Verification", "4. Acceptance Tests",
                                 "5. Audit & Reports"])
ai_on = st.sidebar.toggle("AI assistant enabled", value=True)
st.sidebar.caption("Counts, totals and severity are computed by Python rules. AI only explains.")

if page.startswith("1"):
    st.title("Pipeline Incident Dashboard")
    real = [i for i in incidents if i["incident_id"] != "UNCLASSIFIED"]
    c = st.columns(5)
    c[0].metric("Pipeline runs", len(run_view()))
    c[1].metric("Incidents detected", len(real))
    c[2].metric("Critical", sum(i["severity"] == "Critical" for i in real))
    c[3].metric("Resolved (simulated)", sum(r["status"] == "RESOLVED" for r in done.values()))
    c[4].metric("Value at risk (INR)", f"{sum(i['impact']['value_at_risk'] for i in real):,.0f}")
    st.subheader("Ranked incident report")
    table([{"Rank": n, "Incident": i["incident_id"], "Title": i["title"], "Run ID": i["run_id"],
            "Pipeline status": i["pipeline_status"], "Stage": i["stage"],
            "Severity": f"{ICON[i['severity']]} {i['severity']}", "Score": i["priority_score"],
            "Value at risk": i["impact"]["value_at_risk"],
            "Metrics at risk": ", ".join(i["impact"]["metrics_at_risk"]),
            "Recovery": done.get(i["incident_id"], {}).get("status", "OPEN")}
           for n, i in enumerate(incidents, 1)])
    st.bar_chart(pd.DataFrame({"Incident": [i["incident_id"] for i in incidents],
                               "Priority score": [i["priority_score"] for i in incidents]}),
                 x="Incident", y="Priority score")
    top = incidents[0]
    st.info(f"**Why {top['incident_id']} ranks first:** score {top['priority_score']} = "
            + " + ".join(f"{k} {v}" for k, v in top["score_parts"].items()))
    st.caption("Score (max 100) = severity (Critical 40, High 30, Medium 20, Low 10) + 20 x min(records/200, 1)"
               " + 25 x value/highest value + 15 x pipeline criticality/5")
    st.subheader("Consolidated run view (observability)")
    table(run_view())
    with st.expander("Severity rules"):
        table([{"Incident": k, "Condition": v} for k, v in SEVERITY_RULES.items()])

elif page.startswith("2"):
    st.title("Diagnosis & Business Impact")
    inc = pick()
    i = inc["impact"]
    st.markdown(f"### {ICON[inc['severity']]} {inc['title']} ({inc['severity']})")
    st.write(f"**Rule triggered:** {inc['rule']}")
    st.write(f"**Severity condition:** {inc['severity_rule']}")
    c = st.columns(6)
    for col, (name, value) in zip(c, [("Missing", i["missing_orders"]), ("Duplicates", i["duplicate_orders"]),
                                      ("Delayed", i["delayed_records"]), ("Invalid", i["invalid_records"]),
                                      ("Payment diff", f"{i['payment_difference']:,.0f}"),
                                      ("Value at risk", f"{i['value_at_risk']:,.0f}")]):
        col.metric(name, value)
    st.write("**Affected products:** " + (", ".join(i["affected_products"]) or "none identified"))
    st.write("**Dashboard metrics at risk:** " + ", ".join(i["metrics_at_risk"]))
    st.subheader("Evidence")
    for n, e in enumerate(inc["evidence"], 1):
        st.write(f"E{n}. {e}")
    st.code("\n".join(f"L{n}. {x}" for n, x in enumerate(inc["log_lines"], 1)) or "No log lines", language=None)
    st.subheader("AI root-cause assistant")
    key = (inc["incident_id"], ai_on)
    if st.button("Generate diagnosis", type="primary"):
        st.session_state[key] = ai_assistant.diagnose(inc, ai_on)
    if key in st.session_state:
        d = st.session_state[key]
        st.warning(f"Mode: {d['mode']}")
        st.json(d)
        for a in d["recommended_actions"]:
            st.write(f"`{a}` → {ai_assistant.review_action(a)}")
    st.subheader("Policy gate demo")
    proposal = st.text_input("Simulated AI proposal", "DELETE FROM target_orders WHERE order_id IN (duplicates)")
    st.error(f"{proposal} → {ai_assistant.review_action(proposal)}")

elif page.startswith("3"):
    st.title("Recovery Planner, Simulation & Verification")
    inc = pick()
    stage, blocked = restart_point(inc["stage"], cfg["stage_dependencies"]) \
        if inc["stage"] in cfg["stage_dependencies"] else (inc["stage"], [])
    st.info(f"Restart point: **{stage}** | Downstream stages that must not run until fixed: "
            f"**{', '.join(blocked) or 'none'}**")
    st.subheader("Ordered recovery plan")
    table(plan(inc))
    if inc["operation"]:
        st.subheader("Human approval gate")
        approver = st.text_input("Approver name")
        ok = st.checkbox(f"I approve the local simulation `{inc['operation']}` for {inc['run_id']}")
        if st.button("Run recovery simulation", type="primary", disabled=not (ok and approver.strip())):
            recovery.recover(inc, approver)
            st.rerun()
        result = done.get(inc["incident_id"])
        if result:
            st.subheader("Before / after verification")
            {"RESOLVED": st.success, "PARTIALLY RESOLVED": st.warning}.get(result["status"], st.error)(
                f"Status: {result['status']}")
            table([{"Metric": k, "Before": str(result["before"].get(k, "-")), "After": str(v)}
                   for k, v in result["after"].items()])
            if inc["incident_id"] == "INC-03":
                st.write("Removing duplicates exposes the true shortfall. Missing and mismatched payments "
                         "go to Finance (data/recovery/RUN-103_exceptions_for_finance.csv).")
    else:
        st.warning("Needs investigation: no recovery is offered until there is enough evidence.")
    st.divider()
    st.subheader("Idempotent batch replay")
    if st.button("Load BATCH-102, then replay it"):
        batch = pd.read_csv(RAW / cfg["sources"]["RUN-102"]["source"], dtype=str)
        table([{"Attempt": n, "Status": s, "Target rows": r} for n, (s, r) in
               enumerate([recovery.idempotent_load("BATCH-102", batch) for _ in range(2)], 1)])
    if st.button("Reset simulations (audit log is kept)"):
        recovery.reset()
        st.rerun()

elif page.startswith("4"):
    st.title("Mandatory Acceptance Tests")
    if st.button("Run all tests", type="primary"):
        st.session_state.tests = run_all()
    if "tests" in st.session_state:
        rows = st.session_state.tests
        st.metric("Passed", f"{sum(r['result'] == 'PASS' for r in rows)} / {len(rows)}")
        for r in rows:
            (st.success if r["result"] == "PASS" else st.error)(
                f"**{r['test']} {r['name']}: {r['result']}**  \n{r['evidence']}")

else:
    st.title("Audit Trail & Reports")
    st.subheader("Approval audit trail")
    table(recovery.audit_log())
    st.subheader("Excel report")
    if st.button("Prepare Excel report", type="primary"):
        st.session_state.xlsx = build()
    if "xlsx" in st.session_state:
        st.download_button("Download NorthStar_Incident_Report.xlsx", st.session_state.xlsx,
                           "NorthStar_Incident_Report.xlsx")
    st.subheader("Raw input fingerprints (unchanged by recovery)")
    table([{"File": k, "SHA-256": v[:20]} for k, v in raw_fingerprint().items()])
