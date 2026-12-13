"""Run an Olist pilot, main comparison or two independent MAS-1 ablations."""

import argparse
import csv
import json
import math
import os
import random
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, stdev

import psycopg

from salesbench.config import load_environment
from salesbench import service
from salesbench.evaluate import tables_equal
from salesbench.service import reader, run, settings_from_env, VARIANTS
from salesbench.tools import query
from .pilot_report import write_pilot_report
from .olist_dev import DEV
from .olist_holdout import EVAL


VERSION = "olist-evaluator-v2"

MAIN = tuple(
    (name, name, True, True)
    for name in VARIANTS
)

ABLATIONS = (
    ("mas1", "mas1", True, True),
    ("mas1_without_critic", "mas1", False, True),
    ("mas1_structure_only", "mas1", True, False),
)


# ============================================================
# LANGUAGE CHECK
# ============================================================

DATA_NOUN = (
    r"(?:данн\w*|сведени\w*|информаци\w*|"
    r"поле|полей|поля|таблиц\w*|запис(?:и|ей|ь))"
)

MISSING_DATA = re.compile(
    rf"\b(?:нет|без|недостаточно|отсутству\w*|не\s+(?:содерж\w*|хват\w*))\s+"
    rf"(?:(?:достаточн|доступн|нужн|соответствующ|необходим|отдельн|таки|така)\w*\s+){{0,2}}{DATA_NOUN}\b|"
    rf"(?<!в )(?<!по )\b{DATA_NOUN}\b[^,;.!?]{{0,100}}?\s+(?<!не )(?:отсутству\w*|недоступ\w*|нет|"
    rf"не\s+(?:представлен\w*|предоставлен\w*|указан\w*|фиксиру\w*|собира\w*|хран\w*))\b|"
    r"\b(?:olist|датасет\w*|набор\w*|баз[аеуы])\b[^,;.!?]{0,80}?\bне\s+"
    r"(?:содерж\w*|фиксиру\w*|учитыва\w*|отраж\w*|хран\w*)\b"
)


def disposition_matches(task, result):
    if result["status"] != task.expected_status:
        return False

    message = " ".join(
        result["message"]
        .casefold()
        .replace("ё", "е")
        .split()
    )

    if task.expected_status == "clarify":
        return all(
            word in message
            for word in task.concepts
        )

    return any(
        MISSING_DATA.search(sentence)
        and all(
            word in sentence
            for word in task.concepts
        )
        for sentence in re.split(
            r"[.!?;,\n]+",
            message
        )
    )


# ============================================================
# RESULT EVALUATION
# ============================================================

def assess(task, result, expected):
    delivered = result["status"] in (
        "answered",
        "clarify",
        "unsupported",
    )

    if task.expected_status != "answered":
        match = disposition_matches(task, result)

        return dict(
            first_candidate_success=None,
            table_correct=None,
            chart_correct=None,
            format_correct=None,
            disposition_correct=match,
            delivered=delivered,
            final_success=match,
            correct_undelivered=False,
            manual_review_needed=True,
        )

    table = tables_equal(
        result["rows"],
        expected,
        scalar=task.scalar,
    )

    first = (
        result["first_rows"] is not None
        and tables_equal(
            result["first_rows"],
            expected,
            scalar=task.scalar,
        )
    )

    interim = any(
        tables_equal(
            rows,
            expected,
            scalar=task.scalar,
        )
        for rows in result["intermediate_rows"]
    )

    chart = (
        result["report"].get("chart")
        == task.chart
    )

    format_ok = bool(
        result["report"].get("claim")
        and result["report"].get("summary")
    )

    return dict(
        first_candidate_success=first,
        table_correct=table,
        chart_correct=chart,
        format_correct=format_ok,
        disposition_correct=(
            result["status"] == "answered"
        ),
        delivered=delivered,
        final_success=(
            table
            and chart
            and format_ok
            and result["status"] == "answered"
        ),
        correct_undelivered=(
            interim
            and not (
                result["status"] == "answered"
                and table
            )
        ),
        manual_review_needed=True,
    )


# ============================================================
# SUMMARY STATISTICS
# ============================================================

def summarize(records):
    groups = defaultdict(list)

    for record in records:
        groups[record["configuration"]].append(record)

    result = {}

    for name, group in groups.items():
        metrics = [
            row["result"]["metrics"]
            for row in group
        ]

        scores = [
            row["assessment"]
            for row in group
        ]

        successes = sum(
            x["final_success"]
            for x in scores
        )

        costs = [
            m["cost"]
            for m in metrics
        ]

        lower = [
            m["known_cost"]
            for m in metrics
        ]

        total_cost = (
            sum(costs)
            if all(x is not None for x in costs)
            else None
        )

        total_lower = (
            sum(lower)
            if all(x is not None for x in lower)
            else None
        )

        times = [
            m["seconds"]
            for m in metrics
        ]

        rates = defaultdict(list)

        for row in group:
            rates[row["repeat"]].append(
                row["assessment"]["final_success"]
            )

        by_repeat = [
            mean(values)
            for values in rates.values()
        ]

        first = [
            x["first_candidate_success"]
            for x in scores
            if x["first_candidate_success"] is not None
        ]

        result[name] = dict(
            n=len(group),

            final_successes=successes,

            success_rate=successes / len(group),

            first_candidate_successes=sum(first),

            first_candidate_n=len(first),

            undelivered=sum(
                not x["delivered"]
                for x in scores
            ),

            correct_undelivered=sum(
                x["correct_undelivered"]
                for x in scores
            ),

            repeat_success_rates=by_repeat,

            repeat_rate_sd=(
                stdev(by_repeat)
                if len(by_repeat) > 1
                else None
            ),

            mean_seconds=mean(times),

            seconds_sd=(
                stdev(times)
                if len(times) > 1
                else None
            ),

            llm_calls=sum(
                m["calls"]
                for m in metrics
            ),

            sql_calls=sum(
                m["sql_calls"]
                for m in metrics
            ),

            mcp_calls=sum(
                m["mcp_calls"]
                for m in metrics
            ),

            known_input_tokens=sum(
                m["known_input_tokens"]
                for m in metrics
            ),

            known_output_tokens=sum(
                m["known_output_tokens"]
                for m in metrics
            ),

            usage_complete=all(
                m["usage_complete"]
                for m in metrics
            ),

            currency=metrics[0]["currency"],

            cost=total_cost,

            known_cost=total_lower,

            cost_per_success=(
                total_cost / successes
                if total_cost is not None and successes
                else None
            ),

            known_cost_per_success=(
                total_lower / successes
                if total_lower is not None and successes
                else None
            ),
        )

    return result


# ============================================================
# MAIN EXPERIMENT
# ============================================================

def main():
    load_environment()

    parser = argparse.ArgumentParser(
        description=__doc__
    )

    parser.add_argument(
        "--phase",
        choices=(
            "pilot",
            "main",
            "ablation",
            "full",
        ),
        default="pilot",
    )

    parser.add_argument(
        "--repeat",
        type=int,
        default=3,
    )

    parser.add_argument(
        "--seed",
        type=int,
        default=161,
    )

    parser.add_argument(
        "--execute",
        action="store_true",
        help="Opt in to paid API calls",
    )

    parser.add_argument(
        "--budget",
        type=float,
        help="Approved ceiling in configured currency",
    )

    parser.add_argument(
        "--check-gold",
        action="store_true",
    )

    parser.add_argument(
        "--out",
        type=Path,
    )

    parser.add_argument("--resume", type=Path)
    args = parser.parse_args()
    if args.resume and (not args.execute or args.out):
        parser.error("--resume requires --execute and excludes --out")

    if args.repeat < 1:
        parser.error(
            "--repeat must be positive"
        )

    settings = settings_from_env()

    # --------------------------------------------------------
    # Select tasks and configurations
    # --------------------------------------------------------

    tasks = (
        DEV
        if args.phase == "pilot"
        else EVAL
    )

    configs = (
        ABLATIONS
        if args.phase == "ablation"
        else MAIN
    )

    if args.phase == "full":
        configs = MAIN + ABLATIONS[1:]

    schedule = [
        (rep, task, config)
        for rep in range(1, args.repeat + 1)
        for task in tasks
        for config in configs
    ]

    random.Random(args.seed).shuffle(schedule)

    if args.phase == "pilot":
        smoke = (1, DEV[0], MAIN[0])

        schedule.remove(smoke)
        schedule.insert(0, smoke)

    # --------------------------------------------------------
    # Experiment plan
    # --------------------------------------------------------

    plan = dict(
        phase=args.phase,

        tasks=len(tasks),

        configurations=len(configs),

        runs=len(schedule),

        repeats=args.repeat,

        seed=args.seed,

        llm_call_limit=(
            len(schedule) * settings.max_calls
        ),

        nominal_token_limit=(
            len(schedule) * settings.max_tokens
        ),

        evaluator_version=VERSION,

        model=settings.model,

        max_calls=settings.max_calls,

        max_tokens=settings.max_tokens,

        max_output_tokens=settings.max_output_tokens,

        max_seconds=settings.max_seconds,

        max_attempts=settings.max_attempts,

        input_price=settings.input_price,

        output_price=settings.output_price,

        currency=settings.currency,
    )

    if (
        settings.input_price is not None
        and settings.output_price is not None
    ):
        plan["nominal_max_cost"] = (
            plan["nominal_token_limit"]
            * max(
                settings.input_price,
                settings.output_price,
            )
            / 1_000_000
        )

    print(
        json.dumps(
            plan,
            ensure_ascii=False,
        ),
        flush=True,
    )

    # Dry run: no paid API calls.

    if not (
        args.check_gold
        or args.execute
    ):
        return

    # --------------------------------------------------------
    # Budget validation
    # --------------------------------------------------------

    nominal_run_cost = None

    if args.execute:

        if (
            not settings.model
            or not os.getenv("OPENAI_API_KEY")
        ):
            parser.error(
                "Configure a local API key and a model "
                "before opting in"
            )

        if (
            args.budget is None
            or not math.isfinite(args.budget)
            or args.budget <= 0
        ):
            parser.error(
                "--execute requires a positive --budget "
                "in the configured currency"
            )

        if "nominal_max_cost" not in plan:
            parser.error(
                "Set both tariffs before executing "
                "a paid campaign"
            )

        if any(
            not math.isfinite(price)
            or price < 0
            for price in (
                settings.input_price,
                settings.output_price,
            )
        ):
            parser.error(
                "Tariffs must be finite and non-negative"
            )

        nominal_run_cost = (
            settings.max_tokens
            * max(
                settings.input_price,
                settings.output_price,
            )
            / 1_000_000
        )

        if nominal_run_cost > args.budget:
            parser.error(
                "Budget is insufficient "
                "for even one nominal run"
            )

        # Do not reject the entire campaign.
        # Reserve the nominal cost of each next run.

        if plan["nominal_max_cost"] > args.budget:
            print(
                "\n"
                "WARNING: Nominal campaign maximum "
                f"{plan['nominal_max_cost']:.2f} "
                f"{settings.currency} exceeds approved "
                f"budget {args.budget:.2f} "
                f"{settings.currency}. "
                "Campaign may stop early.",
                flush=True,
            )

        plan["approved_budget"] = args.budget

        plan["budget_policy"] = (
            "rolling_nominal_run_reserve"
        )

        plan["nominal_run_cost"] = nominal_run_cost

    # --------------------------------------------------------
    # Connect to Olist database
    # --------------------------------------------------------

    print(
        "\nConnecting to Olist database...",
        flush=True,
    )

    db = reader("olist")

    with psycopg.connect(
        db.dsn,
        connect_timeout=5,
    ) as conn:

        manifest = conn.execute(
            "SELECT manifest "
            "FROM olist.import_manifest"
        ).fetchone()[0]

        plan["dataset"] = dict(
            version=manifest["dataset_version"],

            files={
                name: stats["sha256"]
                for name, stats
                in manifest["tables"].items()
            },

            server_version=conn.info.server_version,
        )

    # --------------------------------------------------------
    # Gold SQL queries
    # --------------------------------------------------------

    print(
        "Executing reference SQL queries...",
        flush=True,
    )

    references = {
        task.id: query(db, task.sql)
        for task in tasks
        if task.sql
    }

    print(
        f"Reference SQL queries completed: "
        f"{len(references)}",
        flush=True,
    )

    if args.check_gold and not args.execute:

        print(
            json.dumps({
                key: len(rows)
                for key, rows
                in references.items()
            }),
            flush=True,
        )

        return

    # --------------------------------------------------------
    # Create output directory
    # --------------------------------------------------------

    def key(record):
        return (record["repeat"], record["task"], record["configuration"])

    def valid_cost(record):
        m = record["result"]["metrics"]
        c = m["cost"]
        return (m["usage_complete"] is True and isinstance(c, (int, float))
                and math.isfinite(c) and c >= 0)

    def accounting(attempts):
        known = 0.0
        reserve = 0.0
        unknown = 0
        for r in attempts:
            m = r["result"]["metrics"]
            k = m["known_cost"]
            if not isinstance(k, (int, float)) or not math.isfinite(k) or k < 0:
                raise SystemExit("Invalid known cost; reconcile manually")
            if valid_cost(r):
                known += m["cost"]
            else:
                known += k
                unknown += 1
                reserve += max(0.0, nominal_run_cost - k)
        return dict(known_cost=known, unknown_attempts=unknown,
                    total_cost=None if unknown else known,
                    additional_unknown_reserve=reserve,
                    budget_accounted=known + reserve,
                    currency=settings.currency, attempts=len(attempts))

    def save_accounting():
        data = accounting(attempts)
        data["completed_unique_runs"] = len(records)
        data["excluded_attempts"] = [
            dict(repeat=r["repeat"], task=r["task"], configuration=r["configuration"],
                 reason=r["result"]["reason"])
            for r in attempts if not valid_cost(r)
        ]
        (out / "attempt_accounting.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return data["budget_accounted"]

    expected_keys = [(rep, task.id, cfg[0]) for rep, task, cfg in schedule]
    records = []
    attempts = []
    if args.resume:
        out = args.resume
        old = json.loads((out / "plan.json").read_text(encoding="utf-8"))
        stamp = old["campaign_id"]
        plan["campaign_id"] = stamp
        if old != plan:
            raise SystemExit("Resume plan mismatch; no paid calls made")
        if (service.PROMPT_VERSION != "analysis-v3" or
                service.CONFIG_VERSION != "analysis-config-v1" or
                service.catalog.VERSION != "catalog-v1" or
                settings.endpoint.rstrip("/") != "https://polza.ai/api/v1"):
            raise SystemExit("Resume runtime version or endpoint mismatch")
        log = out / "runs.jsonl"
        raw = log.read_text(encoding="utf-8")
        if not raw.endswith("\n"):
            raise SystemExit("Incomplete log line; inspect manually")
        attempts = [json.loads(line) for line in raw.splitlines()]
        for r in attempts:
            result = r["result"]
            if (len(records) >= len(expected_keys) or key(r) != expected_keys[len(records)]
                    or r["campaign_id"] != stamp or result["model"] != settings.model
                    or result["dataset"] != "olist"
                    or result["prompt_version"] != service.PROMPT_VERSION
                    or result["catalog_version"] != service.catalog.VERSION
                    or result["config_version"] != service.CONFIG_VERSION):
                raise SystemExit("Saved record mismatch; no paid calls made")
            rep, task, cfg = schedule[len(records)]
            if (result["question"] != task.question or result["variant"] != cfg[1]
                    or result["critic"] != cfg[2] or result["semantic_catalog"] != cfg[3]):
                raise SystemExit("Saved task/config mismatch")
            if valid_cost(r):
                records.append(r)
            elif result["reason"] != "usage_unknown":
                raise SystemExit("Unknown cost with unexpected reason; inspect manually")
        backup = out / ("runs_before_resume_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ") + ".jsonl")
        with backup.open("x", encoding="utf-8") as f:
            f.write(raw)
        print(f"RESUME: {len(records)} completed, {len(schedule)-len(records)} remaining; {len(attempts)-len(records)} interrupted attempts preserved", flush=True)
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
        plan["campaign_id"] = stamp
        out = args.out or Path("results") / f"olist_{args.phase}_{stamp}"
        out.mkdir(parents=True, exist_ok=False)
        (out / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

    billed = save_accounting()

    # --------------------------------------------------------
    # Display campaign information
    # --------------------------------------------------------

    print(
        "\n" + "=" * 65,
        flush=True,
    )

    print("OLIST EXPERIMENT STARTED")
    print("=" * 65)

    print(f"Phase:             {args.phase}")
    print(f"Model:             {settings.model}")
    print(f"Tasks:             {len(tasks)}")
    print(f"Configurations:    {len(configs)}")
    print(f"Repeats:           {args.repeat}")
    print(f"Total runs:        {len(schedule)}")
    print(f"Seed:              {args.seed}")

    print(
        f"Approved budget:   "
        f"{args.budget:.2f} "
        f"{settings.currency}"
    )

    print(
        f"Nominal run cost:  "
        f"{nominal_run_cost:.4f} "
        f"{settings.currency}"
    )

    print(f"Results directory: {out.resolve()}")

    print(
        "=" * 65 + "\n",
        flush=True,
    )

    # --------------------------------------------------------
    # Execute experiment
    # --------------------------------------------------------

    with (out / "runs.jsonl").open(
        "a" if args.resume else "x",
        encoding="utf-8",
    ) as stream:

        for repeat, task, config in schedule[len(records):]:

            name, variant, critic, semantic = config

            # Check the remaining budget BEFORE a new run.

            remaining = args.budget - billed

            if remaining < nominal_run_cost:

                print(
                    "\n" + "=" * 65,
                    flush=True,
                )

                print("CAMPAIGN STOPPED: BUDGET RESERVE")

                print(
                    f"Completed: "
                    f"{len(records)}/{len(schedule)}"
                )

                print(
                    f"Total cost: "
                    f"{billed:.4f} "
                    f"{settings.currency}"
                )

                print(
                    f"Remaining budget: "
                    f"{remaining:.4f} "
                    f"{settings.currency}"
                )

                print(
                    f"Required nominal reserve: "
                    f"{nominal_run_cost:.4f} "
                    f"{settings.currency}"
                )

                print(
                    f"Partial results: {out.resolve()}"
                )

                print(
                    "=" * 65,
                    flush=True,
                )

                raise SystemExit(
                    "Insufficient remaining budget "
                    "for the next nominal run. "
                    "Partial artifacts are saved."
                )

            # Display current progress.

            print(
                f"[{len(records) + 1}/{len(schedule)}] "
                f"{name} | "
                f"{task.id} | "
                f"repeat={repeat} | "
                f"spent={billed:.4f}/"
                f"{args.budget:.2f} "
                f"{settings.currency}",
                flush=True,
            )

            # Execute the original architecture.

            result = run(
                task.question,
                variant,
                "olist",
                settings,
                critic=critic,
                semantic=semantic,
                db=db,
            )

            # Evaluate the result.

            assessment = assess(
                task,
                result,
                references.get(task.id),
            )

            record = dict(
                campaign_id=stamp,

                configuration=name,

                task=task.id,

                repeat=repeat,

                result=result,

                assessment=assessment,
            )

            if args.phase == "pilot" and task.sql:

                record["reference_rows"] = (
                    references[task.id]
                )

            # Save the complete run immediately.

            stream.write(
                json.dumps(
                    record,
                    ensure_ascii=False,
                )
                + "\n"
            )

            stream.flush()

            os.fsync(stream.fileno())
            attempts.append(record)
            if not valid_cost(record):
                billed = save_accounting()
                raise SystemExit("Campaign stopped with unknown or invalid usage cost. Partial artifacts are saved.")
            records.append(record)
            billed = save_accounting()

            # Update aggregated statistics.

            canonical = out / "runs_completed.jsonl"
            tmp = canonical.with_suffix(".tmp")
            tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
            tmp.replace(canonical)
            comparison = summarize(records)

            (out / "comparison.json").write_text(
                json.dumps(
                    comparison,
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

            with (out / "comparison.csv").open(
                "w",
                newline="",
                encoding="utf-8",
            ) as table:

                writer = csv.DictWriter(
                    table,
                    fieldnames=[
                        "configuration",
                        *next(
                            iter(comparison.values())
                        ),
                    ],
                )

                writer.writeheader()

                for configuration, metrics in comparison.items():

                    writer.writerow(
                        dict(
                            configuration=configuration,
                            **metrics,
                        )
                    )

            if args.phase == "pilot":

                write_pilot_report(
                    out,
                    plan,
                    records,
                )

            # ------------------------------------------------
            # Cost accounting
            # ------------------------------------------------

            metrics = result["metrics"]

            cost = metrics["cost"]

            if (
                cost is None
                or not math.isfinite(cost)
                or cost < 0
            ):
                raise SystemExit(
                    "Campaign stopped with unknown "
                    "or invalid usage cost. "
                    "Partial artifacts are saved."
                )

            # billed already includes all attempts and unknown reserves

            success = assessment["final_success"]

            progress = (
                100.0
                * len(records)
                / len(schedule)
            )

            print(
                f"  Status: {result['status']} | "
                f"Success: {success}",
                flush=True,
            )

            print(
                f"  Time: "
                f"{metrics['seconds']:.2f} s | "
                f"LLM calls: {metrics['calls']} | "
                f"SQL calls: {metrics['sql_calls']}",
                flush=True,
            )

            print(
                f"  Input tokens: "
                f"{metrics['known_input_tokens']} | "
                f"Output tokens: "
                f"{metrics['known_output_tokens']}",
                flush=True,
            )

            print(
                f"  Run cost: "
                f"{cost:.4f} "
                f"{settings.currency}",
                flush=True,
            )

            print(
                f"  Total cost: "
                f"{billed:.4f}/"
                f"{args.budget:.2f} "
                f"{settings.currency}",
                flush=True,
            )

            print(
                f"  Completed: "
                f"{len(records)}/{len(schedule)} "
                f"({progress:.2f}%)",
                flush=True,
            )

            print(
                "-" * 65,
                flush=True,
            )

            # Stop if the recorded budget has been reached.

            if billed > args.budget:
                raise SystemExit(
                    "Recorded campaign cost exceeded "
                    "the approved ceiling. "
                    "Partial artifacts are saved."
                )

            if (
                billed >= args.budget
                and len(records) != len(schedule)
            ):
                raise SystemExit(
                    "Campaign reached the approved ceiling. "
                    "Partial artifacts are saved."
                )

    # --------------------------------------------------------
    # Final campaign summary
    # --------------------------------------------------------

    total_successes = sum(
        record["assessment"]["final_success"]
        for record in records
    )

    total_runs = len(records)

    success_rate = (
        100.0 * total_successes / total_runs
        if total_runs
        else 0.0
    )

    total_seconds = sum(
        record["result"]["metrics"]["seconds"]
        for record in records
    )

    print(
        "\n" + "=" * 65,
        flush=True,
    )

    print("CAMPAIGN COMPLETED")
    print("Actual known cost and unknown attempts: attempt_accounting.json")
    print("=" * 65)

    print(
        f"Completed runs: "
        f"{total_runs}/{len(schedule)}"
    )

    print(
        f"Successful runs: {total_successes}"
    )

    print(
        f"Overall success rate: "
        f"{success_rate:.2f}%"
    )

    print(
        f"Budget accounted (including unknown reserve): "
        f"{billed:.4f} "
        f"{settings.currency}"
    )

    print(
        f"Remaining budget: "
        f"{args.budget - billed:.4f} "
        f"{settings.currency}"
    )

    print(
        f"Total run time: "
        f"{total_seconds / 60:.2f} minutes"
    )

    print(
        f"Results directory: {out.resolve()}"
    )

    print(
        "=" * 65,
        flush=True,
    )


if __name__ == "__main__":
    main()