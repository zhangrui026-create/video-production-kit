"""Verify frame evidence against known silent pictures and the local coast sample."""
from __future__ import annotations

from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "video-production/scripts"
sys.path.insert(0, str(SCRIPTS))
import proof


class EvidencePlanTests(unittest.TestCase):
    def test_union_deduplicates_overlaps_but_counts_continuous_runs(self):
        spec = {"ranges": [[10, 12], [4, 8], [0, 5], [8, 9]], "min_total": 11, "min_run": 9}
        fps = Fraction(30000, 1001)
        self.assertEqual(proof.coverage(spec, 12, fps), {
            "union": [[0, 9], [10, 12]], "frames": 11, "seconds": "11011/30000",
            "longest": 9, "overlap_removed": 1, "meets": True})
        self.assertFalse(proof.coverage(dict(spec, min_run=10), 12, fps)["meets"])
        self.assertFalse(proof.coverage(dict(spec, min_total=12), 12, fps)["meets"])
        with self.assertRaisesRegex(ValueError, "min_run"):
            proof.coverage({"ranges": [], "min_total": 1, "min_run": -1}, 12, fps)

    def test_safe_area_scaling_and_touching_boxes(self):
        spec = {"width": 48, "safe": [4, 4, 92, 60], "protect": [[4, 4, 20, 20]],
                "text": {"title": {"box": [20, 4, 90, 20], "min_px": 8}}}
        result = proof.layout(spec, (96, 64))
        self.assertEqual(result["glyph_px"]["title"], 8)
        self.assertEqual(result["issues"], [])
        spec["text"]["note"] = {"box": [2, 8, 22, 15], "min_px": 4}
        result = proof.layout(spec, (96, 64))
        self.assertEqual(result["glyph_px"]["note"], 3.5)
        self.assertCountEqual(result["issues"], ["note: below declared minimum",
                              "note: outside safe area", "note: overlaps protected-1",
                              "note: overlaps title"])
        spec["safe"][2] = 97
        with self.assertRaisesRegex(ValueError, "outside display"):
            proof.layout(spec, (96, 64))

    def test_boundary_context_and_exhaustive_windows(self):
        plan = {"actions": [[0, 6]], "transitions": [[20, 28]], "cuts": [12],
                "marks": [16, 16], "each": [[30, 34]]}
        expected = {0, 3, 5, 6, 11, 12, 16, 19, 20, 24, 27, 28, 30, 31, 32, 33, 38, 39}
        self.assertEqual(proof.positions(plan, 40), expected)
        self.assertEqual(proof.positions({"actions": [[0, 2]]}, 2), {0, 1})

    def test_invalid_indices_and_export_limits(self):
        for plan in ({"cuts": [0]}, {"marks": [400]}, {"marks": [True]},
                     {"actions": [[3, 3]]}, {"transitions": [[399, 401]]}, {"each": [[0, 301]]}):
            with self.subTest(plan=plan), self.assertRaises(ValueError):
                proof.positions(plan, 400)
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "evidence"
            with self.assertRaisesRegex(ValueError, "360"):
                proof.export(ROOT / "examples/coast/01.mp4", {"picks": list(range(361))}, output)
            self.assertFalse(output.exists())


class FrameEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.movie = Path(temp.name) / "silent cut.mkv"
        cls.env = os.environ.copy()
        cls.env.pop("FFREPORT", None)
        # A one-frame indexing error is visible on the ramp and at the cut to white.
        cls.levels = [0, 10, 20, 30, 40, 50] + [255] * 6
        frames = b"".join(bytes([value]) * (96 * 64) for value in cls.levels)
        subprocess.run(["ffmpeg", "-nostdin", "-n", "-v", "error", "-f", "rawvideo",
                        "-s:v", "96x64", "-pix_fmt", "gray", "-r", "12", "-i", "pipe:0",
                        "-an", "-c:v", "ffv1", cls.movie], input=frames, env=cls.env,
                       check=True, timeout=20)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name) / "frame proof"
        self.plan = {"frames": 12, "fps": 12}
        self.region = {"window": [4, 12], "reference": 7, "box": [0, 0, 96, 64],
                       "tolerance": 1, "start_at": 6, "min_run": 6, "through_last": True}

    def invoke(self, code: int):
        path = self.out.parent / "plan.json"
        path.write_text(json.dumps(self.plan), encoding="utf-8")
        run = subprocess.run([sys.executable, "-B", "-X", "utf8", SCRIPTS / "proof.py", self.movie,
                              path, "--out", self.out], capture_output=True, timeout=30, env=self.env)
        self.assertEqual(run.returncode, code, run.stderr)
        if code == 2:
            self.assertIn(b"ERROR", run.stderr)
            return
        report = json.loads(run.stdout)
        self.assertEqual(json.loads((self.out / "proof.json").read_bytes()), report)
        return report

    def test_exported_jpegs_match_reported_source_frames(self):
        self.plan.update(cuts=[6], cut_radius=2, marks=[9], each=[[1, 4]], regions={"card": self.region})
        result = self.invoke(0)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["sha256"], hashlib.sha256(self.movie.read_bytes()).hexdigest())
        self.assertEqual(result["size"], [96, 64])
        self.assertEqual(result["cut_peaks"]["6"]["strongest"], 6)
        self.assertEqual(result["regions"]["card"]["similar"], [[6, 12]])
        picks = [0, 1, 2, 3, 5, 6, 7, 9, 10, 11]
        self.assertEqual(result["picks"], picks)
        self.assertEqual(result["images"], {str(n): f"pick_{i:04d}.jpg" for i, n in enumerate(picks, 1)})
        decoded = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", self.out / "pick_%04d.jpg",
                                  "-an", "-vf", "scale=1:1,format=gray", "-f", "rawvideo", "-"],
                                 capture_output=True, env=self.env, check=True, timeout=20)
        self.assertEqual(len(decoded.stdout), len(picks))
        for n, level in zip(picks, decoded.stdout):
            self.assertAlmostEqual(level, self.levels[n], delta=2, msg=f"Frame {n}")

    def test_displaced_cut_tied_peak_and_missing_end_hold_need_review(self):
        region = dict(self.region, reference=5)
        self.plan.update(cuts=[5, 9], cut_radius=2, regions={"card": region})
        result = self.invoke(1)
        self.assertEqual(result["status"], "NOT_CHECKED")
        self.assertCountEqual(result["review_regions"], ["card", "cut-5", "cut-9"])
        self.assertEqual(result["cut_peaks"]["5"]["strongest"], 6)
        self.assertIsNone(result["cut_peaks"]["9"]["strongest"])
        self.assertCountEqual(result["regions"]["card"]["flags"],
                              ["first_match_differs", "short_match", "missing_last_frame"])
        self.assertIn("6", result["images"])

    def test_failed_coverage_takes_precedence_over_pending_review(self):
        self.plan.update(cuts=[5], cut_radius=2, coverage={"hold": {"ranges": [[6, 12]], "min_run": 7}})
        result = self.invoke(1)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["failed"], ["hold"])
        self.assertEqual(result["review_regions"], ["cut-5"])

    def test_reject_existing_folder_and_mismatched_coast_plan(self):
        self.movie = ROOT / "examples/coast/01.mp4"
        for frames, fps in ((113, 30), (114, 25)):
            with self.subTest(frames=frames, fps=fps):
                self.plan.update(frames=frames, fps=fps)
                self.invoke(2)
                self.assertFalse(self.out.exists())
        self.plan.update(frames=114, fps=30)
        self.assertEqual(proof.check(self.movie, self.plan)["picks"], [0, 112, 113])
        self.out.mkdir()
        old = self.out / "proof.json"
        old.write_bytes(b"previous review")
        self.invoke(2)
        self.assertEqual(old.read_bytes(), b"previous review")
        self.assertEqual(list(self.out.iterdir()), [old])

    def test_region_must_include_reference_preceding_frame_and_real_eof(self):
        for fields in ({"reference": 12}, {"start_at": 0}, {"start_at": 4},
                       {"window": [4, 11]}, {"through_last": 1}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                proof.compare_region(self.movie, dict(self.region, **fields), (96, 64), 12)
        initial = dict(self.region, window=[0, 12], reference=0, start_at=0,
                       through_last=False, min_run=1)
        self.assertEqual(proof.compare_region(self.movie, initial, (96, 64), 12)["flags"], [])


if __name__ == "__main__":
    unittest.main()
