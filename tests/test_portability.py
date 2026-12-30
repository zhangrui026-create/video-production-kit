"""Exercise host discovery, content declarations and release evidence."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "video-production/scripts"
sys.path.insert(0, str(SCRIPTS))
import autocut
import capabilities
import edit_review
import release
import timeline


class PortabilityTests(unittest.TestCase):
    def test_empty_path_from_different_cwd(self):
        with tempfile.TemporaryDirectory(prefix="项目 A ") as folder:
            for args, code in [(["--doctor"], 1), (["unknown.mp4", "--scan", "--out", "v1"], 2)]:
                result = subprocess.run([sys.executable, "-B", str(SCRIPTS/"autocut.py"), *args],
                                        cwd=folder, env=dict(os.environ, PATH=folder),
                                        capture_output=True, encoding="utf-8", timeout=30)
                self.assertEqual(result.returncode, code, result.stderr)
                data = json.loads(result.stdout)
                self.assertEqual(data["mode"], "TEXT_ONLY")
                self.assertEqual(data["missing_or_unusable"], ["ffmpeg", "ffprobe"])
                self.assertEqual(data["filters"]["xfade"], "NOT_CHECKED")
                self.assertIn("QA_RECORDS_ONLY", data["fallback"])
                self.assertFalse((Path(folder)/"v1").exists())

    def test_one_missing_or_timed_out(self):
        for error in (FileNotFoundError("[WinError 2]"), subprocess.TimeoutExpired("ffmpeg", 10)):
            with patch.object(capabilities.analysis, "tool", side_effect=[error, ("ffprobe version 8", "")]):
                data = capabilities.doctor()
                self.assertEqual(data["missing_or_unusable"], ["ffmpeg"])
                self.assertEqual(data["tools"]["ffprobe"]["status"], "AVAILABLE")

    def test_partial_listing_ignores_descriptions(self):
        rows = [("ffmpeg 8", ""), ("ffprobe 8", ""), (" .. fps V->V scale", ""),
                (" V..... mjpeg JPEG encoder mentions libx264", "")]
        with patch.object(capabilities.analysis, "tool", side_effect=rows):
            data = capabilities.doctor()
            self.assertEqual(data["mode"], "PARTIAL")
            self.assertEqual(data["filters"]["fps"], "AVAILABLE")
            self.assertEqual(data["filters"]["scale"], "MISSING")
            self.assertEqual(data["encoders"]["libx264"], "MISSING")
            capabilities.require_features(data, ["fps"], ["mjpeg"])
            with self.assertRaisesRegex(ValueError, "encoders.libx264"):
                capabilities.require_features(data, ["fps"], ["libx264"])

    def test_failed_listing_does_not_hide_other_features(self):
        rows = [("ffmpeg 8", ""), ("ffprobe 8", ""), ValueError("list error"), (" A..... aac audio", "")]
        with patch.object(capabilities.analysis, "tool", side_effect=rows):
            data = capabilities.doctor()
            self.assertIn("filters", data["errors"])
            self.assertEqual(data["filters"]["fps"], "NOT_CHECKED")
            self.assertEqual(data["encoders"]["aac"], "AVAILABLE")

    def test_montage_policy_before_media_access(self):
        for options in ([], ["--require", "contact"], ["--plan-only", "--free-montage", "--require", "speech"]):
            args = autocut.parser().parse_args(["--seconds", "5", *options])
            with self.assertRaisesRegex(ValueError, "--edl"):
                autocut.execute(args)

    def test_loudness_decisions(self):
        both = {"status": "MEASURED", "LUFS_I": "-17", "dBTP": "-1"}
        spec = (-16, 1, -1)
        self.assertEqual(edit_review.loudness_check(both, spec)[0], "PASS")
        self.assertEqual(edit_review.loudness_check(both, None)[0], "MEASURED")
        for extra, state in [({"LUFS_I": "-17.1"}, "FAIL"), ({"dBTP": "-0.9"}, "FAIL"),
                             ({"LUFS_I": "-inf"}, "NOT_CHECKED"), ({"dBTP": "nan"}, "NOT_CHECKED")]:
            self.assertEqual(edit_review.loudness_check(dict(both, **extra), spec)[0], state)
        self.assertEqual(edit_review.loudness_check(None, spec)[0], "FAIL")
        self.assertEqual(edit_review.loudness_check(None, None)[0], "NOT_APPLICABLE")
        self.assertEqual(edit_review.loudness_check({"status": "NOT_CHECKED"}, spec)[0], "NOT_CHECKED")

    def test_independent_review_and_measurement(self):
        sheet = json.loads((SCRIPTS.parent/"assets/release.json").read_text(encoding="utf-8"))
        sheet.update(export="test.mp4", sha256="a"*64, required=["independent_review"])
        checks = sheet["checks"]
        checks["independent_review"] = {}
        for row in checks.values():
            row.update(status="PASS", evidence="simulated")
        self.assertEqual(release.classify(sheet)["status"], "REVIEW")
        record = dict(editor="A", reviewer="B", viewed_at="2026-12-28T09:00:00+08:00",
                      full_playback_1x=True, log="test", sha256="a"*64)
        for invalid in [dict(reviewer=" a "), dict(sha256="b"*64), dict(log=" "),
                        dict(full_playback_1x=False), dict(viewed_at="yesterday")]:
            sheet["independent_review"] = dict(record, **invalid)
            self.assertEqual(release.classify(sheet)["status"], "REVIEW")
        sheet["independent_review"] = record
        self.assertEqual(release.classify(sheet)["status"], "FINAL")
        checks["loudness"]["status"] = "MEASURED"
        self.assertEqual(release.classify(sheet)["pending"], ["loudness"])
        checks["loudness"]["status"] = "NOT_APPLICABLE"
        sheet["required"].append("loudness")
        self.assertEqual(release.classify(sheet)["pending"], ["loudness"])

    def test_track_file_locks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cmd = [sys.executable, "-B", str(SCRIPTS/"timeline.py"), str(ROOT/"examples/repair38.json"),
                   "--base", str(ROOT/"examples/cut38.json"), "--editable", "300", "360"]
            for label in ("audio", "subtitles"):
                a, b = root/(label+"-base"), root/(label+"-new")
                a.write_bytes(b"baseline")
                b.write_bytes(a.read_bytes())
                cmd.extend(["--lock-"+label, str(a), str(b)])
                result = subprocess.run(cmd, check=True, capture_output=True, timeout=10)
                self.assertEqual(json.loads(result.stdout)["track_locks"][label][0]["status"], "PASS")
                b.write_bytes(b"changed")
                result = subprocess.run(cmd, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 1)
                self.assertIn("Locked "+label, result.stderr.decode())
                b.write_bytes(a.read_bytes())
                with self.assertRaisesRegex(ValueError, "independent"):
                    timeline.compare_files(label, a, a)
