import unittest

from salesbench.evaluate import tables_equal


class EvaluatorTests(unittest.TestCase):
    def test_scalar_accepts_a_different_display_label(self):
        self.assertTrue(tables_equal(
            [{"label": "Выручка", "value": 20}],
            [{"label": "Всего", "value": 20}],
            scalar=True,
        ))

    def test_single_group_is_still_checked(self):
        self.assertFalse(tables_equal(
            [{"label": "SP", "value": 20}],
            [{"label": "RJ", "value": 20}],
        ))

    def test_order_and_null_are_handled(self):
        rows = [{"label": "SP", "value": 20}, {"label": "RJ", "value": None}]
        self.assertTrue(tables_equal(rows, list(reversed(rows))))
        self.assertFalse(tables_equal(rows, [{"label": "SP", "value": 20}, {"label": "RJ", "value": 0}]))
