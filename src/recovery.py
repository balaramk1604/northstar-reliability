"""Controlled recovery simulator: writes ONLY to data/recovery, needs named approval."""
import csv
import hashlib
import json
from datetime import datetime

import pandas as pd

from . import checks
from .loader import OUT, config, contract, read

AUDIT_COLS = ["timestamp", "approver", "action", "run_id", "input_batch", "before", "after", "result"]


def _write(df, name):
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUT / name, index=False)


def audit(**row):
    OUT.mkdir(parents=True, exist_ok=True)
    path, new = OUT / "audit_log.csv", not (OUT / "audit_log.csv").exists()
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, AUDIT_COLS)
        if new:
            w.writeheader()
        w.writerow({"timestamp": datetime.now().isoformat(timespec="seconds"), **row})


def audit_log():
    path = OUT / "audit_log.csv"
    return pd.read_csv(path) if path.exists() else pd.DataFrame(columns=AUDIT_COLS)


def idempotent_load(batch_id, batch, target="idempotent_target.csv"):
    """A1: processed-batch registry + business key. Returns (status, target rows)."""
    OUT.mkdir(parents=True, exist_ok=True)
    reg_path, tgt_path = OUT / "batch_registry.json", OUT / target
    reg = json.loads(reg_path.read_text()) if reg_path.exists() else {}
    current = pd.read_csv(tgt_path, dtype=str, keep_default_na=False) if tgt_path.exists() else batch.iloc[0:0]
    digest = hashlib.sha256(batch.to_csv(index=False).encode()).hexdigest()[:16]
    key = f"{target}:{batch_id}"
    if reg.get(key) == digest and tgt_path.exists():
        return "SKIPPED (batch already processed)", len(current)
    merged = pd.concat([current, batch]).drop_duplicates(checks.KEY, keep="last")
    _write(merged, target)
    reg[key] = digest
    reg_path.write_text(json.dumps(reg, indent=2))
    return "LOADED", len(merged)


def _restart(cfg, f):
    src, tgt = read(f["source"]), read(f["target"])
    before = dict(target_rows=len(tgt), missing=len(checks.missing_rows(src, tgt)),
                  duplicates=len(checks.duplicate_rows(tgt)))
    staged = src.drop_duplicates(checks.KEY)
    _write(staged, "RUN-101_recovered_target.csv")
    after = dict(target_rows=len(staged), missing=len(checks.missing_rows(src, staged)),
                 duplicates=len(checks.duplicate_rows(staged)))
    return before, after, ["missing", "duplicates"]


def _dedupe(cfg, f):
    tgt = read(f["target"])
    staged = tgt.drop_duplicates(checks.KEY)
    _write(staged, "RUN-102_deduplicated.csv")
    stat = lambda d: dict(target_rows=len(d), duplicates=len(checks.duplicate_rows(d)))
    return stat(tgt), stat(staged), ["duplicates"]


def _payments(cfg, f):
    orders, pays = read(f["orders"]), read(f["payments"])
    before, exc = checks.reconcile(orders, pays)
    dup_ids = exc[exc.type == "DUPLICATE"].payment_ref
    staged = pays[~pays.payment_id.isin(dup_ids)]
    _write(pays[pays.payment_id.isin(dup_ids)], "RUN-103_quarantined_payments.csv")
    _write(staged, "RUN-103_payments_staging.csv")
    after, remaining = checks.reconcile(orders, staged)
    _write(remaining, "RUN-103_exceptions_for_finance.csv")
    return before, after, ["duplicate", "missing", "mismatch", "orphan"]


def _schema(cfg, f):
    raw, c = read(f["incoming"]), contract()
    d = checks.schema_drift(raw, c, cfg["column_mapping"])
    count = lambda x: len(x["removed"]) + len(x["renamed"]) + len(x["type_changed"])
    fixed = raw.rename(columns=cfg["column_mapping"])
    fixed["quantity"] = fixed.quantity.str.extract(r"^(-?\d+)(?: units)?$")[0].fillna("")
    good, bad, _ = checks.quality_split(fixed, set(read("inventory_snapshot.csv").product_id))
    _write(good[list(c["columns"])], "RUN-104_mapped_staging.csv")
    _write(bad, "RUN-104_quarantine.csv")
    d2 = checks.schema_drift(good[list(c["columns"])], c, cfg["column_mapping"])
    return (dict(breaking_differences=count(d), loadable_rows=0),
            dict(breaking_differences=count(d2), loadable_rows=len(good), rejected_rows=len(bad)),
            ["breaking_differences", "rejected_rows"])


def _backfill(cfg, f):
    batch, tgt, mark = read(f["late"]), read(f["target"]), cfg["watermark"]["RUN-105"]
    late = checks.late_rows(batch, mark, tgt)
    temp = pd.concat([tgt, late]).drop_duplicates(checks.KEY)
    _write(late, "RUN-105_late_records.csv")
    _write(temp, "RUN-105_temp_target.csv")
    stat = lambda d: dict(target_rows=len(d), late_missing=len(checks.late_rows(batch, mark, d)),
                          duplicates=len(checks.duplicate_rows(d)))
    return stat(tgt), stat(temp), ["late_missing", "duplicates"]


def _quality(cfg, f):
    df, products = read(f["quality"]), set(read("inventory_snapshot.csv").product_id)
    good, bad, _ = checks.quality_split(df, products)
    _write(good, "RUN-106_clean_staging.csv")
    _write(bad, "RUN-106_quarantine.csv")
    stat = lambda d: dict(staging_rows=len(d), failed_rows=len(checks.quality_split(d, products)[1]))
    return stat(df), stat(good), ["failed_rows"]


OPERATIONS = {"restart_from_staging": _restart, "deduplicate_staging": _dedupe,
              "quarantine_duplicate_payments": _payments, "map_schema_in_staging": _schema,
              "backfill_temp_target": _backfill, "quarantine_invalid_rows": _quality}


def recover(inc, approver):
    """A5 approval gate + A8 scorecard. Raises PermissionError without approval."""
    op, cfg = inc["operation"], config()
    if op not in cfg["allowed_recovery_operations"] or op not in OPERATIONS:
        raise PermissionError(f"Operation '{op}' is not allowed")
    if not (approver or "").strip():
        raise PermissionError("Human approval required: enter the approver name")
    before, after, problem_keys = OPERATIONS[op](cfg, cfg["sources"][inc["run_id"]])
    start = sum(before.get(k, 0) for k in problem_keys)
    left = sum(after.get(k, 0) for k in problem_keys)
    status = "RESOLVED" if left == 0 else "PARTIALLY RESOLVED" if left < start else "STILL OPEN"
    audit(approver=approver.strip(), action=op, run_id=inc["run_id"],
          input_batch=";".join(cfg["sources"][inc["run_id"]].values()),
          before=json.dumps(before), after=json.dumps(after), result=status)
    result = dict(incident_id=inc["incident_id"], run_id=inc["run_id"], operation=op,
                  before=before, after=after, status=status)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{inc['incident_id']}_result.json").write_text(json.dumps(result, indent=2))
    return result


def results():
    return [json.loads(p.read_text()) for p in sorted(OUT.glob("INC-*_result.json"))]


def reset():
    """Clear simulation outputs (the audit trail is kept)."""
    for p in OUT.glob("*"):
        if p.name not in ("audit_log.csv", ".gitkeep"):
            p.unlink()
