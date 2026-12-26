"""Mission E: ordered recovery plans."""
FIELDS = ["step", "action", "type", "purpose", "precondition", "expected_result", "risk", "rollback"]
AUTO, HUMAN = "Safe automated check", "Needs human approval"

# operation -> (diagnostic check, state-changing action, purpose, expected result, risk, release step)
PLANS = {
    "restart_from_staging": ("Count target rows for the failed batch", "Reload full batch into staging, then build recovery target",
        "Replace the partial batch safely", "500 unique rows, none missing", "Appending to the partial target would duplicate rows", "Resume reconcile and publish"),
    "deduplicate_staging": ("Group target by (source_system, order_id)", "Deduplicate a staging copy and register the batch id",
        "Idempotent rerun", "One row per business key", "Wrong key could drop genuine orders", "Publish deduplicated staging"),
    "quarantine_duplicate_payments": ("Reconcile orders against payments", "Quarantine duplicate payment rows in staging",
        "Remove double-counted money", "No duplicates; other exceptions listed for Finance", "Missing and mismatched payments cannot be auto-fixed", "Send exception list to Finance"),
    "map_schema_in_staging": ("Compare incoming columns with contract", "Map price to unit_price and cast types in staging",
        "Make the file contract-compatible", "All contract columns present and typed", "A wrong mapping corrupts values", "Ask source owner to version the schema"),
    "backfill_temp_target": ("List records at or before the watermark missing from target", "Replay only those records into a temporary target",
        "Recover without reloading history", "Late records present once; watermark unchanged", "Overlapping replay could duplicate", "Recompute affected days"),
    "quarantine_invalid_rows": ("Re-run quality rules on the batch", "Move invalid rows to quarantine, keep valid rows in staging",
        "Protect dashboard accuracy", "Bad-row rate 0% in staging", "Valid-looking rows may still be wrong", "Source owner corrects and resubmits")}


def plan(inc):
    op = inc["operation"]
    if not op:
        rows = [(1, "Collect worker logs and rerun diagnostics", AUTO, "Find the cause", "Read-only access",
                 "Specific error identified", "None", "Not needed (read-only)"),
                (2, "Keep downstream stages blocked", HUMAN, "Containment", "Owner informed",
                 "No bad data published", "Dashboard stays stale", "Unblock after diagnosis")]
    else:
        check, action, purpose, expected, risk, release = PLANS[op]
        rows = [(1, check, AUTO, "Confirm the evidence", "Raw files readable", "Counts match the incident",
                 "None", "Not needed (read-only)"),
                (2, action, HUMAN, purpose, "Step 1 confirmed; approver named", expected, risk,
                 "Delete the file in data/recovery; raw data is untouched"),
                (3, "Re-run validation checks", AUTO, "Verify", "Step 2 completed", "Before/after comparison",
                 "None", "Not needed (read-only)"),
                (4, release, HUMAN, "Close the incident", "Step 3 shows acceptable result", "Dashboard updated",
                 "Publishing wrong data", "Keep previous published version")]
    return [dict(zip(FIELDS, r)) for r in rows]


def restart_point(stage, dependencies):
    """A2: restart at the failed stage; everything depending on it must not run."""
    blocked, changed = {stage}, True
    while changed:
        new = {s for s, deps in dependencies.items() if blocked & set(deps)} - blocked
        changed = bool(new)
        blocked |= new
    return stage, [s for s in dependencies if s in blocked and s != stage]
