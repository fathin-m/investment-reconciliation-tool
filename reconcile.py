"""Reconcile internal investment transactions against a custodian statement.

Compares the bank's own transaction records with the statement received from
the custodian, finds every difference ("break"), classifies it, gives it a
priority and a suggested next step, and writes the result to a report.

Usage:
    python reconcile.py
    python reconcile.py --internal data/internal_transactions.csv \
                        --custodian data/custodian_statement.csv \
                        --output reports --tolerance 0.01
"""

import argparse
from pathlib import Path

import pandas as pd

KEY = "transaction_id"

# The custodian uses its own column names and codes; map them to ours.
CUSTODIAN_COLUMNS = {
    "TradeRef": "transaction_id",
    "TradeDate": "trade_date",
    "SettleDate": "settlement_date",
    "Account": "account_id",
    "ISIN": "isin",
    "Direction": "side",
    "Qty": "quantity",
    "Price": "price",
    "Ccy": "currency",
    "NetAmount": "amount",
}
CUSTODIAN_SIDE_CODES = {"B": "BUY", "S": "SELL"}

# Field that differs -> break type. Several fields share one type.
FIELD_BREAK_TYPES = {
    "quantity": "QUANTITY_MISMATCH",
    "price": "PRICE_MISMATCH",
    "amount": "AMOUNT_MISMATCH",
    "settlement_date": "SETTLEMENT_DATE_MISMATCH",
    "trade_date": "TRADE_DATE_MISMATCH",
    "side": "STATIC_DATA_MISMATCH",
    "account_id": "STATIC_DATA_MISMATCH",
    "isin": "STATIC_DATA_MISMATCH",
    "currency": "STATIC_DATA_MISMATCH",
}

# Break type -> (priority, suggested next step for the operations team).
BREAK_RULES = {
    "MISSING_AT_CUSTODIAN": (
        "HIGH",
        "Check whether the order was sent to the custodian, or was rejected or cancelled.",
    ),
    "MISSING_INTERNALLY": (
        "HIGH",
        "Trade exists at the custodian only: check for a failed booking or a manual trade.",
    ),
    "DUPLICATE": (
        "HIGH",
        "Same transaction reported twice: ask the source to confirm and remove the double booking.",
    ),
    "QUANTITY_MISMATCH": (
        "HIGH",
        "Check for a partial fill or a booking error; the client position may be wrong.",
    ),
    "STATIC_DATA_MISMATCH": (
        "HIGH",
        "Account, instrument, side or currency differs: correct the booking before settlement.",
    ),
    "PRICE_MISMATCH": (
        "MEDIUM",
        "Compare the execution price with the broker confirmation.",
    ),
    "AMOUNT_MISMATCH": (
        "MEDIUM",
        "Quantity and price agree: check fees, taxes or rounding in the net amount.",
    ),
    "SETTLEMENT_DATE_MISMATCH": (
        "MEDIUM",
        "Check for a settlement delay or a wrong settlement cycle; inform the client if late.",
    ),
    "TRADE_DATE_MISMATCH": (
        "LOW",
        "Check the booking date; usually a late booking with no impact on the position.",
    ),
}
PRIORITY_ORDER = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}

REPORT_COLUMNS = [
    "transaction_id",
    "break_type",
    "priority",
    "field",
    "internal_value",
    "custodian_value",
    "currency",
    "amount_difference",
    "suggested_action",
]


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #
def load_internal(path):
    """Read the bank's own transaction records (ISO dates)."""
    df = pd.read_csv(path, dtype={KEY: str, "account_id": str, "isin": str})
    for col in ("trade_date", "settlement_date"):
        df[col] = pd.to_datetime(df[col], format="%Y-%m-%d")
    return df


def load_custodian(path):
    """Read the custodian statement and convert it to our column names and codes."""
    df = pd.read_csv(path, dtype={"TradeRef": str, "Account": str, "ISIN": str})
    df = df.rename(columns=CUSTODIAN_COLUMNS)
    df["side"] = df["side"].map(CUSTODIAN_SIDE_CODES).fillna(df["side"])
    for col in ("trade_date", "settlement_date"):
        df[col] = pd.to_datetime(df[col], format="%d-%m-%Y")
    return df


# --------------------------------------------------------------------------- #
# Reconciliation
# --------------------------------------------------------------------------- #
def _break(transaction_id, break_type, field="", internal_value="",
           custodian_value="", currency="", amount_difference=0.0):
    priority, action = BREAK_RULES[break_type]
    return {
        "transaction_id": transaction_id,
        "break_type": break_type,
        "priority": priority,
        "field": field,
        "internal_value": _fmt(internal_value),
        "custodian_value": _fmt(custodian_value),
        "currency": currency,
        "amount_difference": round(float(amount_difference), 2),
        "suggested_action": action,
    }


def _fmt(value):
    if isinstance(value, pd.Timestamp):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, float):
        # The outer merge turns whole numbers into floats (50 -> 50.0); undo that.
        return "" if pd.isna(value) else f"{value:g}"
    return "" if pd.isna(value) else str(value)


def find_duplicates(df, source):
    """Return break rows for transaction ids that appear more than once."""
    dupes = df[df.duplicated(KEY, keep="first")]
    return [
        _break(row[KEY], "DUPLICATE", field=KEY,
               internal_value=row[KEY] if source == "internal" else "",
               custodian_value=row[KEY] if source == "custodian" else "",
               currency=row["currency"], amount_difference=row["amount"])
        for _, row in dupes.iterrows()
    ]


def _differs(field, a, b, tolerance):
    if field == "amount":
        return abs(a - b) > tolerance + 1e-9
    if field == "price":
        return abs(a - b) > 1e-9
    return a != b


def compare_matched(row, tolerance):
    """Compare one transaction that exists on both sides; return its breaks."""
    breaks = []
    differing = [f for f in FIELD_BREAK_TYPES
                 if _differs(f, row[f + "_int"], row[f + "_cus"], tolerance)]
    amount_diff = row["amount_cus"] - row["amount_int"]

    for field in differing:
        # If quantity or price already explains the amount difference,
        # report the cause, not the symptom.
        if field == "amount" and ({"quantity", "price"} & set(differing)):
            continue
        explains_amount = field in ("quantity", "price", "amount")
        breaks.append(_break(
            row[KEY], FIELD_BREAK_TYPES[field], field=field,
            internal_value=row[field + "_int"],
            custodian_value=row[field + "_cus"],
            currency=row["currency_int"],
            amount_difference=amount_diff if explains_amount else 0.0,
        ))
    return breaks


def reconcile(internal, custodian, tolerance=0.01):
    """Reconcile two sets of transactions.

    Returns (breaks, stats): a DataFrame with one row per break, sorted by
    priority, and a dict with the counts used in the summary.
    """
    breaks = find_duplicates(internal, "internal") + find_duplicates(custodian, "custodian")

    merged = internal.drop_duplicates(KEY).merge(
        custodian.drop_duplicates(KEY), on=KEY, how="outer",
        suffixes=("_int", "_cus"), indicator=True,
    )

    for _, row in merged.iterrows():
        if row["_merge"] == "left_only":
            breaks.append(_break(row[KEY], "MISSING_AT_CUSTODIAN",
                                 internal_value=row["amount_int"],
                                 currency=row["currency_int"],
                                 amount_difference=row["amount_int"]))
        elif row["_merge"] == "right_only":
            breaks.append(_break(row[KEY], "MISSING_INTERNALLY",
                                 custodian_value=row["amount_cus"],
                                 currency=row["currency_cus"],
                                 amount_difference=row["amount_cus"]))
        else:
            breaks.extend(compare_matched(row, tolerance))

    report = pd.DataFrame(breaks, columns=REPORT_COLUMNS)
    if not report.empty:
        report = (report
                  .assign(_order=report["priority"].map(PRIORITY_ORDER))
                  .sort_values(["_order", "transaction_id", "break_type"])
                  .drop(columns="_order")
                  .reset_index(drop=True))

    ids_with_breaks = set(report["transaction_id"])
    stats = {
        "internal_records": len(internal),
        "custodian_records": len(custodian),
        "unique_transactions": len(merged),
        "matched": len(merged) - len(ids_with_breaks),
        "with_breaks": len(ids_with_breaks),
        "tolerance": tolerance,
    }
    return report, stats


# --------------------------------------------------------------------------- #
# Reporting
# --------------------------------------------------------------------------- #
def build_summary(report, stats):
    lines = [
        "INVESTMENT TRANSACTION RECONCILIATION",
        "=" * 40,
        f"Internal records       : {stats['internal_records']}",
        f"Custodian records      : {stats['custodian_records']}",
        f"Unique transactions    : {stats['unique_transactions']}",
        f"Fully matched          : {stats['matched']}",
        f"With one or more breaks: {stats['with_breaks']}",
        f"Amount tolerance       : {stats['tolerance']:.2f}",
        "",
    ]
    if report.empty:
        lines.append("No breaks found. Both sources agree.")
        return "\n".join(lines)

    lines.append("Breaks by priority and type:")
    counts = report.groupby(["priority", "break_type"]).size().reset_index(name="count")
    counts = counts.sort_values(["priority"], key=lambda s: s.map(PRIORITY_ORDER))
    for _, row in counts.iterrows():
        lines.append(f"  {row['priority']:<7} {row['break_type']:<26} {row['count']}")

    lines.append("")
    lines.append("Amount at risk (absolute differences):")
    at_risk = report.assign(abs_diff=report["amount_difference"].abs()) \
                    .groupby("currency")["abs_diff"].sum()
    for currency, total in at_risk[at_risk > 0].items():
        lines.append(f"  {currency} {total:,.2f}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    here = Path(__file__).parent
    parser.add_argument("--internal", default=here / "data" / "internal_transactions.csv")
    parser.add_argument("--custodian", default=here / "data" / "custodian_statement.csv")
    parser.add_argument("--output", default=here / "reports")
    parser.add_argument("--tolerance", type=float, default=0.01,
                        help="Accepted difference in net amount (default 0.01)")
    args = parser.parse_args()

    report, stats = reconcile(load_internal(args.internal),
                              load_custodian(args.custodian),
                              tolerance=args.tolerance)
    summary = build_summary(report, stats)

    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    report.to_csv(out / "breaks.csv", index=False)
    (out / "summary.txt").write_text(summary + "\n", encoding="utf-8")

    print(summary)
    print(f"\nBreak report written to {out / 'breaks.csv'}")


if __name__ == "__main__":
    main()
