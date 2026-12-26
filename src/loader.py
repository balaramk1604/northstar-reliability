"""Input layer: read CSV/JSON files. Raw files are only ever READ."""
import hashlib
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
RAW, CFG, OUT = ROOT / "data" / "raw", ROOT / "config", ROOT / "data" / "recovery"


def read(name):
    """Read a raw CSV as text so bad values stay visible to the checks."""
    return pd.read_csv(RAW / name, dtype=str, keep_default_na=False)


def config():
    return json.loads((CFG / "pipeline_config.json").read_text())


def contract():
    return json.loads((CFG / "schema_contract.json").read_text())


def raw_fingerprint():
    """SHA-256 of every raw file; used to prove recovery never edits sources."""
    return {str(p.relative_to(RAW)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(RAW.rglob("*.csv"))}


def run_view():
    """Mission A: one consolidated row per run."""
    runs, tasks = read("pipeline_runs.csv"), read("pipeline_tasks.csv")
    for c in ["source_count", "processed_count", "rejected_count", "loaded_count"]:
        runs[c] = runs[c].astype(int)
    for c in ["duration_seconds", "rows_read", "rows_written"]:
        tasks[c] = tasks[c].astype(int)
    runs["duration_min"] = ((pd.to_datetime(runs.end_time) - pd.to_datetime(runs.start_time))
                            .dt.total_seconds() / 60).round(1)
    agg = tasks.groupby("run_id").agg(task_rows_read=("rows_read", "max"),
                                      task_rows_written=("rows_written", "max"))
    runs = runs.join(agg, on="run_id")
    for col, state in [("failed_stage", "FAILED"), ("skipped_stages", "SKIPPED")]:
        names = tasks[tasks.task_status == state].groupby("run_id").task_name.agg(", ".join)
        runs[col] = runs.run_id.map(names).fillna("-")
    runs["count_mismatch"] = runs.source_count != runs.loaded_count
    return runs
