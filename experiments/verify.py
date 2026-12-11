"""Cross-check selected reference queries independently against the raw CSV."""
import argparse
import csv
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

from salesbench.catalog import allowed_tables
from salesbench.config import load_environment
from salesbench.olist import filename
from salesbench.service import reader
from salesbench.sql_guard import validate
from salesbench.tools import query
from .olist_dev import DEV
from .olist_holdout import EVAL


def records(data, table):
    with (data / filename(table)).open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def independently(data):
    customers = {row["customer_id"]: row["customer_unique_id"] for row in records(data, "customers")}
    orders = {row["order_id"]: row for row in records(data, "orders")}
    delivered = {key: row for key, row in orders.items() if row["order_status"] == "delivered"}
    canceled_q1 = sum(orders[key]["order_status"] == "canceled" and
                      "2018-01-01" <= orders[key]["order_purchase_timestamp"] < "2018-04-01" for key in orders)
    buyers = Counter(customers[row["customer_id"]] for row in delivered.values())
    item_count = Counter(row["order_id"] for row in records(data, "order_items"))
    credit = set()
    paid = Decimal(0)
    for row in records(data, "order_payments"):
        key = row["order_id"]
        if row["payment_type"] == "credit_card":
            credit.add(key)
        if key in delivered and item_count[key] >= 2:
            paid += Decimal(row["payment_value"])
    good_reviews = {row["order_id"] for row in records(data, "order_reviews") if row["review_score"] == "5"}
    eligible = delivered.keys() & good_reviews & credit
    revenue = sum(Decimal(row["price"]) for row in records(data, "order_items") if row["order_id"] in eligible)
    return {
        "D01": len(orders), "E01": canceled_q1, "E04": sum(count >= 2 for count in buyers.values()),
        "E11": paid, "E12": revenue,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    load_environment()
    db = reader("olist")
    independent = independently(args.data)
    checks = {}
    for task in (*DEV, *EVAL):
        if not task.sql:
            continue
        statement = validate(task.sql, db.schema, allowed_tables("olist"))
        result = query(db, statement, guarded=True)
        checks[task.id] = dict(rows=len(result))
        if task.id in independent:
            expected = independent[task.id]
            actual = Decimal(str(result[0]["value"]))
            if actual != expected:
                raise ValueError(f"{task.id}: CSV cross-check did not match")
            checks[task.id]["independent_csv_match"] = True
    print(json.dumps(checks, indent=2))


if __name__ == "__main__":
    main()
