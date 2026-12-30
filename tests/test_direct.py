"""Check reviewed selection, continuity, exact frame mapping and EDL creation."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "video-production"
sys.path.insert(0, str(SKILL / "scripts"))
import direct
import timeline


def take(first: int, stop: int, **fields) -> dict:
    return {"source": "A", "in": first, "out": stop, "status": "PASS",
            "evidence": "Reviewed frame sequence", **fields}


def plan(*choices: list[dict]) -> dict:
    slots = [{"id": f"S{i}", "purpose": "Follow action", "needs": [], "frames": 6,
              "takes": takes} for i, takes in enumerate(choices, 1)]
    return {"fps": 30, "sources": {"A": {"frames": 24, "fps": 30}},
            "target_frames": len(slots) * 6, "slots": slots}


class DirectorTests(unittest.TestCase):
    def test_backtrack_on_nonadjacent_reuse_but_allow_touching_windows(self):
        data = plan([take(1, 7), take(0, 6)], [take(12, 18)], [take(6, 12)])
        result = direct.assemble(data)
        self.assertEqual([row["rank"] for row in result["choices"]], [2, 1, 1])
        self.assertEqual(timeline.validate(result["edl"]).warnings, [])
        data["slots"][0]["takes"].pop()
        blocked = direct.assemble(data)
        self.assertEqual(blocked["status"], "BLOCKED")
        self.assertEqual(blocked["empty"], [])
        self.assertNotIn("edl", blocked)

    def test_state_continuity_with_multiple_viable_choices(self):
        data = plan([take(0, 6, exit="open")], [take(6, 12, entry="closed"), take(6, 12),
                                               take(12, 18, entry="open"), take(18, 24, entry="open")])
        result = direct.assemble(data)
        self.assertEqual(result["choices"][1]["rank"], 3)
        self.assertEqual(result["edl"]["events"][1]["in"], 12)

    def test_no_unreviewed_clipped_or_retimed_substitutions(self):
        data = plan([take(0, 6, evidence="  "), take(0, 6),
                     take(0, 6, marks={"turn": [2, 7]}), take(0, 7, marks={"turn": [2, 7]})])
        data["slots"][0]["needs"] = ["turn"]
        result = direct.assemble(data)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["empty"], ["S1"])
        exclusions = result["excluded"]
        self.assertEqual([row["rank"] for row in exclusions], [1, 2, 3, 4])
        for row, reason in zip(exclusions, ("evidence", "missing beat", "clipped beat", "duration")):
            self.assertIn(reason, row["reason"])

    def test_lost_beat_at_delivery_rate_falls_back_and_rebases_marks(self):
        data = plan([take(0, 12)], [take(12, 24, marks={"turn": [13, 14]}),
                                    take(12, 24, marks={"turn": [15, 24]})])
        data["fps"] = "30000/1001"
        data["sources"]["A"]["fps"] = "60000/1001"
        data["slots"][1]["needs"] = ["turn"]
        result = direct.assemble(data)
        self.assertEqual(result["choices"][1]["rank"], 2)
        self.assertEqual(result["choices"][1]["expected_marks"], {"turn": [8, 12]})
        self.assertIn("beat lost", result["excluded"][0]["reason"])

    def test_absolute_deadline_and_minimum_at_delivery_rate(self):
        data = plan([take(0, 6)], [take(6, 12, marks={"result": [9, 12]}),
                                     take(6, 12, marks={"result": [7, 8]}),
                                     take(6, 12, marks={"result": [7, 10]})])
        slot = data["slots"][1]
        slot.update(needs=["result"], timing={"result": {"by": 10, "min_frames": 3}})
        result = direct.assemble(data)
        self.assertEqual(result["choices"][1]["rank"], 3)
        self.assertIn("deadline", result["excluded"][0]["reason"])
        self.assertIn("too short", result["excluded"][1]["reason"])
        slot["timing"] = {"misspelled": {"by": 2}}
        with self.assertRaisesRegex(ValueError, "Unknown timing"):
            direct.assemble(data)

    def test_preserve_and_enforce_hard_limit(self):
        data = plan([take(0, 6)])
        data["max_seconds"] = "0.2"
        self.assertEqual(direct.assemble(data)["edl"]["max_seconds"], "0.2")
        data["max_seconds"] = "0.199"
        with self.assertRaisesRegex(ValueError, "Hard limit"):
            direct.assemble(data)

    def test_bad_input_is_distinct_from_editorial_rejection(self):
        for fields in ({"source": "B"}, {"in": False}, {"out": 25}, {"status": "MAYBE"},
                       {"marks": []}, {"speed": 2}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                direct.assemble(plan([take(0, 6), take(0, 6, **fields)]))
        data = plan([take(0, 6)], [take(6, 12)])
        data["slots"][1]["id"] = "S1"
        with self.assertRaisesRegex(ValueError, "Duplicate slot"):
            direct.assemble(data)


class DirectorCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name) / "selected cut.json"

    def invoke(self, source: Path, code: int):
        run = subprocess.run([sys.executable, "-B", "-X", "utf8", SKILL / "scripts/direct.py",
                              source, "--out", self.out], capture_output=True, timeout=15)
        self.assertEqual(run.returncode, code, run.stderr)
        if code == 2:
            self.assertIn(b"ERROR", run.stderr)
            return
        return json.loads(run.stdout)

    def test_coast_plan_and_exclusive_file_creation(self):
        source = ROOT / "examples/coast_takes.json"
        report = self.invoke(source, 0)
        expected = json.loads((ROOT / "examples/coast_cut.json").read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "PLAN")
        self.assertEqual(report["edl"], expected)
        self.assertEqual(json.loads(self.out.read_bytes()), expected)
        self.assertEqual([row["rank"] for row in report["choices"]], [2, 2, 1])
        self.assertEqual([list(row["expected_marks"].values()) for row in report["choices"]],
                         [[[0, 30]], [[151, 175]], [[240, 270]]])
        self.out.write_bytes(b"existing edit")
        self.invoke(source, 2)
        self.assertEqual(self.out.read_bytes(), b"existing edit")

    def test_unchecked_template_and_invalid_duration_leave_no_edl(self):
        report = self.invoke(SKILL / "assets/takes.json", 1)
        self.assertEqual(report["status"], "BLOCKED")
        self.assertEqual(report["empty"], ["S01", "S02"])
        self.assertFalse(self.out.exists())
        source = self.out.with_name("invalid.json")
        source.write_text(json.dumps(dict(plan([take(0, 6)]), target_frames=7)), encoding="utf-8")
        self.invoke(source, 2)
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
