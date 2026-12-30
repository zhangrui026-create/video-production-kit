"""Exercise visual montage selection, including real FFmpeg decode in an isolated folder."""
from fractions import Fraction
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "video-production/scripts"))
import autoselect as auto
import timeline


def thumbnail(value: int, count: int) -> bytes:
    return bytes([value]) * auto.WIDTH * auto.HEIGHT * count


class SelectionTests(unittest.TestCase):
    def test_pacing_and_soft_beats(self):
        raw = b"".join(thumbnail(i, 60) for i in (42, 145, 80))
        s = auto._scan(raw, Fraction(30), Fraction(30), "balanced")
        self.assertEqual(len(s.spans), 3)
        self.assertEqual(len(auto._choose(s, 60, 45)), 1)
        self.assertEqual(len(auto._choose(s, 80, 45)), 2)
        self.assertEqual(auto._allocate([s, s], 120, Fraction(30), [55]), [55, 65])
        self.assertEqual(auto._allocate([s, s], 120, Fraction(30), [44]), [60, 60])

    def test_mixed_rates_and_rounding(self):
        rng = random.Random(3)
        for i in range(20):
            fps = Fraction(30000, 1001)
            scans = [auto._scan(thumbnail(120, 90), Fraction(rate), fps, "calm")
                     for rate in (24, 30, 60)]
            target = rng.randint(85, 170)
            lengths = auto._allocate(scans, target, fps, [60, 120])
            self.assertEqual(timeline.endpoint(sum(s.unit * n for s, n in zip(scans, lengths))), target)

        # 25 + 24 into 60 fps needs wider search than the four closest source frames.
        scans = [auto._scan(thumbnail(120, 120), Fraction(rate), Fraction(60), "calm")
                 for rate in (25, 24)]
        lengths = auto._allocate(scans, 197, Fraction(60), [98])
        self.assertEqual(timeline.endpoint(sum(s.unit * n for s, n in zip(scans, lengths))), 197)

    def test_unsatisfiable_never_fills(self):
        s = auto._scan(thumbnail(127, 60), Fraction(24), Fraction(60), "calm")
        for duration in (25, 31, 200):
            with self.assertRaises(ValueError):
                auto._allocate([s], duration, Fraction(60), [])

    def test_blank_flash_and_freeze(self):
        flash = bytes([180, 250]) * (auto.WIDTH * auto.HEIGHT // 2)
        raw = thumbnail(0, 6) + thumbnail(75, 22) + flash + thumbnail(75, 50)
        s = auto._scan(raw, Fraction(30), Fraction(30), "balanced")
        self.assertEqual(s.spans, [(6, 28), (29, 79)])
        self.assertEqual(s.static[-1], 50)
        self.assertEqual(auto._choose(s, 18, 90), [(6, 28)])
        self.assertEqual(auto._legal_lengths(s), [(15, 72)])
        self.assertEqual(auto._scan(thumbnail(0, 30), Fraction(30), Fraction(30), "fast").spans, [])

    def test_short_windows_and_duplicates(self):
        raw = (thumbnail(255, 1) + thumbnail(86, 15)) * 2
        s = auto._scan(raw, Fraction(30), Fraction(30), "fast")
        self.assertEqual(auto._legal_lengths(s), [(15, 15), (30, 30)])
        with self.assertRaises(ValueError):
            auto._allocate([s], 26, Fraction(30), [])
        with self.assertRaisesRegex(ValueError, "重复"):
            auto.plan({"a": ROOT, "b": ROOT}, {"a": {}, "b": {}}, Fraction(30), 60)

    def test_local_video(self):
        env = os.environ.copy()
        env.pop("FFREPORT", None)
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            paths = {"a": Path(tmp) / "片头 A.mp4", "b": Path(tmp) / "测试 B.mp4"}
            sources = {}
            for (source, path), rate in zip(paths.items(), [24, 30]):
                cmd = ["ffmpeg", "-v", "error", "-nostdin", "-n", "-f", "lavfi",
                       "-i", f"testsrc2=s=160x90:d=2:r={rate}",
                       "-vf", "tpad=start_duration=0.5:stop_duration=0.5:color=black",
                       "-c:v", "mpeg4", str(path)]
                subprocess.run(cmd, timeout=20, check=True, env=env)
                sources[source] = {"fps": str(rate), "frames": rate * 3}
            edl, report = auto.plan(paths, sources, Fraction(30), 90, beats=[40, 60])
            json.dumps([edl, report], ensure_ascii=False)
            track = timeline.validate(edl)
            self.assertEqual(track.events[0].end, 40)
            self.assertEqual(track.events[-1].end, 90)
            self.assertEqual(report["selections"][0]["beat_delta_frames"], 0)
            for event in track.events:
                self.assertGreaterEqual(event.first, event.source_fps / 2)
                self.assertLessEqual(event.last, 5 * event.source_fps / 2)
            with self.assertRaises(ValueError):
                auto.plan(paths, sources, Fraction(30), 121)


if __name__ == "__main__":
    unittest.main()
