"""Tests for reconcile.py, one per acceptance criterion in the README.

Run with:  python -m unittest -v
"""

import unittest
from pathlib import Path

from reconcile import load_custodian, load_internal, reconcile

DATA = Path(__file__).parent / "data"


class ReconciliationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report, cls.stats = reconcile(
            load_internal(DATA / "internal_transactions.csv"),
            load_custodian(DATA / "custodian_statement.csv"),
            tolerance=0.01,
        )

    def breaks_for(self, transaction_id):
        return self.report[self.report["transaction_id"] == transaction_id]

    # Story 1: find missing transactions
    def test_transaction_missing_at_custodian_is_reported(self):
        rows = self.breaks_for("T1012")
        self.assertEqual(rows["break_type"].tolist(), ["MISSING_AT_CUSTODIAN"])
        self.assertEqual(rows["amount_difference"].iloc[0], 1857.00)

    def test_transaction_missing_internally_is_reported(self):
        rows = self.breaks_for("T1019")
        self.assertEqual(rows["break_type"].tolist(), ["MISSING_INTERNALLY"])

    def test_duplicate_is_reported_once(self):
        rows = self.breaks_for("T1015")
        self.assertEqual(rows["break_type"].tolist(), ["DUPLICATE"])

    # Story 2: find differences in matched transactions
    def test_quantity_mismatch_reports_cause_not_amount(self):
        rows = self.breaks_for("T1004")
        self.assertEqual(rows["break_type"].tolist(), ["QUANTITY_MISMATCH"])
        self.assertEqual(rows["internal_value"].iloc[0], "50")
        self.assertEqual(rows["custodian_value"].iloc[0], "40")
        self.assertEqual(rows["amount_difference"].iloc[0], -984.00)

    def test_price_mismatch_is_reported(self):
        rows = self.breaks_for("T1007")
        self.assertEqual(rows["break_type"].tolist(), ["PRICE_MISMATCH"])

    def test_settlement_date_mismatch_is_reported(self):
        rows = self.breaks_for("T1009")
        self.assertEqual(rows["break_type"].tolist(), ["SETTLEMENT_DATE_MISMATCH"])
        self.assertEqual(rows["custodian_value"].iloc[0], "2026-12-09")

    def test_custodian_formats_are_normalised(self):
        # Custodian uses B/S and DD-MM-YYYY; matched rows must not break on that.
        self.assertTrue(self.breaks_for("T1001").empty)

    # Story 3: tolerance for rounding differences
    def test_difference_within_tolerance_is_matched(self):
        self.assertTrue(self.breaks_for("T1016").empty)

    def test_difference_above_tolerance_is_a_break(self):
        report, _ = reconcile(
            load_internal(DATA / "internal_transactions.csv"),
            load_custodian(DATA / "custodian_statement.csv"),
            tolerance=0.0,
        )
        rows = report[report["transaction_id"] == "T1016"]
        self.assertEqual(rows["break_type"].tolist(), ["AMOUNT_MISMATCH"])

    # Story 4: prioritised report
    def test_report_is_sorted_by_priority(self):
        order = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
        ranks = self.report["priority"].map(order).tolist()
        self.assertEqual(ranks, sorted(ranks))

    def test_every_break_has_a_suggested_action(self):
        self.assertTrue((self.report["suggested_action"].str.len() > 0).all())

    def test_summary_counts(self):
        self.assertEqual(self.stats["unique_transactions"], 19)
        self.assertEqual(self.stats["matched"], 13)
        self.assertEqual(self.stats["with_breaks"], 6)


if __name__ == "__main__":
    unittest.main()
