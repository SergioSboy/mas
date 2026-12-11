"""Transactional import of the nine original Olist CSV files."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path

import psycopg
from psycopg import sql

from .config import load_environment

SOURCE = "olistbr/brazilian-ecommerce"
IMPORT_VERSION = "olist-import-v1"
TYPES = {"s": "text", "i": "integer", "n": "numeric", "t": "timestamp"}
TABLES = {
    "customers": ("customer_id customer_unique_id customer_zip_code_prefix customer_city customer_state", "sssss", "customer_id"),
    "geolocation": ("geolocation_zip_code_prefix geolocation_lat geolocation_lng geolocation_city geolocation_state", "snnss", ""),
    "orders": ("order_id customer_id order_status order_purchase_timestamp order_approved_at order_delivered_carrier_date order_delivered_customer_date order_estimated_delivery_date", "sssttttt", "order_id"),
    "order_items": ("order_id order_item_id product_id seller_id shipping_limit_date price freight_value", "sisstnn", "order_id order_item_id"),
    "order_payments": ("order_id payment_sequential payment_type payment_installments payment_value", "sisin", "order_id payment_sequential"),
    "order_reviews": ("review_id order_id review_score review_comment_title review_comment_message review_creation_date review_answer_timestamp", "ssisstt", ""),
    "products": ("product_id product_category_name product_name_lenght product_description_lenght product_photos_qty product_weight_g product_length_cm product_height_cm product_width_cm", "ssiiiiiii", "product_id"),
    "sellers": ("seller_id seller_zip_code_prefix seller_city seller_state", "ssss", "seller_id"),
    "product_category_name_translation": ("product_category_name product_category_name_english", "ss", "product_category_name"),
}
LINKS = (
    ("orders", "customer_id", "customers", "customer_id"),
    ("order_items", "order_id", "orders", "order_id"),
    ("order_items", "product_id", "products", "product_id"),
    ("order_items", "seller_id", "sellers", "seller_id"),
    ("order_payments", "order_id", "orders", "order_id"),
    ("order_reviews", "order_id", "orders", "order_id"),
    ("products", "product_category_name", "product_category_name_translation", "product_category_name"),
)


def filename(table):
    if table == "product_category_name_translation":
        return table + ".csv"
    return f"olist_{table}_dataset.csv"


def load_table(db, folder, table, spec):
    columns, types, key = spec
    names = columns.split()
    ident = sql.Identifier(table)
    path = folder / filename(table)
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source)
        if next(reader, None) != names:
            raise ValueError(f"{path.name}: unexpected header")
        if len(types) != len(names):
            raise ValueError(f"{table}: incomplete type specification")
        fields = [sql.SQL("{} {}").format(sql.Identifier(name), sql.SQL(TYPES[kind]))
                  for name, kind in zip(names, types)]
        db.execute(sql.SQL("CREATE TABLE {} ({})").format(ident, sql.SQL(", ").join(fields)))
        blanks = dict.fromkeys(names, 0)
        rows = 0
        with db.cursor().copy(sql.SQL("COPY {} FROM STDIN").format(ident)) as copy:
            for row in reader:
                if len(row) != len(names):
                    raise ValueError(f"{path.name}: invalid record {reader.line_num}")
                for name, value in zip(names, row):
                    blanks[name] += value == ""
                copy.write_row([None if value == "" else value for value in row])
                rows += 1
        if not rows:
            raise ValueError(f"{path.name}: empty file")
    grouped_columns = sql.SQL(", ").join(map(sql.Identifier, key.split() or names))
    duplicates = db.execute(sql.SQL(
        "SELECT coalesce(sum(n - 1),0) FROM "
        "(SELECT count(*) n FROM {} GROUP BY {}) g"
    ).format(ident, grouped_columns)).fetchone()[0]
    if key:
        if duplicates or any(blanks[name] for name in key.split()):
            raise ValueError(f"{path.name}: duplicate or missing key")
        db.execute(sql.SQL("ALTER TABLE {} ADD PRIMARY KEY ({})").format(ident, grouped_columns))
    dates = {}
    for name, kind in zip(names, types):
        if kind == "t":
            column = sql.Identifier(name)
            lo, hi = db.execute(sql.SQL("SELECT min({}), max({}) FROM {}").format(column, column, ident)).fetchone()
            dates[name] = [value.isoformat() if value is not None else None for value in (lo, hi)]
    return dict(file=path.name, sha256=digest.hexdigest(), rows=rows, missing=blanks,
                duplicate_rows_or_keys=int(duplicates), timestamp_ranges=dates)


def profile(db):
    checks = {
        "distinct_customers": "SELECT count(DISTINCT customer_unique_id) FROM customers",
        "reviews_repeated_ids": "SELECT count(review_id) - count(DISTINCT review_id) FROM order_reviews",
        "reviews_extra_per_order": "SELECT count(order_id) - count(DISTINCT order_id) FROM order_reviews",
        "zip_extra_observations": """
            SELECT count(geolocation_zip_code_prefix) -
            count(DISTINCT geolocation_zip_code_prefix) FROM geolocation""",
        "delivered_without_customer_timestamp": """
            SELECT count(*) FROM orders WHERE order_status='delivered' AND order_delivered_customer_date IS NULL""",
        "delivered_before_purchase": """
            SELECT count(*) FROM orders WHERE order_delivered_customer_date < order_purchase_timestamp""",
        "estimated_before_purchase_date": """
            SELECT count(*) FROM orders WHERE order_estimated_delivery_date::date < order_purchase_timestamp::date""",
        "approval_before_purchase": """
            SELECT count(*) FROM orders WHERE order_approved_at < order_purchase_timestamp""",
    }
    return {name: db.execute(statement).fetchone()[0] for name, statement in checks.items()}


def import_olist(dsn, folder, version, reader):
    manifest = dict(source=SOURCE, dataset_version=version, importer=IMPORT_VERSION, tables={}, orphan_rows={})
    with psycopg.connect(dsn, connect_timeout=5) as db:
        db.execute("SELECT pg_advisory_xact_lock(hashtext('salesbench:olist:import'))")
        existing = db.execute("SELECT to_regnamespace('olist')").fetchone()[0]
        if existing:
            managed = db.execute("SELECT to_regclass('olist.import_manifest')").fetchone()[0]
            if not managed:
                raise ValueError("Existing olist schema is not managed by the importer")
            previous = db.execute("SELECT manifest FROM olist.import_manifest").fetchone()
            if not previous or previous[0].get("importer") != IMPORT_VERSION:
                raise ValueError("Existing Olist schema uses an incompatible importer")
            relations = sql.SQL(", ").join(
                sql.Identifier("olist", name) for name in (*TABLES, "import_manifest")
            )
            db.execute(sql.SQL("DROP TABLE {}").format(relations))
        else:
            db.execute("CREATE SCHEMA olist")
        db.execute("SET LOCAL search_path TO olist, pg_catalog")
        db.execute("SET LOCAL DateStyle TO 'ISO, YMD'")
        for table, spec in TABLES.items():
            manifest["tables"][table] = load_table(db, folder, table, spec)
        for child, field, parent, target in LINKS:
            c, f, p, t = map(sql.Identifier, (child, field, parent, target))
            statement = sql.SQL(
                "SELECT count(*) FROM {} c WHERE c.{} IS NOT NULL AND "
                "NOT EXISTS (SELECT 1 FROM {} p WHERE p.{} = c.{})"
            ).format(c, f, p, t, f)
            manifest["orphan_rows"][f"{child}.{field} → {parent}.{target}"] = db.execute(statement).fetchone()[0]
            db.execute(sql.SQL("CREATE INDEX ON {} ({})").format(c, f))
        manifest["data_quality"] = profile(db)
        db.execute("CREATE TABLE import_manifest (manifest jsonb NOT NULL)")
        db.execute("INSERT INTO import_manifest VALUES (%s::jsonb)", (json.dumps(manifest),))
        role = sql.Identifier(reader)
        db.execute(sql.SQL("GRANT USAGE ON SCHEMA olist TO {}").format(role))
        tables = sql.SQL(", ").join(sql.Identifier("olist", name) for name in TABLES)
        db.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(tables, role))
        db.execute(sql.SQL("GRANT SELECT ON olist.import_manifest TO {}").format(role))
    return manifest


def main():
    load_environment()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--version", required=True, help="Olist version on Kaggle")
    parser.add_argument("--reader", default="salesbench_reader")
    args = parser.parse_args()
    dsn = os.getenv("OLIST_ADMIN_URL")
    if not dsn:
        parser.error("Set OLIST_ADMIN_URL for the import database")
    print(json.dumps(import_olist(dsn, args.folder, args.version, args.reader), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
