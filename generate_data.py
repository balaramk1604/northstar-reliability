"""Create the synthetic input package (deterministic: same seed -> same files).
Run once:  python generate_data.py
"""
import json
import random
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).parent
RAW, CFG = ROOT / "data" / "raw", ROOT / "config"
ORDER_COLS = ["order_id", "customer_id", "product_id", "order_date",
              "quantity", "unit_price", "discount", "source_system"]
PRODUCTS = [f"P{i:03d}" for i in range(1, 41)]
rng = random.Random(42)


def orders(start, n, day):
    """n valid orders spread across one day, starting at order number `start`."""
    rows = []
    for i in range(n):
        ts = day + timedelta(seconds=int(i * 86000 / n))
        rows.append(dict(
            order_id=f"O{start + i:05d}", customer_id=f"C{rng.randint(1, 200):04d}",
            product_id=rng.choice(PRODUCTS), order_date=ts.strftime("%Y-%m-%d %H:%M:%S"),
            quantity=rng.randint(1, 5), unit_price=rng.choice([199, 349, 499, 799, 1299]),
            discount=rng.choice([0, 0.05, 0.1]), source_system=rng.choice(["WEB", "APP", "POS"])))
    return pd.DataFrame(rows, columns=ORDER_COLS)


def save(df, name):
    path = RAW / name
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)


def main():
    RAW.mkdir(parents=True, exist_ok=True)
    CFG.mkdir(exist_ok=True)
    day = datetime(2026, 12, 25)

    # INC-01: 500 rows read, only 320 loaded
    batch = orders(1, 500, day)
    save(batch, "orders_batch.csv")
    save(batch.head(320), "target/orders_partial.csv")

    # INC-02: the same 150-row batch loaded twice after a timeout
    retry = orders(1001, 150, day)
    save(retry, "incoming/orders_retry_source.csv")
    save(pd.concat([retry, retry]), "target/orders_retry.csv")

    # INC-03: payments with missing / failed / duplicate / mismatched / orphan rows
    pays = []
    for i, r in enumerate(batch.itertuples()):
        amount = round(r.quantity * r.unit_price * (1 - r.discount), 2)
        if i % 33 == 5:                      # 15 orders with no payment at all
            continue
        status = "FAILED" if i % 50 == 7 else "SUCCESS"      # 10 failed
        if i % 41 == 11:                                      # amount mismatch
            amount = round(amount - 100, 2)
        pays.append(dict(payment_id=f"PAY{i + 1:05d}", order_id=r.order_id, amount=amount,
                         payment_status=status, payment_time=r.order_date))
    dups = [dict(p, payment_id=p["payment_id"] + "R")
            for p in [p for p in pays if p["payment_status"] == "SUCCESS"][::60][:8]]
    orphans = [dict(payment_id=f"PAYX{i}", order_id=f"O9{i:04d}", amount=499.0,
                    payment_status="SUCCESS", payment_time="2026-12-25 12:00:00") for i in range(4)]
    save(pd.DataFrame(pays + dups + orphans), "payments_batch.csv")

    # INC-04: unit_price renamed to price, quantity becomes text, new currency column
    drift = orders(2001, 120, day).rename(columns={"unit_price": "price"})
    drift["quantity"] = drift["quantity"].astype(str) + " units"
    drift["currency"] = "INR"
    save(drift, "incoming/orders_drift.csv")

    # INC-05: 25 of 100 records are older than the watermark and not yet in the target
    loaded = orders(3001, 200, day - timedelta(days=1))
    save(loaded, "target/orders_incremental.csv")
    late = orders(4001, 25, day - timedelta(days=2))
    fresh = orders(4101, 75, day)
    save(pd.concat([late, fresh]), "incoming/orders_late.csv")

    # INC-06: 12 invalid dates, 9 missing keys, 11 negative quantities in 200 rows
    dq = orders(5001, 200, day)
    dq.loc[0:11, "order_date"] = "2026-13-45"
    dq.loc[20:24, "product_id"] = "P999"
    dq.loc[25:28, "customer_id"] = ""
    dq.loc[40:50, "quantity"] = -2
    save(dq, "incoming/orders_quality.csv")

    inv = pd.DataFrame([dict(product_id=p, snapshot_date="2026-12-25",
                             available_quantity=rng.randint(10, 500), warehouse_id=f"WH{rng.randint(1, 3)}")
                        for p in PRODUCTS])
    save(inv, "inventory_snapshot.csv")

    # Run metadata: id, pipeline, status, source, processed, rejected, loaded
    runs = [("RUN-100", "inventory_daily", "SUCCESS", 40, 40, 0, 40),
            ("RUN-101", "orders_ingest", "FAILED", 500, 500, 0, 320),
            ("RUN-102", "orders_retry", "SUCCESS_WITH_WARNINGS", 150, 300, 0, 300),
            ("RUN-103", "payments_reconciliation", "SUCCESS_WITH_WARNINGS", 500, 500, 0, 500),
            ("RUN-104", "partner_orders_ingest", "FAILED", 120, 0, 120, 0),
            ("RUN-105", "orders_incremental", "SUCCESS_WITH_WARNINGS", 100, 75, 25, 75),
            ("RUN-106", "store_orders_quality", "SUCCESS", 200, 200, 0, 200),
            ("RUN-107", "delivery_events", "FAILED", 90, 0, 0, 0)]
    stages = ["extract", "validate", "transform", "load", "reconcile", "publish"]
    fail_at = {"RUN-101": "load", "RUN-104": "validate", "RUN-107": "transform"}
    run_rows, task_rows = [], []
    for n, (rid, name, status, src, proc, rej, loaded_n) in enumerate(runs):
        start = datetime(2026, 12, 26, 1, 0) + timedelta(minutes=20 * n)
        run_rows.append(dict(run_id=rid, pipeline_name=name,
                             start_time=str(start), end_time=str(start + timedelta(minutes=9 + n)),
                             status=status, source_count=src, processed_count=proc,
                             rejected_count=rej, loaded_count=loaded_n))
        blocked = False
        for t, stage in enumerate(stages, 1):
            state = "SKIPPED" if blocked else "FAILED" if fail_at.get(rid) == stage else "SUCCESS"
            blocked = blocked or state == "FAILED"
            written = 0 if state != "SUCCESS" else src
            if stage == "load":
                written = loaded_n
            task_rows.append(dict(run_id=rid, task_id=f"{rid}-T{t}", task_name=stage, task_status=state,
                                  duration_seconds=0 if state == "SKIPPED" else 30 + 11 * t,
                                  rows_read=0 if state == "SKIPPED" else src, rows_written=written))
    save(pd.DataFrame(run_rows), "pipeline_runs.csv")
    save(pd.DataFrame(task_rows), "pipeline_tasks.csv")

    logs = [("RUN-100", "publish", "INFO", "OK", "Inventory snapshot published"),
            ("RUN-101", "load", "ERROR", "DB_CONN_RESET", "Connection reset after 320 rows committed; 180 rows pending"),
            ("RUN-101", "reconcile", "WARN", "STAGE_SKIPPED", "Upstream load failed; reconcile and publish skipped"),
            ("RUN-102", "load", "WARN", "TIMEOUT", "Load acknowledgement timed out; retrying batch BATCH-102"),
            ("RUN-102", "load", "WARN", "RETRY", "Batch BATCH-102 submitted again without idempotency check"),
            ("RUN-103", "reconcile", "WARN", "RECON_MISMATCH", "Order and payment totals do not agree"),
            ("RUN-104", "validate", "ERROR", "SCHEMA_MISMATCH", "Expected column unit_price not found in source file"),
            ("RUN-105", "extract", "WARN", "LATE_DATA", "Records older than watermark skipped by incremental filter"),
            ("RUN-106", "validate", "WARN", "DQ_WARNING", "Quality rules reported failures; job continued"),
            ("RUN-107", "transform", "ERROR", "UNKNOWN", "Worker exited unexpectedly")]
    save(pd.DataFrame([dict(timestamp=f"2026-12-26 0{1 + i // 4}:{(i * 7) % 60:02d}:00", run_id=r,
                            stage=s, severity=v, error_code=c, message=m)
                       for i, (r, s, v, c, m) in enumerate(logs)]), "pipeline_logs.csv")

    save(pd.DataFrame([dict(run_id="RUN-106", rule_name=n, checked_count=200, failed_count=f, status="FAIL")
                       for n, f in [("valid_order_date", 12), ("foreign_keys_present", 9),
                                    ("non_negative_quantity", 11)]]), "data_quality_results.csv")

    config = {
        "thresholds": {"dq_quarantine_rate": 0.02, "dq_stop_rate": 0.20,
                       "partial_critical_rate": 0.25, "payment_critical_variance": 10000},
        "retry_limit": 2,
        "watermark": {"RUN-105": "2026-12-24 23:59:59"},
        "stage_dependencies": {"extract": [], "validate": ["extract"], "transform": ["validate"],
                               "load": ["transform"], "reconcile": ["load"], "publish": ["reconcile"]},
        "pipeline_criticality": {"inventory_daily": 3, "orders_ingest": 5, "orders_retry": 4,
                                 "payments_reconciliation": 5, "partner_orders_ingest": 3,
                                 "orders_incremental": 3, "store_orders_quality": 2, "delivery_events": 2},
        "column_mapping": {"price": "unit_price"},
        "allowed_recovery_operations": ["restart_from_staging", "deduplicate_staging",
                                        "quarantine_duplicate_payments", "map_schema_in_staging",
                                        "backfill_temp_target", "quarantine_invalid_rows"],
        "sources": {
            "RUN-101": {"source": "orders_batch.csv", "target": "target/orders_partial.csv"},
            "RUN-102": {"source": "incoming/orders_retry_source.csv", "target": "target/orders_retry.csv"},
            "RUN-103": {"orders": "orders_batch.csv", "payments": "payments_batch.csv"},
            "RUN-104": {"incoming": "incoming/orders_drift.csv"},
            "RUN-105": {"late": "incoming/orders_late.csv", "target": "target/orders_incremental.csv"},
            "RUN-106": {"quality": "incoming/orders_quality.csv"}}}
    (CFG / "pipeline_config.json").write_text(json.dumps(config, indent=2))
    contract = {"columns": {"order_id": "string", "customer_id": "string", "product_id": "string",
                            "order_date": "datetime", "quantity": "integer", "unit_price": "number",
                            "discount": "number", "source_system": "string"},
                "business_key": ["source_system", "order_id"]}
    (CFG / "schema_contract.json").write_text(json.dumps(contract, indent=2))
    print("Synthetic data written to data/raw and config/")


if __name__ == "__main__":
    main()
