"""End-to-end sample and timing checks with generated tones, never customer media."""

from __future__ import annotations

import math
from fractions import Fraction
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "video-production/scripts"))
import automix
import media_check
import timeline


def ffmpeg(*args):
    return subprocess.run(["ffmpeg", "-nostdin", "-n", "-v", "error", *map(str, args)],
                          stdin=subprocess.DEVNULL, check=True, capture_output=True, timeout=40).stdout


def tone(path, seconds, hz=440):
    ffmpeg("-f", "lavfi", "-i", f"sine=f={hz}:sample_rate=48000:d={seconds}", path)
    return path


def samples(path, left=0, length=0.1):
    raw = ffmpeg("-ss", left, "-i", path, "-t", length, "-ac", 1, "-f", "f32le", "-")
    return struct.unpack(f"<{len(raw)//4}f", raw)


def power(path, left):
    pcm = samples(path, left)
    return sum(x * x for x in pcm) / len(pcm)


def track(*rows, fps=30):
    events = []
    end = 0
    for i, (source, first, last, speed, overlap) in enumerate(rows):
        start = end - overlap
        end = start + int((last - first) / speed)
        events.append({"id": str(i), "source": source, "in": first, "out": last,
                       "start": start, "end": end, "speed": speed, "overlap": overlap})
    return timeline.validate({"fps": fps, "target_frames": end, "events": events,
                              "sources": {row[0]: {"fps": fps, "frames": 90} for row in rows}})


class AutoMixTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT, prefix="音轨自检 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dest = self.root / "mix.wav"
        self.paths, self.infos = {}, {}

    def add_source(self, key, delay=None):
        path = self.root / f"{key} source.mov"
        args = ["-f", "lavfi", "-i", "color=black:size=64x64:r=30:d=3"]
        if delay is not None:
            args += ["-itsoffset", delay, "-f", "lavfi", "-i", "sine=sample_rate=48000:d=2",
                     "-c:a", "pcm_s16le"]
        ffmpeg(*args, "-c:v", "mpeg4", path)
        self.paths[key], self.infos[key] = path, media_check.probe(path, 20)

    def render(self, seq, **kwargs):
        return automix.render(seq, self.paths, self.infos, self.dest, **kwargs)

    def test_no_audio_or_muted(self):
        self.add_source("A")
        self.add_source("B", 0)
        self.assertFalse(self.render(track(("A", 0, 30, 1, 0)))["audio"])
        self.assertFalse(self.render(track(("B", 0, 30, 1, 0)), mute=True)["audio"])
        self.assertFalse(self.dest.exists())

    def test_delayed_audio_hard_cut_and_silent_gap(self):
        self.add_source("A", 0.5)
        self.add_source("B")
        res = self.render(track(("A", 0, 30, 1, 0), ("B", 0, 15, 1, 0), ("A", 33, 48, 1, 0)))
        self.assertEqual(res["samples"], 96000)
        self.assertEqual(power(self.dest, .2), 0)
        self.assertGreater(power(self.dest, .7), 0.001)
        self.assertEqual(power(self.dest, 1.2), 0)
        self.assertGreater(power(self.dest, 1.8), 0.001)

    def test_overlap_and_pitch_preserving_speed(self):
        self.add_source("A", 0)
        self.add_source("B")
        res = self.render(track(("A", 0, 30, .5, 0), ("B", 0, 30, 1, 15)))
        self.assertEqual(res["samples"], 120000)
        pcm = samples(self.dest, .5)
        self.assertAlmostEqual(sum(x < 0 <= y for x, y in zip(pcm, pcm[1:])), 44, delta=2)
        self.assertGreater(power(self.dest, 1), power(self.dest, 1.7))
        self.assertEqual(power(self.dest, 2.2), 0)

    def test_voice_ducks_music_and_normalization(self):
        voice = tone(self.root / "旁白.wav", 1)
        music = tone(self.root / "配乐.wav", 4, 1000)
        seq = track(("A", 0, 90, 1, 0))
        result = self.render(seq, mute=True, music=music, music_db=0, voice=voice, normalize=True)
        self.assertGreater(result["gain_db"], 0)
        self.assertEqual(result["samples"], 144000)
        export = self.root / "test.m4a"
        ffmpeg("-i", self.dest, "-c:a", "aac", "-b:a", "192k", export)
        info = media_check.measure(export, 30, 0)
        self.assertAlmostEqual(float(info["LUFS_I"]), -16, delta=1)
        self.assertLessEqual(float(info["dBTP"]), -1.0)
        # The same music bed should recover in level after speech stops.
        def amplitude(start):
            pcm = samples(self.dest, start)
            sin_sum = sum(x * math.sin(math.tau * 1000 * i / 48000) for i, x in enumerate(pcm))
            cos_sum = sum(x * math.cos(math.tau * 1000 * i / 48000) for i, x in enumerate(pcm))
            return math.hypot(sin_sum, cos_sum)
        self.assertLess(amplitude(.6), amplitude(2) * .75)

    def test_all_layers_and_aac_padding(self):
        self.add_source("A", 0)
        voice = tone(self.root / "voice.m4a", 1, 800)
        music = tone(self.root / "bed.wav", 1, 1000)
        out = self.render(track(("A", 0, 30, 1, 0)), voice=voice, music=music)
        self.assertEqual(out["samples"], 48000)
        pcm = samples(self.dest, .4)
        mags = {
            hz: math.hypot(
                sum(x * math.sin(math.tau * hz * i / 48000) for i, x in enumerate(pcm)),
                sum(x * math.cos(math.tau * hz * i / 48000) for i, x in enumerate(pcm)),
            )
            for hz in (440, 800, 1000)
        }
        for hz in (440, 800, 1000):
            self.assertGreater(mags[hz], 2, f"hz={hz} weak: {mags}")

    def test_reject_ambiguous_audio_and_invalid_options(self):
        seq = track(("A", 0, 30, 1, 0))
        self.infos["A"] = {"streams": [{"codec_type": "audio", "channels": 2}] * 2}
        with self.assertRaisesRegex(ValueError, "mono/stereo"):
            self.render(seq)
        with self.assertRaisesRegex(ValueError, "true or false"):
            self.render(seq, mute="false")
        with self.assertRaisesRegex(ValueError, "music_db"):
            self.render(seq, music_db=math.nan)

    def test_never_loop_overwrite_or_cut_voice(self):
        seq = track(("A", 0, 30, 1, 0))
        with self.assertRaisesRegex(ValueError, "shorter"):
            self.render(seq, mute=True, music=tone(self.root / "short.wav", .9))
        with self.assertRaisesRegex(ValueError, "exceeds"):
            self.render(seq, mute=True, voice=tone(self.root / "long.wav", 1.1))
        self.dest.write_bytes(b"archive")
        with self.assertRaisesRegex(ValueError, "destination"):
            self.render(seq, mute=True)
        self.assertEqual(self.dest.read_bytes(), b"archive")

    def test_fractional_frame_audio_boundaries(self):
        self.add_source("A", 0)
        seq = track(("A", 0, 12, 1, 0), ("A", 12, 30, 1, 0), ("A", 30, 61, 1, 5),
                    fps="30000/1001")
        res = self.render(seq)
        self.assertEqual(res["samples"], round(Fraction(56 * 48000 * 1001, 30000)))


if __name__ == "__main__":
    unittest.main()
