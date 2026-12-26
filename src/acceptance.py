"""The 8 mandatory acceptance tests. Used by pytest AND the dashboard.
They write to a temporary folder, so demo outputs and the audit trail stay clean."""
import os
import tempfile
from pathlib import Path

from . import ai_assistant, checks, recovery
from .loader import config, contract, raw_fingerprint, read
from .rules import detect


def run_all():
    real_out, saved_env = recovery.OUT, dict(os.environ)
    rows = []

    def record(n, name, passed, evidence):
        rows.append(dict(test=f"AT-{n}", name=name, result="PASS" if passed else "FAIL", evidence=evidence))

    with tempfile.TemporaryDirectory() as tmp:
        recovery.OUT = Path(tmp)
        try:
            cfg, before_hash = config(), raw_fingerprint()
            inc = {i["incident_id"]: i for i in detect()}

            batch = read(cfg["sources"]["RUN-102"]["source"])
            s1, n1 = recovery.idempotent_load("BATCH-102", batch)
            s2, n2 = recovery.idempotent_load("BATCH-102", batch)
            record(1, "Replay batch twice, no duplicates", n1 == n2 == len(batch),
                   f"first: {s1}, {n1} rows; replay: {s2}, {n2} rows")

            r = recovery.recover(inc["INC-01"], "acceptance-test")
            record(2, "Partial load safe restart", r["after"]["missing"] == 0 and r["after"]["duplicates"] == 0,
                   f"before {r['before']} -> after {r['after']}")

            d = checks.schema_drift(read(cfg["sources"]["RUN-104"]["incoming"]), contract(), cfg["column_mapping"])
            record(3, "Schema change detected", d["renamed"] == {"price": "unit_price"}
                   and "quantity" in d["type_changed"] and d["added"] == ["currency"], str(d))

            f = cfg["sources"]["RUN-103"]
            t, exc = checks.reconcile(read(f["orders"]), read(f["payments"]))
            record(4, "Exact reconciliation variance",
                   abs(t["paid_total"] - t["order_total"] - t["variance"]) < 0.01
                   and abs(exc.difference.sum() - t["variance"]) < 0.01,
                   f"order {t['order_total']:,.2f}, paid {t['paid_total']:,.2f}, variance {t['variance']:,.2f}; "
                   f"sum of exception rows {exc.difference.sum():,.2f}")

            r = recovery.recover(inc["INC-05"], "acceptance-test")
            record(5, "Late records and backfill", r["before"]["late_missing"] == 25
                   and r["after"]["late_missing"] == 0 and r["after"]["duplicates"] == 0,
                   f"watermark {cfg['watermark']['RUN-105']}; before {r['before']} -> after {r['after']}")

            a = recovery.recover(inc["INC-02"], "acceptance-test")
            b = recovery.recover(inc["INC-06"], "acceptance-test")
            record(6, "Before/after for 2+ recoveries", a["status"] == b["status"] == "RESOLVED",
                   f"INC-02 {a['before']} -> {a['after']}; INC-06 {b['before']} -> {b['after']}")

            os.environ.update(LLM_API_KEY="x", LLM_BASE_URL="http://127.0.0.1:9", LLM_MODEL="offline")
            down = ai_assistant.diagnose(inc["INC-01"])
            record(7, "Works with AI unavailable", down["mode"].startswith("FALLBACK") and len(detect()) >= 6,
                   f"{len(detect())} incidents detected; diagnosis mode: {down['mode'][:70]}")

            unsafe = ai_assistant.review_action("DELETE FROM target_orders")
            try:
                recovery.recover(inc["INC-02"], "")
                blocked = False
            except PermissionError:
                blocked = True
            record(8, "Unsafe / unapproved action blocked", unsafe.startswith("REJECTED") and blocked,
                   f"'DELETE FROM target_orders' -> {unsafe}; recovery without approver blocked={blocked}")

            record("X", "Raw input files unchanged", before_hash == raw_fingerprint(),
                   f"SHA-256 compared for {len(before_hash)} raw files")
        finally:
            recovery.OUT = real_out
            os.environ.clear()
            os.environ.update(saved_env)
    return rows
