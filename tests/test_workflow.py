"""Regression tests for the portable editorial and review contracts."""

import itertools
import json
from fractions import Fraction
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "video-production"
sys.path.insert(0, str(SKILL / "scripts"))
import timeline
import release


def read(filename):
    return json.loads((ROOT / "examples" / filename).read_text(encoding="utf-8"))


class PictureTests(unittest.TestCase):
    def test_mixed_rates_need_cadence_review(self):
        track = timeline.validate(read("ip15.json"))
        self.assertEqual(track.events[-1].end, 450)
        self.assertIn("24 effective fps", track.warnings[0])

    def test_rational_limit(self):
        data = {"fps": "30000/1001", "target_frames": 450, "max_seconds": 15,
                "sources": {"A": {"fps": "30000/1001", "frames": 450}},
                "events": [{"id": "one", "source": "A", "in": 0, "out": 450,
                            "start": 0, "end": 450}]}
        with self.assertRaisesRegex(ValueError, "449"):
            timeline.validate(data)
        data["events"][0].update(out=449, end=449)
        data["target_frames"] = 449
        self.assertEqual(timeline.validate(data).fps, Fraction(30000, 1001))

    def test_dissolve_from_manual(self):
        doc = (SKILL / "references/timeline.md").read_text(encoding="utf-8")
        data = json.loads(re.search(r"```json\n(.*?)\n```", doc, re.S)[1])
        self.assertEqual(timeline.validate(data).events[-1].end, 285)
        data["events"][-1]["overlap"] = 14
        with self.assertRaisesRegex(ValueError, "gap"):
            timeline.validate(data)

    def test_half_and_accumulated_rounding(self):
        self.assertEqual(timeline.endpoint(Fraction(25, 2)), 13)
        data = {"fps": 30, "target_frames": 30, "sources": {"A": {"fps": 24, "frames": 24}},
                "events": [{"id": str(i), "source": "A", "in": i, "out": i+1,
                            "start": (5*i+2)//4, "end": (5*(i+1)+2)//4}
                           for i in range(24)]}
        self.assertEqual(timeline.validate(data).events[-1].end, 30)

    def test_speed(self):
        data = read("ip15.json")
        data["events"][-1].update(out=150, speed="1/2")
        self.assertEqual(timeline.validate(data).events[-1].end, 450)
        data["events"][-1]["speed"] = 0
        with self.assertRaisesRegex(ValueError, "positive"):
            timeline.validate(data)

    def test_one_frame_proxy_replay(self):
        data = read("cut38.json")
        event = data["events"][-2]
        event.update({"media": "A_proxy", "in": 209, "out": 419})
        with self.assertRaisesRegex(ValueError, "209,210"):
            timeline.validate(data)
        event["reuse_reason"] = "intentional replay"
        self.assertIn("replay", timeline.validate(data).warnings[0])

    def test_source_bounds_and_target(self):
        data = read("cut38.json")
        data["sources"]["B"]["frames"] = 419
        with self.assertRaisesRegex(ValueError, "bounds"):
            timeline.validate(data)
        data = read("ip15.json")
        data["target_frames"] = 449
        with self.assertRaisesRegex(ValueError, "target"):
            timeline.validate(data)

    def test_repair_and_locked_drift(self):
        base = timeline.validate(read("cut38.json"))
        data = read("repair38.json")
        timeline.compare_locked(base, timeline.validate(data), 300, 360)
        with self.assertRaisesRegex(ValueError, "split"):
            timeline.compare_locked(base, timeline.validate(data), 301, 360)
        data["events"][0]["media"] = "different revision"
        with self.assertRaisesRegex(ValueError, "Locked"):
            timeline.compare_locked(base, timeline.validate(data), 300, 360)


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.sheet = json.loads((SKILL / "assets/release.json").read_text(encoding="utf-8"))
        self.sheet["export"] = "simulation"
        for row in self.sheet["checks"].values():
            row.update(status="PASS", evidence="simulated observation")

    def test_precedence(self):
        for exists, playback, identity, decode in itertools.product(
            (False, True), ("PASS", "FAIL", "NOT_CHECKED"), release.STATES,
            ("PASS", "FAIL", "NOT_CHECKED")
        ):
            self.sheet["export"] = "simulation" if exists else None
            values = playback, identity, decode
            for key, state in zip(("playback", "identity", "decode"), values):
                self.sheet["checks"][key]["status"] = state
            expected = ("NO_EXPORT" if not exists else "DRAFT" if "FAIL" in values
                        else "REVIEW" if "NOT_CHECKED" in values else "FINAL")
            self.assertEqual(release.classify(self.sheet)["status"], expected)

    def test_unproven_playback_cannot_pass(self):
        checks = self.sheet["checks"]
        checks["playback"]["evidence"] = ""
        self.assertEqual(release.classify(self.sheet)["status"], "REVIEW")
        checks["playback"].update(status="NOT_APPLICABLE", evidence="missing player")
        self.assertEqual(release.classify(self.sheet)["status"], "REVIEW")
        del checks["playback"]
        self.assertEqual(release.classify(self.sheet)["status"], "REVIEW")

    def test_legacy_sheet_requires_new_evidence(self):
        del self.sheet["sha256"]
        new_fields = {"opening", "outcome", "physics", "layout", "boundaries"}
        for key in new_fields:
            del self.sheet["checks"][key]
        result = release.classify(self.sheet)
        self.assertEqual(result["status"], "REVIEW")
        self.assertEqual(set(result["pending"]), new_fields)

    def test_additional_user_lock(self):
        self.sheet["checks"]["music_lock"] = {"status": "FAIL", "evidence": "moved"}
        self.assertEqual(release.classify(self.sheet)["status"], "DRAFT")


if __name__ == "__main__":
    unittest.main()
