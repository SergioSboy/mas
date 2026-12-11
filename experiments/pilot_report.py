"""Export a self-contained, offline view of the recorded Olist pilot."""
import argparse
import json
from pathlib import Path


STATIC = Path(__file__).resolve().parents[1] / "salesbench" / "web_static"


def write_pilot_report(directory, plan, records):
    if plan.get("phase") != "pilot":
        raise ValueError("Нужна запись пилота Olist")
    # Include only fields used by the viewer, omitting raw provider calls.
    fields = ("question", "variant", "dataset", "model", "status", "reason", "message", "sql",
              "first_rows", "rows", "report", "steps", "metrics", "demo")
    public = [dict(campaign_id=row.get("campaign_id"), task=row["task"], configuration=row["configuration"], repeat=row["repeat"],
                   assessment=row["assessment"], reference_rows=row.get("reference_rows"),
                   result={key: row["result"][key] for key in fields if key in row["result"]})
              for row in records]
    data = json.dumps(dict(plan=plan, records=public), ensure_ascii=False, allow_nan=False)
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    page = page.replace('<link rel="stylesheet" href="/app.css">',
                        '<style>' + (STATIC / "app.css").read_text(encoding="utf-8") + '</style>')
    page = page.replace('<script src="/app.js" defer></script>', '')
    page = page.replace('</body>', '<script type="application/json" id="archive">' +
                        data.replace("<", r"\u003c") + '</script>\n<script>' +
                        (STATIC / "app.js").read_text(encoding="utf-8") + '</script>\n</body>')
    target = directory / "pilot.html"
    temporary = directory / "pilot.html.tmp"
    temporary.write_text(page, encoding="utf-8")
    temporary.replace(target)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    directory = parser.parse_args().directory
    plan = json.loads((directory / "plan.json").read_text(encoding="utf-8"))
    with (directory / "runs.jsonl").open(encoding="utf-8") as stream:
        records = [json.loads(line) for line in stream if line.strip()]
    print(write_pilot_report(directory, plan, records))


if __name__ == "__main__":
    main()
