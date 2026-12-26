"""Rules engine: detection (R01-R06), severity, business impact, priority score."""
from . import checks
from .loader import config, contract, read, run_view

SEVERITY_POINTS = {"Critical": 40, "High": 30, "Medium": 20, "Low": 10}
SEVERITY_RULES = {
    "INC-01": "Critical if missing rows >= 25% of source, else High",
    "INC-02": "Critical if duplicates >= 25% of loaded rows, else High",
    "INC-03": "Critical if |variance| >= 10,000, else High",
    "INC-04": "High if a column is removed/renamed/type-changed, else Low",
    "INC-05": "High if late records > 30% of batch, else Medium",
    "INC-06": "Critical if bad-row rate > 20% (STOP); High if > 2% (QUARANTINE); else accept"}


def _incident(run, inc_id, title, stage, rule, severity, evidence, impact, operation):
    return dict(incident_id=inc_id, run_id=run.run_id, pipeline=run.pipeline_name,
                pipeline_status=run.status, stage=stage, title=title, severity=severity,
                rule=rule, severity_rule=SEVERITY_RULES.get(inc_id, "-"),
                evidence=evidence, impact=impact, operation=operation)


def _impact(missing=0, duplicates=0, payment_diff=0.0, late=0, invalid=0,
            value=0.0, products=(), metrics=()):
    return dict(missing_orders=int(missing), duplicate_orders=int(duplicates),
                payment_difference=round(float(payment_diff), 2), delayed_records=int(late),
                invalid_records=int(invalid), value_at_risk=round(float(value), 2),
                affected_products=sorted({p for p in products if p}), metrics_at_risk=list(metrics))


def r01_partial(run, files, cfg):
    if not (run.status == "FAILED" and 0 < run.loaded_count < run.source_count and "source" in files):
        return None
    src, tgt = read(files["source"]), read(files["target"])
    miss = checks.missing_rows(src, tgt)
    rate = len(miss) / len(src)
    sev = "Critical" if rate >= cfg["thresholds"]["partial_critical_rate"] else "High"
    return _incident(run, "INC-01", "Partial pipeline load", "load",
                     "R01: status=FAILED and 0 < loaded_count < source_count", sev,
                     [f"source rows={len(src)}, target rows={len(tgt)}, missing={len(miss)} ({rate:.0%})",
                      "Target DOES contain a partial batch"],
                     _impact(missing=len(miss), value=checks.amount(miss).sum(), products=miss.product_id,
                             metrics=["Daily revenue", "Order count"]),
                     "restart_from_staging")


def r02_duplicate(run, files, cfg):
    if "target" not in files or "source" not in files:
        return None
    tgt = read(files["target"])
    dup = checks.duplicate_rows(tgt)
    if dup.empty:
        return None
    rate = len(dup) / len(tgt)
    return _incident(run, "INC-02", "Duplicate batch after retry", "load",
                     "R02: target repeats business key (source_system, order_id)",
                     "Critical" if rate >= 0.25 else "High",
                     [f"target rows={len(tgt)}, unique keys={len(tgt) - len(dup)}, extra copies={len(dup)}",
                      "duplicate key sample: " + ", ".join(dup.source_system.head(3) + "|" + dup.order_id.head(3))],
                     _impact(duplicates=len(dup), value=checks.amount(dup).sum(), products=dup.product_id,
                             metrics=["Daily revenue (overstated)", "Order count"]),
                     "deduplicate_staging")


def r03_payments(run, files, cfg):
    if "payments" not in files:
        return None
    orders = read(files["orders"])
    t, exc = checks.reconcile(orders, read(files["payments"]))
    if exc.empty:
        return None
    sev = "Critical" if abs(t["variance"]) >= cfg["thresholds"]["payment_critical_variance"] else "High"
    at_risk = exc.difference.abs().sum()
    refs = {k: ", ".join(exc[exc.type == k].order_id.head(3)) for k in ["MISSING", "DUPLICATE", "MISMATCH", "ORPHAN"]}
    return _incident(run, "INC-03", "Payment reconciliation mismatch", "reconcile",
                     "R03: order total differs from SUCCESS payments, or bad payment references", sev,
                     [f"orders={t['orders']}, successful payment rows={t['successful_payments']}",
                      f"order total={t['order_total']:,.2f}, paid total={t['paid_total']:,.2f}, "
                      f"variance={t['variance']:,.2f}",
                      *[f"{k.lower()}={t[k.lower()]} (e.g. {v})" for k, v in refs.items()]],
                     _impact(payment_diff=t["variance"], value=at_risk,
                             products=orders[orders.order_id.isin(exc.order_id)].product_id,
                             metrics=["Collected revenue", "Paid order count"]),
                     "quarantine_duplicate_payments")


def r04_drift(run, files, cfg):
    if "incoming" not in files:
        return None
    df = read(files["incoming"])
    d = checks.schema_drift(df, contract(), cfg["column_mapping"])
    if not any(d.values()):
        return None
    breaking = d["removed"] or d["renamed"] or d["type_changed"]
    price = df.rename(columns=cfg["column_mapping"])
    price["quantity"] = price.quantity.str.extract(r"(-?\d+)")[0]
    return _incident(run, "INC-04", "Schema drift", "validate",
                     "R04: incoming columns/types differ from schema_contract.json",
                     "High" if breaking else "Low",
                     [f"added={d['added']}", f"removed={d['removed']}", f"renamed={d['renamed']}",
                      f"type_changed={d['type_changed']}"],
                     _impact(missing=run.source_count - run.loaded_count, value=checks.amount(price).sum(),
                             products=df.product_id, metrics=["Partner revenue", "Order count"]),
                     "map_schema_in_staging")


def r05_late(run, files, cfg):
    if "late" not in files:
        return None
    batch = read(files["late"])
    mark = cfg["watermark"][run.run_id]
    late = checks.late_rows(batch, mark, read(files["target"]))
    if late.empty:
        return None
    rate = len(late) / len(batch)
    return _incident(run, "INC-05", "Late-arriving data", "extract",
                     "R05: event time <= last watermark and key not in target",
                     "High" if rate > 0.30 else "Medium",
                     [f"watermark={mark}", f"late records={len(late)} of {len(batch)}",
                      f"event range {late.order_date.min()} to {late.order_date.max()}",
                      "sample: " + ", ".join(late.order_id.head(5))],
                     _impact(late=len(late), value=checks.amount(late).sum(), products=late.product_id,
                             metrics=["Delayed delivery metrics", "Revenue for earlier days"]),
                     "backfill_temp_target")


def r06_quality(run, files, cfg):
    if "quality" not in files:
        return None
    df = read(files["quality"])
    good, bad, counts = checks.quality_split(df, set(read("inventory_snapshot.csv").product_id))
    rate, th = len(bad) / len(df), cfg["thresholds"]
    if rate <= th["dq_quarantine_rate"]:
        return None
    stop = rate > th["dq_stop_rate"]
    reported = read("data_quality_results.csv")
    reported = reported[reported.run_id == run.run_id]
    return _incident(run, "INC-06", "Data-quality threshold breach", "validate",
                     f"R06: bad-row rate {rate:.1%} > threshold {th['dq_quarantine_rate']:.0%}",
                     "Critical" if stop else "High",
                     [*[f"{k}={v}" for k, v in counts.items()], f"bad rows={len(bad)} of {len(df)}",
                      "reported by DQ job: " + ", ".join(reported.rule_name + "=" + reported.failed_count),
                      f"decision={'STOP the batch' if stop else 'QUARANTINE bad rows, accept the rest'}"],
                     _impact(invalid=len(bad), value=checks.amount(bad).sum(), products=bad.product_id,
                             metrics=["Revenue accuracy", "Inventory movement"]),
                     "quarantine_invalid_rows")


RULES = [r01_partial, r02_duplicate, r03_payments, r04_drift, r05_late, r06_quality]


def priority(inc, criticality, max_value):
    """Score (0-100) = severity(10..40) + 20*records + 25*value + 15*criticality."""
    i = inc["impact"]
    affected = (i["missing_orders"] + i["duplicate_orders"] + i["delayed_records"]
                + i["invalid_records"]) or len(i["affected_products"])
    parts = dict(severity=SEVERITY_POINTS[inc["severity"]],
                 records=round(20 * min(affected / 200, 1), 1),
                 value=round(25 * i["value_at_risk"] / max_value, 1) if max_value else 0,
                 criticality=round(15 * criticality / 5, 1))
    return round(sum(parts.values()), 1), parts


def detect():
    """Run every rule on every run and return incidents ranked by priority."""
    cfg, runs, logs = config(), run_view(), read("pipeline_logs.csv")
    found = []
    for run in runs.itertuples():
        files = cfg["sources"].get(run.run_id, {})
        hits = [h for rule in RULES if (h := rule(run, files, cfg))]
        if not hits and run.status != "SUCCESS":
            hits = [_incident(run, "UNCLASSIFIED", "Needs investigation", run.failed_stage,
                              "R00: run not successful and no rule has enough evidence", "Medium",
                              ["Insufficient evidence: no data files or specific error code"],
                              _impact(late=run.source_count - run.loaded_count,
                                      metrics=["Delivery metrics"]), None)]
        for h in hits:
            rows = logs[logs.run_id == run.run_id]
            h["log_lines"] = [f"[{r.timestamp}] {r.severity} {r.stage} {r.error_code}: {r.message}"
                              for r in rows.itertuples()]
        found += hits
    top = max((i["impact"]["value_at_risk"] for i in found), default=0)
    for inc in found:
        inc["priority_score"], inc["score_parts"] = priority(
            inc, cfg["pipeline_criticality"].get(inc["pipeline"], 1), top)
    return sorted(found, key=lambda x: -x["priority_score"])
