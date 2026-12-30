"""Exercise media evidence checks without opening any media or network source."""

import argparse
import contextlib
import importlib.util
import io
import json
import subprocess
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "video-production/scripts/media_check.py"
SPEC = importlib.util.spec_from_file_location("media_check", SCRIPT)
media = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(media)


def sample() -> dict:
    return {
        "format": {"start_time": "0", "duration": "15"},
        "streams": [
            {"index": 0, "codec_type": "video", "start_pts": 0,
             "duration_ts": 450, "time_base": "1/30"},
            {"index": 1, "codec_type": "audio", "duration": "15", "start_time": "0"},
        ]
    }


class MediaTests(unittest.TestCase):
    def test_ticks_override_rounded_duration(self):
        data = sample()
        self.assertEqual(media.limit_check(data, Fraction(15))["status"], "PASS")
        data["streams"][0].update(time_base="1001/30000", duration="15")
        self.assertEqual(media.limit_check(data, Fraction(15))["over"], ["0"])

    def test_offset_audio_and_container(self):
        data = sample()
        data["format"]["duration"] = "15.0001"
        data["streams"][1]["start_time"] = "0.004"
        result = media.limit_check(data, Fraction(15))
        self.assertEqual(result["over"], ["container", "1"])
        del data["streams"][0]["duration_ts"]
        self.assertEqual(media.limit_check(data, Fraction(15))["status"], "FAIL")

    def test_missing_duration_is_unverified(self):
        data = sample()
        del data["streams"][1]["duration"]
        self.assertEqual(media.limit_check(data, Fraction(15))["status"], "NOT_CHECKED")

    def test_probe_effort_does_not_accept_cover_art(self):
        data = sample()
        data["streams"][0]["disposition"] = {"attached_pic": 1}
        fake = subprocess.CompletedProcess([], 0, json.dumps(data), "")
        with patch.object(media, "run", return_value=fake) as run:
            with self.assertRaisesRegex(ValueError, "cover art"):
                media.probe(SCRIPT, 30)
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("-protocol_whitelist") + 1], "file")

    def test_loudness_uses_input(self):
        log = 'log\n{"input_i":"-18.2","input_tp":"-1.20","output_i":"-24.00"}\n'
        with patch.object(media, "run", return_value=subprocess.CompletedProcess([], 0, "", log)):
            result = media.measure(SCRIPT, 5, 1)
        self.assertEqual(result, {"status": "MEASURED", "LUFS_I": "-18.2", "dBTP": "-1.20"})

    def test_decode_and_timeout(self):
        with patch.object(media, "run", return_value=subprocess.CompletedProcess([], 1, "", "bad")):
            self.assertEqual(media.measure(SCRIPT, 1)["status"], "FAIL")
        with patch.object(media, "run", side_effect=subprocess.TimeoutExpired("ffmpeg", 1)):
            self.assertEqual(media.measure(SCRIPT, 1)["status"], "NOT_CHECKED")

    def test_no_audio(self):
        data = sample()
        data["streams"].pop()
        args = argparse.Namespace(file=SCRIPT, timeout=10, max_seconds=None, decode=False, loudness=True)
        out = io.StringIO()
        with patch.object(media, "probe", return_value=data), contextlib.redirect_stdout(out):
            self.assertEqual(media.inspect(args), 2)
        self.assertEqual(json.loads(out.getvalue())["loudness"]["status"], "NOT_APPLICABLE")

    def test_missing_file(self):
        out = io.StringIO()
        with patch("sys.argv", ["media_check.py", str(SCRIPT.parent)]), contextlib.redirect_stdout(out):
            self.assertEqual(media.main(), 2)
        self.assertEqual(json.loads(out.getvalue())["status"], "NOT_CHECKED")


if __name__ == "__main__":
    unittest.main()
