"""Held-out evaluator. Gold SQL is never sent to the agents or the critic."""
import math
from .tools import query

# Independently formulated SQL. Order does not matter, numeric tolerance is 1e-6.
GOLD = {
 'T1': "SELECT to_char(date_trunc('month',date),'YYYY-MM') label, SUM(total) value FROM orders WHERE status='completed' GROUP BY to_char(date_trunc('month',date),'YYYY-MM')",
 'T2': "SELECT category label, SUM(quantity*price) value FROM items WHERE order_id IN (SELECT id FROM orders WHERE status='completed') GROUP BY category",
 'T3': "SELECT region label, SUM(total)*1.0/COUNT(*) value FROM customers, orders WHERE customers.id=customer_id AND status='completed' GROUP BY region",
 'T4': "SELECT region label, COUNT(*) value FROM customers WHERE id IN (SELECT customer_id FROM orders WHERE status='completed') GROUP BY region",
 'T5': "SELECT 'Всего' label, SUM(total) value FROM orders WHERE status IN ('completed')",
 'T6': "SELECT region label, AVG(CASE WHEN EXISTS(SELECT 1 FROM returns r WHERE r.order_id=o.id) THEN 1.0 ELSE 0.0 END) value FROM orders o JOIN customers c ON c.id=o.customer_id WHERE status='completed' GROUP BY region"
}


EVALUATOR_VERSION = "fixture-v2"
SCALAR_TASKS = frozenset({"T5"})


def tables_equal(actual, expected, *, scalar=False):
    """For scalar tasks compare the one numeric result without its display label."""
    if len(actual) != len(expected) or (scalar and len(expected) != 1):
        return False

    def sort_key(row):
        return (str(row["label"]), row["value"] is None, row["value"] or 0)

    def equivalent(a, b):
        if a is None or b is None:
            return a is None and b is None
        return math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-6)

    return all(
        (scalar or a["label"] == b["label"]) and equivalent(a["value"], b["value"])
        for a, b in zip(sorted(actual, key=sort_key), sorted(expected, key=sort_key))
    )


def assess(db, task, state, require_complete=False):
    expected = query(db, GOLD[task["id"]])
    numeric = tables_equal(state.get("rows", []), expected, scalar=task["id"] in SCALAR_TASKS)
    report = state.get("report", {})
    chart = report.get("chart") == task["chart"]
    report_present = bool(report.get("summary")) and bool(report.get("claim"))
    delivered = bool(state.get("completed"))
    success = numeric and chart and report_present and (delivered or not require_complete)
    return dict(
        success=success, table_correct=numeric, chart_correct=chart, report_present=report_present,
        delivered=delivered, correct_table_undelivered=numeric and not delivered, expected=expected,
    )
