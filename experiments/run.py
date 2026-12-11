"""Run an Olist pilot, main comparison or two independent MAS-1 ablations."""
import argparse
import csv
import json
import math
import os
import random
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, stdev

import psycopg

from salesbench.config import load_environment
from salesbench.evaluate import tables_equal
from salesbench.service import reader, run, settings_from_env, VARIANTS
from salesbench.tools import query
from .olist_dev import DEV
from .olist_holdout import EVAL

VERSION = "olist-evaluator-v1"
MAIN = tuple((name, name, True, True) for name in VARIANTS)
ABLATIONS = (
    ("mas1", "mas1", True, True),
    ("mas1_without_critic", "mas1", False, True),
    ("mas1_structure_only", "mas1", True, False),
)


def assess(task, result, expected):
    delivered = result["status"] in ("answered", "clarify", "unsupported")
    if task.expected_status != "answered":
        message = result["message"].lower()
        match = result["status"] == task.expected_status and all(word in message for word in task.concepts)
        return dict(first_candidate_success=None, table_correct=None, chart_correct=None, format_correct=None,
                    disposition_correct=match, delivered=delivered, final_success=match,
                    correct_undelivered=False, manual_review_needed=True)
    table = tables_equal(result["rows"], expected, scalar=task.scalar)
    first = result["first_rows"] is not None and tables_equal(result["first_rows"], expected, scalar=task.scalar)
    interim = any(tables_equal(rows, expected, scalar=task.scalar)
                  for rows in result["intermediate_rows"])
    chart = result["report"].get("chart") == task.chart
    format_ok = bool(result["report"].get("claim") and result["report"].get("summary"))
    return dict(first_candidate_success=first, table_correct=table, chart_correct=chart, format_correct=format_ok,
                disposition_correct=result["status"] == "answered", delivered=delivered,
                final_success=table and chart and format_ok and result["status"] == "answered",
                correct_undelivered=interim and not delivered, manual_review_needed=True)


def summarize(records):
    groups = defaultdict(list)
    for record in records:
        groups[record["configuration"]].append(record)
    result = {}
    for name, group in groups.items():
        metrics = [row["result"]["metrics"] for row in group]
        scores = [row["assessment"] for row in group]
        successes = sum(x["final_success"] for x in scores)
        costs = [m["cost"] for m in metrics]
        lower = [m["known_cost"] for m in metrics]
        total_cost = sum(costs) if all(x is not None for x in costs) else None
        total_lower = sum(lower) if all(x is not None for x in lower) else None
        times = [m["seconds"] for m in metrics]
        rates = defaultdict(list)
        for row in group:
            rates[row["repeat"]].append(row["assessment"]["final_success"])
        by_repeat = [mean(values) for values in rates.values()]
        first = [x["first_candidate_success"] for x in scores if x["first_candidate_success"] is not None]
        result[name] = dict(
            n=len(group), final_successes=successes, success_rate=successes / len(group),
            first_candidate_successes=sum(first), first_candidate_n=len(first),
            undelivered=sum(not x["delivered"] for x in scores),
            correct_undelivered=sum(x["correct_undelivered"] for x in scores),
            repeat_success_rates=by_repeat, repeat_rate_sd=stdev(by_repeat) if len(by_repeat) > 1 else None,
            mean_seconds=mean(times), seconds_sd=stdev(times) if len(times) > 1 else None,
            llm_calls=sum(m["calls"] for m in metrics), sql_calls=sum(m["sql_calls"] for m in metrics),
            mcp_calls=sum(m["mcp_calls"] for m in metrics),
            known_input_tokens=sum(m["known_input_tokens"] for m in metrics),
            known_output_tokens=sum(m["known_output_tokens"] for m in metrics),
            usage_complete=all(m["usage_complete"] for m in metrics),
            currency=metrics[0]["currency"], cost=total_cost, known_cost=total_lower,
            cost_per_success=total_cost / successes if total_cost is not None and successes else None,
            known_cost_per_success=total_lower / successes if total_lower is not None and successes else None,
        )
    return result


def main():
    load_environment()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("pilot", "main", "ablation", "full"), default="pilot")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--seed", type=int, default=161)
    parser.add_argument("--execute", action="store_true", help="Opt in to paid API calls")
    parser.add_argument("--budget", type=float, help="Approved ceiling in configured currency")
    parser.add_argument("--check-gold", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    settings = settings_from_env()
    tasks = DEV if args.phase == "pilot" else EVAL
    configs = ABLATIONS if args.phase == "ablation" else MAIN
    if args.phase == "full":
        configs = MAIN + ABLATIONS[1:]
    schedule = [(rep, task, config) for rep in range(1, args.repeat + 1)
                for task in tasks for config in configs]
    random.Random(args.seed).shuffle(schedule)
    if args.phase == "pilot":
        smoke = (1, DEV[0], MAIN[0])
        schedule.remove(smoke)
        schedule.insert(0, smoke)
    plan = dict(phase=args.phase, tasks=len(tasks), configurations=len(configs), runs=len(schedule),
                repeats=args.repeat, seed=args.seed, llm_call_limit=len(schedule)*settings.max_calls,
                nominal_token_limit=len(schedule)*settings.max_tokens, evaluator_version=VERSION,
                model=settings.model, max_calls=settings.max_calls, max_tokens=settings.max_tokens,
                max_output_tokens=settings.max_output_tokens, max_seconds=settings.max_seconds,
                max_attempts=settings.max_attempts, input_price=settings.input_price,
                output_price=settings.output_price, currency=settings.currency)
    if settings.input_price is not None and settings.output_price is not None:
        plan["nominal_max_cost"] = plan["nominal_token_limit"] * max(
            settings.input_price, settings.output_price
        ) / 1_000_000
    print(json.dumps(plan, ensure_ascii=False))
    if not (args.check_gold or args.execute):
        return
    if args.execute:
        if not settings.model or not os.getenv("OPENAI_API_KEY"):
            parser.error("Configure a local API key and a model before opting in")
        if args.budget is None or not math.isfinite(args.budget) or args.budget <= 0:
            parser.error("--execute requires a positive --budget in the configured currency")
        if "nominal_max_cost" not in plan:
            parser.error("Set both tariffs before executing a paid campaign")
        if plan["nominal_max_cost"] > args.budget:
            parser.error("Nominal campaign maximum exceeds --budget")
        plan["approved_budget"] = args.budget
    db = reader("olist")
    with psycopg.connect(db.dsn, connect_timeout=5) as conn:
        manifest = conn.execute("SELECT manifest FROM olist.import_manifest").fetchone()[0]
        plan["dataset"] = dict(version=manifest["dataset_version"], files={
            name: stats["sha256"] for name, stats in manifest["tables"].items()
        }, server_version=conn.info.server_version)
    references = {task.id: query(db, task.sql) for task in tasks if task.sql}
    if args.check_gold and not args.execute:
        print(json.dumps({key: len(rows) for key, rows in references.items()}))
        return
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    out = args.out or Path("results") / f"olist_{args.phase}_{stamp}"
    out.mkdir(parents=True, exist_ok=False)
    (out / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2))
    records = []
    billed = 0.0
    with (out / "runs.jsonl").open("x", encoding="utf-8") as stream:
        for repeat, task, (name, variant, critic, semantic) in schedule:
            result = run(task.question, variant, "olist", settings, critic=critic, semantic=semantic, db=db)
            assessment = assess(task, result, references.get(task.id))
            record = dict(configuration=name, task=task.id, repeat=repeat, result=result, assessment=assessment)
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            stream.flush()
            records.append(record)
            comparison = summarize(records)
            (out / "comparison.json").write_text(json.dumps(comparison, ensure_ascii=False, indent=2))
            with (out / "comparison.csv").open("w", newline="", encoding="utf-8") as table:
                writer = csv.DictWriter(table, fieldnames=["configuration", *next(iter(comparison.values()))])
                writer.writeheader()
                for configuration, metrics in comparison.items():
                    writer.writerow(dict(configuration=configuration, **metrics))
            print(name, task.id, repeat, result["status"], flush=True)
            cost = result["metrics"]["cost"]
            if cost is None:
                raise SystemExit("Campaign stopped with unknown usage. Partial artifacts are saved.")
            billed += cost
            if billed >= args.budget and len(records) != len(schedule):
                raise SystemExit("Campaign reached the approved ceiling. Partial artifacts are saved.")


if __name__ == "__main__":
    main()
