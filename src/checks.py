"""Deterministic checks. Every number in the app comes from here (never from AI).
The same functions are reused before and after recovery."""
import pandas as pd

KEY = ["source_system", "order_id"]


def amount(df):
    """Order value = quantity * unit_price * (1 - discount); invalid values count as 0."""
    q = pd.to_numeric(df["quantity"], errors="coerce").clip(lower=0)
    p = pd.to_numeric(df["unit_price"], errors="coerce")
    d = pd.to_numeric(df["discount"], errors="coerce")
    return (q * p * (1 - d)).fillna(0).round(2)


def missing_rows(source, target):
    loaded = set(map(tuple, target[KEY].values))
    return source[[tuple(k) not in loaded for k in source[KEY].values]]


def duplicate_rows(target):
    """Extra copies beyond the first occurrence of the business key."""
    return target[target.duplicated(KEY, keep="first")]


def reconcile(orders, payments):
    """Compare each order with its SUCCESS payments."""
    orders = orders.assign(expected=amount(orders))
    pay = payments.assign(amount=payments.amount.astype(float))
    ok = pay[pay.payment_status == "SUCCESS"]
    first = ok.drop_duplicates(["order_id", "amount"])
    exceptions = []

    def add(kind, order_id, expected, paid, ref):
        exceptions.append(dict(type=kind, order_id=order_id, expected=expected, paid=paid,
                               difference=round(paid - expected, 2), payment_ref=ref))

    paid_by_order = first.set_index("order_id")
    for r in orders.itertuples():
        if r.order_id not in paid_by_order.index:
            tried = pay[pay.order_id == r.order_id]
            add("MISSING", r.order_id, r.expected, 0.0, ",".join(tried.payment_id) or "none")
        else:
            row = paid_by_order.loc[[r.order_id]].iloc[0]
            if abs(row.amount - r.expected) > 0.01:
                add("MISMATCH", r.order_id, r.expected, row.amount, row.payment_id)
    for r in ok[ok.duplicated(["order_id", "amount"])].itertuples():
        add("DUPLICATE", r.order_id, 0.0, r.amount, r.payment_id)
    for r in ok[~ok.order_id.isin(orders.order_id)].itertuples():
        add("ORPHAN", r.order_id, 0.0, r.amount, r.payment_id)

    exc = pd.DataFrame(exceptions, columns=["type", "order_id", "expected", "paid",
                                            "difference", "payment_ref"])
    order_total = round(float(orders.expected.sum()), 2)
    paid_total = round(float(ok.amount.sum()), 2)
    totals = dict(orders=len(orders), successful_payments=len(ok), order_total=order_total,
                  paid_total=paid_total, variance=round(paid_total - order_total, 2))
    totals.update({k.lower(): int((exc.type == k).sum())
                   for k in ["MISSING", "MISMATCH", "DUPLICATE", "ORPHAN"]})
    return totals, exc


def _type_ok(series, kind):
    s = series[series != ""]
    if kind == "integer":
        return bool(s.str.fullmatch(r"-?\d+").all())
    if kind == "number":
        return bool(pd.to_numeric(s, errors="coerce").notna().all())
    if kind == "datetime":
        return bool(pd.to_datetime(s, errors="coerce", format="%Y-%m-%d %H:%M:%S").notna().all())
    return True


def schema_drift(df, contract, mapping):
    """Report added / removed / renamed / type-changed columns."""
    expected, actual = contract["columns"], list(df.columns)
    renamed = {old: new for old, new in mapping.items() if old in actual and new not in actual}
    return dict(
        added=[c for c in actual if c not in expected and c not in renamed],
        removed=[c for c in expected if c not in actual and c not in renamed.values()],
        renamed=renamed,
        type_changed=[c for c, t in expected.items() if c in actual and not _type_ok(df[c], t)])


def late_rows(batch, watermark, target):
    """Records at/before the watermark that the target does not yet contain."""
    old = batch[pd.to_datetime(batch.order_date) <= pd.Timestamp(watermark)]
    return missing_rows(old, target)


def quality_split(df, valid_products):
    """Return (valid rows, invalid rows with reasons, count per rule)."""
    qty = pd.to_numeric(df.quantity, errors="coerce")
    masks = {
        "invalid_date": pd.to_datetime(df.order_date, errors="coerce",
                                       format="%Y-%m-%d %H:%M:%S").isna(),
        "missing_foreign_key": (df.customer_id == "") | ~df.product_id.isin(valid_products),
        "negative_or_bad_quantity": qty.isna() | (qty <= 0)}
    bad = masks["invalid_date"] | masks["missing_foreign_key"] | masks["negative_or_bad_quantity"]
    reasons = pd.Series("", index=df.index)
    for name, m in masks.items():
        reasons[m] += name + ";"
    return df[~bad], df[bad].assign(reject_reason=reasons[bad]), {k: int(v.sum()) for k, v in masks.items()}
