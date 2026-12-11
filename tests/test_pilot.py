import json
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

from experiments.olist_dev import DEV
from experiments.olist_holdout import EVAL
from experiments.pilot_report import write_pilot_report
from experiments.run import VERSION, assess


class PilotTests(unittest.TestCase):
    def test_refusal_explains_missing_subject_data(self):
        for task, status, message, wanted in [
            (DEV[3], "unsupported", "Сведения о фактических возвратах отсутствуют.", True),
            (DEV[3], "unsupported", "В Olist нет данных о возвратах.", True),
            (DEV[3], "unsupported", "В наборе не фиксируются возвраты товара.", True),
            (EVAL[-3], "unsupported", "В Olist нет полей себестоимости.", True),
            (EVAL[-1], "unsupported", "Данные о возвратах недоступны.", True),
            (DEV[3], "unsupported", "Возвратов нет.", False),
            (DEV[3], "unsupported", "Нет возвратов в таблице.", False),
            (DEV[3], "unsupported", "В данных фактических возвратов нет.", False),
            (DEV[3], "unsupported", "Возвраты указаны. Нет данных об оплате.", False),
            (DEV[3], "unsupported", "В Olist нет данных об отменах.", False),
            (DEV[3], "answered", "Сведения о возвратах отсутствуют.", False),
            (EVAL[-2], "clarify", "По какому показателю сравнить регионы?", True),
        ]:
            with self.subTest(message=message):
                score = assess(task, dict(status=status, message=message), None)
                self.assertEqual(score["final_success"], wanted)
                self.assertTrue(score["manual_review_needed"])

    def test_correct_table_must_reach_user(self):
        gold = [dict(label="all", value=12)]
        bad = [dict(label="all", value=7)]
        for status, rows, intermediate, chart, lost in [
            ("answered", bad, [gold, bad], "bar", True),
            ("incomplete", [], [gold], "bar", True),
            ("canceled", [], [gold], "bar", True),
            ("clarify", [], [gold], "bar", True),
            ("answered", gold, [gold], "line", False),
            ("answered", gold, [bad, gold], "bar", False),
            ("answered", bad, [bad], "bar", False),
        ]:
            with self.subTest(status=status, rows=rows, chart=chart):
                result = dict(status=status, rows=rows, intermediate_rows=intermediate,
                              first_rows=intermediate[0], report=dict(chart=chart, claim=gold[0], summary="Ответ"))
                score = assess(DEV[0], result, gold)
                self.assertEqual(score["correct_undelivered"], lost)
                self.assertEqual(score["final_success"], status == "answered" and rows == gold and chart == "bar")

    def test_offline_export_preserves_records_and_versions(self):
        class Snapshot(HTMLParser):
            archive = False
            payload = None

            def handle_starttag(self, tag, attrs):
                if tag == "script":
                    self.archive = dict(attrs).get("id") == "archive"

            def handle_data(self, data):
                if self.archive:
                    self.payload = json.loads(data)

            def handle_endtag(self, tag):
                if tag == "script":
                    self.archive = False

        plan = dict(phase="pilot", evaluator_version=VERSION, runs=16)
        record = dict(configuration="mas2", task="D03", repeat=1, assessment=dict(final_success=False),
                      result=dict(message="</script> & <данные>", llm_trace=["private transport metadata"]))
        with tempfile.TemporaryDirectory() as name:
            path = write_pilot_report(Path(name), plan, [record])
            page = path.read_text()
            parser = Snapshot()
            parser.feed(page)
            self.assertEqual(parser.payload["plan"], plan)
            self.assertEqual(parser.payload["records"][0]["result"], {"message": record["result"]["message"]})
            self.assertNotIn('src="/app.js"', page)
            self.assertNotIn('href="/app.css"', page)
            self.assertNotIn("private transport metadata", page)
            self.assertFalse((Path(name) / "pilot.html.tmp").exists())
