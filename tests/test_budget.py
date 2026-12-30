"""Check exact per-category accounting and pre-commit decisions."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

SKILL = Path(__file__).resolve().parents[1] / "video-production"
sys.path.insert(0, str(SKILL / "scripts"))
import budget


class BudgetTests(unittest.TestCase):
    def setUp(self):
        doc = (SKILL / "references/budget.md").read_text(encoding="utf-8")
        self.data, self.request, self.receipt, self.extra = [
            json.loads(raw) for raw in re.findall(r"~~~json\n(.*?)\n~~~", doc, re.S)
        ]

    def test_example_trial_and_pending_charge_count_once(self):
        report = budget.preflight(self.data, self.request)
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["categories"]["voice"],
                         {"paid": "90.71", "reserved": "272.14",
                          "remaining": "37.15", "limit": "400"})
        self.assertEqual(len(self.data["entries"]), 1)
        self.data["entries"].append(self.request)
        self.assertEqual(budget.audit(self.data)["status"], "NOT_CHECKED")
        self.assertEqual(budget.preflight(self.data, self.extra)["status"], "FAIL")
        ledger = budget.settle(self.data, self.receipt)
        self.assertNotIn("actual", self.request)
        self.assertEqual(budget.audit(ledger)["status"], "PASS")
        self.assertEqual(budget.audit(ledger)["categories"]["voice"]["paid"], "362.85")
        report = budget.preflight(ledger, self.extra)
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["categories"]["voice"]["remaining"], "-144.28")
        self.assertEqual(report["categories"]["video"]["remaining"], "800")

    def test_combined_ceiling_counts_all_categories_once(self):
        self.data["total"] = {"limit": "400", "approval": "combined approval"}
        self.data["entries"].append(self.request)
        nxt = dict(self.extra, category="video", max="37.16")
        result = budget.preflight(self.data, nxt)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["categories"]["video"]["remaining"], "762.84")
        self.assertEqual(result["total"]["remaining"], "-0.01")
        self.assertEqual(result["inflight"], ["take1", "take2"])
        self.assertEqual(budget.preflight(self.data, dict(nxt, max="37.15"))["status"], "PASS")
        self.data["total"]["approval"] = None
        self.assertEqual(budget.preflight(self.data, dict(nxt, max="37.15"))["status"], "NOT_CHECKED")

    def test_retries_and_headroom(self):
        self.data["entries"].append(self.request)
        self.extra.update(max="37.15", purpose="Retry")
        self.assertEqual(budget.preflight(self.data, self.extra)["status"], "PASS")
        self.extra["max"] = "37.150000000000000000000000000001"
        self.assertEqual(budget.preflight(self.data, self.extra)["status"], "FAIL")
        ledger = budget.settle(self.data, {**self.receipt, "actual": "0"})
        self.assertEqual(budget.audit(ledger)["categories"]["voice"]["remaining"], "309.29")

    def test_unknown_or_denied(self):
        template = json.loads((SKILL / "assets/budget.json").read_text(encoding="utf-8"))
        self.assertEqual(budget.audit(template)["status"], "NOT_CHECKED")
        self.assertEqual(budget.preflight(template, self.request)["status"], "NOT_CHECKED")
        self.assertEqual(budget.preflight(self.data, {**self.request, "category": "new"})["status"], "FAIL")
        self.data["categories"]["voice"]["approval"] = False
        self.assertEqual(budget.preflight(self.data, self.request)["status"], "FAIL")

    def test_unknown_quote_or_charge_is_never_free(self):
        self.request["max"] = None
        self.assertEqual(budget.preflight(self.data, self.request)["status"], "NOT_CHECKED")
        self.data["entries"].append(self.request)
        report = budget.audit(self.data)
        self.assertIsNone(report["categories"]["voice"]["remaining"])
        self.request.update(max="2", actual=None)
        self.assertEqual(budget.preflight(self.data, self.extra)["status"], "NOT_CHECKED")
        with self.assertRaises(ValueError):
            budget.settle(self.data, {**self.receipt, "actual": None})

    def test_invalid_totals_and_schema(self):
        for amount in ["-1", 0.1, -1, True, "NaN", "inf", "1e-2", "1,000", {}, ""]:
            with self.subTest(amount=amount):
                self.request["max"] = amount
                self.assertEqual(budget.preflight(self.data, self.request)["status"], "FAIL")
        for obj in [None, {}, {"unit": "points"}, {**self.data, "entries": [None]}]:
            self.assertEqual(budget.audit(obj)["status"], "FAIL")
        self.assertEqual(budget.preflight(self.data, None)["status"], "FAIL")

    def test_duplicate_ids_bills_and_replays(self):
        self.data["entries"].append(self.request)
        self.assertEqual(budget.preflight(self.data, self.request)["status"], "FAIL")
        with self.assertRaisesRegex(ValueError, "Duplicate receipt"):
            budget.settle(self.data, {**self.receipt, "receipt": "bill-1"})
        with self.assertRaisesRegex(ValueError, "matching"):
            budget.settle(self.data, {**self.receipt, "id": "typo"})
        self.request.update(actual=None, receipt="bill-2")
        with self.assertRaisesRegex(ValueError, "does not match"):
            budget.settle(self.data, {**self.receipt, "receipt": "bill-3"})
        ledger = budget.settle(self.data, self.receipt)
        with self.assertRaisesRegex(ValueError, "Already settled"):
            budget.settle(ledger, self.receipt)

    def test_overcharge_survives_settlement_and_blocks_new_spend(self):
        self.data["entries"].append(self.request)
        ledger = budget.settle(self.data, {**self.receipt, "actual": "273"})
        report = budget.audit(ledger)
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["categories"]["voice"]["paid"], "363.71")
        self.assertEqual(budget.preflight(ledger, {**self.extra, "max": "1"})["status"], "FAIL")

    def test_cli_preserves_ledger_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for path, doc in [("ledger", self.data), ("new", self.request),
                              ("bill", self.receipt), ("extra", self.extra)]:
                (root / path).write_text(json.dumps(doc), encoding="utf-8")

            def run(expected, *args):
                proc = subprocess.run([sys.executable, "-B", str(SKILL / "scripts/budget.py"), *args],
                                      capture_output=True, text=True, cwd=root, timeout=10)
                self.assertEqual(proc.returncode, expected, proc.stdout + proc.stderr)

            run(0, "ledger", "--preflight", "new", "--record", "reserved")
            run(2, "ledger", "--preflight", "new", "--record", "reserved")
            run(1, "reserved")
            run(0, "reserved", "--settle", "bill", "--record", "settled")
            run(1, "settled", "--preflight", "extra", "--record", "rejected")
            self.assertFalse((root / "rejected").exists())
            self.assertEqual(json.loads((root / "ledger").read_text(encoding="utf-8")), self.data)
            (root / "invalid").write_text('{"a":1,"a":2}', encoding="utf-8")
            run(2, "invalid")


if __name__ == "__main__":
    unittest.main()
