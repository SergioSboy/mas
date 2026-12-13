"""Offline diagnostic replay. Never calls a model or edits original traces."""
import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from pglast import scan
from pglast.parser import ParseError, parse_sql_json
from salesbench.catalog import allowed_tables
from salesbench.config import load_environment
from salesbench.evaluate import tables_equal
from salesbench.service import reader
from salesbench.sql_guard import validate
from salesbench.tools import query
from experiments.olist_holdout import EVAL


def repair_alias(sql):
    # Scanner distinguishes keywords from strings, quoted identifiers and comments.
    tokens = list(scan(sql))
    words = [sql[t.start:t.end + 1] for t in tokens]
    if any(w.lower() == 'ord_d' or w.lower() == '"ord_d"' for w in words):
        raise ValueError('ord_d already present; manual review required')
    positions = []
    declarations = 0
    for i, (t, w) in enumerate(zip(tokens, words)):
        if t.name != 'DO':
            continue
        if w.lower() != 'do':
            raise ValueError('Unexpected scanner offset')
        prev = i - 1
        if prev >= 0 and words[prev].lower() == 'as':
            prev -= 1
        declaration = prev >= 0 and bool(re.fullmatch(r'delivered_orders(?:_\w+)?', words[prev], re.I))
        reference = i + 1 < len(words) and words[i + 1] == '.'
        if not (declaration or reference):
            raise ValueError('Ambiguous DO token; manual review required')
        declarations += int(declaration)
        positions.append((t.start, t.end + 1))
    if not declarations or not positions:
        raise ValueError('No supported alias declaration')
    for start, end in reversed(positions):
        sql = sql[:start] + 'ord_d' + sql[end:]
    return sql


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('traces', type=Path)
    p.add_argument('--out', type=Path, required=True)
    a = p.parse_args()
    if a.out.exists():
        p.error('Output already exists; choose a new directory')
    raw = a.traces.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    runs = [json.loads(line) for line in raw.splitlines() if line.strip()]
    keys = {(r['configuration'], r['task'], r['repeat']) for r in runs}
    if len(runs) != 288 or len(keys) != 288:
        p.error('Expected 288 unique canonical runs')
    load_environment()
    db = reader('olist')
    tables = allowed_tables('olist')
    tasks = {t.id: t for t in EVAL}
    gold = {t.id: query(db, validate(t.sql, db.schema, tables), guarded=True) for t in EVAL if t.sql}
    a.out.mkdir(parents=True)
    counts = Counter()
    with (a.out / 'attempts.jsonl').open('x', encoding='utf-8') as out:
        for r in runs:
            for index, step in enumerate(r['result']['steps']):
                if step.get('kind') != 'sql' or step.get('error') != 'ParseError':
                    continue
                counts['historical_parse_errors'] += 1
                original = step['sql']
                rec = dict(configuration=r['configuration'], task=r['task'], repeat=r['repeat'], step=index, original_sql=original)
                stage = 'original_parse'
                try:
                    try:
                        parse_sql_json(original)
                    except ParseError as exc:
                        rec['parser_error'] = str(exc)
                        if not re.search(r'\bat or near\s+"do"', str(exc), re.I):
                            rec['status'] = 'other_parse_error'
                        else:
                            counts['parser_near_do'] += 1
                            stage = 'alias_repair'
                            fixed = repair_alias(original)
                            rec['diagnostic_sql'] = fixed
                            stage = 'guard'
                            statement = validate(fixed, db.schema, tables)
                            counts['guard_passed'] += 1
                            stage = 'query'
                            rows = query(db, statement, guarded=True)
                            counts['returned_rows'] += 1
                            rec['rows'] = rows
                            stage = 'comparison'
                            if r['task'] in gold:
                                rec['table_correct'] = tables_equal(rows, gold[r['task']], scalar=tasks[r['task']].scalar)
                                counts['gold_matches'] += int(rec['table_correct'])
                            else:
                                rec['table_correct'] = None
                            rec['status'] = 'returned_rows'
                    else:
                        rec['status'] = 'original_now_parses'
                except Exception as exc:
                    rec.update(status=stage + '_failed', error_type=type(exc).__name__, error=str(exc)[:500])
                counts[rec['status']] += 1 if rec['status'] != 'returned_rows' else 0
                out.write(json.dumps(rec, ensure_ascii=False) + '\n')
                out.flush()
                print(counts['historical_parse_errors'], r['task'], rec['status'], flush=True)
    if hashlib.sha256(a.traces.read_bytes()).hexdigest() != digest:
        raise RuntimeError('Source changed during replay')
    summary = dict(source_sha256=digest, runs=len(runs), counts=dict(counts), model_calls=0)
    (a.out / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
