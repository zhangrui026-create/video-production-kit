"""Local integration tests using temporary source clips, not production files."""
from __future__ import annotations

from fractions import Fraction
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "video-production/scripts"))
import autocut
import edit_analysis
from edit_analysis import ffmpeg
import edit_picture
import media_check


class AutoCutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="自动剪辑测试 ", dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / "交付 01"

    def create(self, name, rate=30, audio=None, pattern="testsrc2", filters=None, seconds=3):
        path = self.root / name
        settings = ["-f", "lavfi", "-i", f"{pattern}=size=160x90:r={rate}:d={seconds}"]
        if audio:
            settings += ["-f", "lavfi", "-i", audio, "-c:a", "pcm_s16le"]
        if filters:
            settings += ["-vf", filters, "-fps_mode", "vfr"]
        ffmpeg(*settings, "-c:v", "libx264", path)
        return path

    def job(self, *args):
        parsed = autocut.parser().parse_args([*map(str, args), "--out", str(self.output)])
        return autocut.execute(parsed)

    def read(self, name):
        return json.loads((self.output / name).read_text(encoding="utf-8"))

    def test_visual_music_handoff_and_bounds(self):
        a = self.create("片头 A.mov", filters="tpad=start=9:stop=9:color=black")
        b = self.create("片尾 B.mov", 24)
        score = self.root / "音乐.wav"
        ffmpeg("-f", "lavfi", "-i", "sine=f=500:sample_rate=48000:d=5", score)
        caption = self.root/"字幕.srt"
        caption.write_text("1\n00:00:00,100 --> 00:00:02,000\n一条字幕\n", encoding="utf-8")
        args = [a, b, "--free-montage", "--seconds", 4, "--music", score, "--normalize", "--handoff",
                "--srt", caption, "--size", "90x160"]
        original = [edit_analysis.fingerprint(f) for f in [a, b, score, caption]]
        self.assertEqual(self.job(*args)["status"], "REVIEW")
        self.assertEqual(self.read("report.json")["verified"]["frames"], 120)
        self.assertEqual(self.read("report.json")["loudness"]["status"], "MEASURED")
        level = self.read("release.json")["checks"]["loudness"]
        self.assertEqual(level["status"], "MEASURED")
        self.assertIn("LUFS_I=", level["evidence"])
        self.assertIn("dBTP=", level["evidence"])
        for key in ("LUFS_I", "dBTP"):
            self.assertEqual(level["measurement"][key], float(self.read("report.json")["loudness"][key]))
        self.assertIn("loudness", self.read("report.json")["release"]["pending"])
        self.assertEqual(self.read("report.json")["max_seconds"]["status"], "PASS")
        self.assertEqual(self.read("release.json")["checks"]["playback"]["status"], "NOT_CHECKED")
        self.assertEqual(self.read("handoff.json")["clips"][-1]["end"], 120)
        self.assertEqual(self.read("handoff.json")["subtitles"], "film_review.srt")
        self.assertFalse(self.read("report.json")["suspect_windows"])
        self.assertGreaterEqual(self.read("timeline.json")["events"][0]["in"], 9)
        self.assertLessEqual(self.read("timeline.json")["events"][0]["out"], 99)
        self.assertEqual(len(list((self.output/"segments").glob("*.mp4"))), 2)
        for filename in self.read("frames.json").values():
            self.assertGreater((self.output / filename).stat().st_size, 0)
        html = (self.output / "review.html").read_text(encoding="utf-8")
        self.assertNotIn("http:", html)
        for target in re.findall(r'(?:href|src)="([^"]+)"', html):
            self.assertTrue((self.output / target).is_file())
        with self.assertRaisesRegex(ValueError, "exists"):
            self.job(*args)
        self.assertEqual(original, [edit_analysis.fingerprint(f) for f in [a, b, score, caption]])

    def test_dialogue_and_guard(self):
        sound = "aevalsrc=0.18*sin(440*2*PI*t)*not(between(t\\,1\\,3)):s=48000:d=4"
        path = self.create("说话.mov", audio=sound, seconds=4)
        with self.assertRaisesRegex(ValueError, "对白"):
            self.job(path, "--free-montage", "--seconds", 2)
        self.assertFalse(self.output.exists())
        subtitles = self.root / "对白.srt"
        subtitles.write_text("1\n00:00:00,050 --> 00:00:00,900\n第一句\n\n"
                             "2\n00:00:03,100 --> 00:00:03,990\n第二句\n", encoding="utf-8")
        self.job(path, "--dialogue", "--handle", .2, "--source-srt", subtitles)
        retimed = edit_picture.cues(self.output / "film_review.srt", Fraction(4))
        self.assertEqual(retimed[1][2], ["第二句"])
        self.assertIn(retimed[1][0], range(1500, 1570))
        decision = self.read("timeline.json")
        self.assertEqual(len(decision["events"]), 2)
        self.assertIn(decision["events"][0]["out"], range(36, 38))
        self.assertIn(decision["events"][1]["in"], range(83, 85))
        self.assertIn(decision["target_frames"], range(72, 75))
        self.assertEqual(self.read("report.json")["mix"]["samples"], 1600 * decision["target_frames"])

    def test_explicit_edl_speed_and_dissolve(self):
        source = self.create("原片.mov", audio="sine=frequency=880:d=3")
        data = {"fps": 30, "sources": {"A": {"fps": 30, "frames": 90}}, "target_frames": 84,
                "events": [{"id": "S1", "source": "A", "in": 0, "out": 15, "speed": "1/2",
                            "start": 0, "end": 30},
                           {"id": "S2", "source": "A", "in": 15, "out": 75, "speed": 2,
                            "start": 24, "end": 54, "overlap": 6},
                           {"id": "S3", "source": "A", "in": 75, "out": 90, "speed": "1/2",
                            "start": 54, "end": 84}]}
        path = self.root / "计划.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        args = ["--edl", path, "--bind", f"A={source}"]
        with self.assertRaisesRegex(ValueError, "hard cuts"):
            self.job(*args, "--handoff")
        self.job(*args)
        self.assertEqual(self.read("report.json")["verified"]["frames"], 84)
        self.assertEqual(self.read("report.json")["mix"]["samples"], 134400)
        self.assertTrue({"23","24","27","29","30","53","54"} <= set(self.read("frames.json")))

        self.output = self.root / "manual"
        self.job(*args, "--handoff", "--manual-dissolves", "--require", "contact",
                 "--require", "independent_review", "--require", "<check>",
                 "--loudness-spec", -16, 0, -100)
        self.assertEqual(self.read("report.json")["release"]["status"], "DRAFT")
        self.assertEqual(self.read("release.json")["checks"]["loudness"]["status"], "FAIL")
        self.assertEqual(self.read("release.json")["checks"]["contact"]["status"], "NOT_CHECKED")
        page = (self.output / "review.html").read_text(encoding="utf-8")
        self.assertIn("independent_review · 待验", page)
        self.assertIn("contact · 待验", page)
        self.assertIn("&lt;check&gt;", page)
        self.assertNotIn("<check>", page)
        self.assertEqual(self.read("handoff.json")["clips"][1]["overlap"], 6)
        self.assertEqual(self.read("handoff.json")["clips"][1]["start"], 24)
        self.assertEqual(self.read("handoff.json")["clips"][-1]["end"], 84)
        self.assertNotIn("--draft", (self.output / "剪映导入说明.md").read_text(encoding="utf-8"))
        with self.assertRaisesRegex(ValueError, "hard cuts"):
            autocut.edit_handoff.make_draft(self.output)

    def test_fractional_hard_limit_and_no_audio(self):
        a = self.create("a.mov", "30000/1001")
        b = self.create("b.mov", "30000/1001", pattern="testsrc")
        job = self.job(a, b, "--free-montage", "--seconds", "3")
        self.assertEqual(job["frames"], 89)
        self.assertEqual(len(self.read("report.json")["streams"]["streams"]), 1)
        self.assertLess(job["seconds"], 3)
        self.assertFalse((self.output/"mix.wav").exists())

    def test_bad_captions_rejected(self):
        path = self.root / "wrong.srt"
        for code in ("00:00:02,000", "00:61:00,000"):
            path.write_text("1\n00:00:00,000 --> " + code + "\nabc", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "SRT"):
                edit_picture.captions(path, self.root/"done.srt", Fraction(1))
        self.assertFalse((self.root/"done.srt").exists())

    def test_duplicates_and_insufficient_material(self):
        path = self.create("a.mp4")
        duplicate = self.root / "renamed.mp4"
        duplicate.write_bytes(path.read_bytes())
        with self.assertRaisesRegex(ValueError, "Repeated"):
            self.job(path, duplicate, "--free-montage", "--seconds", "4")
        with self.assertRaises(ValueError):
            self.job(path, "--free-montage", "--seconds", "5")
        self.assertFalse(self.output.exists())

    def test_plan_only(self):
        path = self.create("source.mp4")
        self.assertEqual(self.job(path, "--free-montage", "--seconds", 2, "--plan-only")["status"], "NO_EXPORT")
        self.assertTrue((self.output / "sources.html").exists())
        self.assertTrue((self.output / "timeline.json").exists())
        self.assertFalse((self.output / "film_review.mp4").exists())

    def test_vfr_detection(self):
        path = self.create("variable.mov", filters="select='not(between(n,31,35))'")
        with self.assertRaisesRegex(ValueError, "VFR"):
            edit_analysis.inspect_video(path, media_check.probe(path, 20))

    def test_conform_and_rebind(self):
        path = self.create("variable.mov", filters="select='not(between(n,31,35))'",
                           audio="sine=frequency=880:d=3")
        self.job(path, "--free-montage", "--seconds", 2, "--allow-audio-cuts", "--conform-vfr", "30")
        inventory = self.read("sources.json")["A01"]
        self.assertEqual(inventory["original"]["file"], path.name)
        self.assertEqual(inventory["frames"], 90)
        self.assertEqual(self.read("report.json")["verified"]["frames"], 60)
        self.assertTrue((self.output / inventory["file"]).is_file())
        plan = self.output / "timeline.json"
        self.output = self.root / "second"
        with self.assertRaisesRegex(ValueError, "source changed"):
            self.job("--edl", plan, "--bind", f"A01={self.create('wrong.mov')}")
        self.assertFalse(self.output.exists())

    def test_subtitle_protects_pause(self):
        sound = "aevalsrc=0.18*sin(440*2*PI*t)*not(between(t\\,1\\,3)):s=48000:d=4"
        path = self.create("protected.mov", audio=sound, seconds=4)
        srt = self.root / "source.srt"
        srt.write_text("1\n00:00:01,010 --> 00:00:02,700\n保留字幕区间", encoding="utf-8")
        self.job(path, "--dialogue", "--source-srt", srt, "--plan-only")
        self.assertEqual(len(self.read("selection.json")["kept_for_subtitles"]), 1)
        self.assertEqual(self.read("timeline.json")["target_frames"], 120)

    def test_audio_onsets(self):
        score = self.root / "beats.wav"
        ffmpeg("-f", "lavfi", "-i", "aevalsrc=sin(1000*2*PI*t)*lt(mod(t\\,1)\\,0.05):s=48000:d=3",
               score)
        positions = edit_analysis.onsets(score, Fraction(30), 90)
        for t in [30, 60]:
            self.assertLessEqual(min(abs(x - t) for x in positions), 2)


if __name__ == "__main__":
    unittest.main()
