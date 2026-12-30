"""Pixel evidence tests with a generated RGBA fixture and bundled silent media."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "video-production/scripts"
sys.path.insert(0, str(SCRIPTS))
import inkbox


def logo() -> bytes:
    def chunk(key, data):
        return struct.pack(">I", len(data)) + key + data + struct.pack(">I", zlib.crc32(key+data))

    def pixel(x, y):
        if 4 <= x < 9 and 3 <= y < 6:
            return bytes([255, 180, 220, 255])
        if 2 <= x < 11 and 1 <= y < 8:
            return bytes([90, 60, 10, 255])
        return bytes([240, 250, 220, 255])

    rows = b"".join(b"\0"+b"".join(pixel(x, y) for x in range(13)) for y in range(9))
    header = struct.pack(">IIBBBBB", 13, 9, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) +
            chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


class PixelEvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.input = Path(temp.name) / "panel 100%.PNG"
        self.input.write_bytes(logo())
        self.outer = "button 0 0 13 9 g dark 100".split()
        self.inner = "label 3 2 10 7 g light 179".split()

    def invoke(self, code, *args):
        proc = subprocess.run([sys.executable, "-B", SCRIPTS / "inkbox.py", self.input, *args],
                              timeout=30, capture_output=True)
        self.assertEqual(proc.returncode, code, proc.stderr)
        return json.loads(proc.stdout)

    def test_two_regions_single_frame_and_half_open_coordinates(self):
        with patch.object(inkbox.analysis, "ffmpeg", wraps=inkbox.analysis.ffmpeg) as decode:
            result = inkbox.measure(self.input, 0, [self.outer, self.inner])
        self.assertEqual(decode.call_count, 1)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["sha256"], hashlib.sha256(logo()).hexdigest())
        self.assertEqual((result["size"], result["frame"]), ([13, 9], 0))
        outer, inner = (result["regions"][key] for key in ("button", "label"))
        self.assertEqual((outer["box"], outer["pixels"]), ([2, 1, 11, 8], 48))
        self.assertEqual((inner["box"], inner["pixels"]), ([4, 3, 9, 6], 15))
        self.assertEqual(self.invoke(0, "--roi", *self.outer, "--roi", *self.inner), result)

    def test_unmatched_border_and_exact_threshold(self):
        result = self.invoke(1, "--roi", *self.outer, "--roi", *self.inner[:-1], "180",
                             "--roi", "edge", "2", "0", "13", "9", "gray", "dark", "90")
        self.assertEqual(result["status"], "NOT_CHECKED")
        regions = result["regions"]
        self.assertEqual(regions["button"]["flags"], [])
        self.assertEqual(regions["label"]["flags"], ["empty"])
        self.assertEqual(regions["label"]["pixels"], 0)
        self.assertIsNone(regions["label"]["box"])
        self.assertEqual(regions["edge"]["flags"], ["touches_roi_border"])

    def test_bad_requests_and_transparent_background(self):
        spec = inkbox.parse_rois([self.outer], (13, 9))["button"]
        result = inkbox.bounds(bytes(13*9*4), 13, spec)
        self.assertEqual(result["flags"], ["composite_alpha_first"])
        self.assertIsNone(result["box"])
        for rois in ([], [self.outer, self.outer], [self.outer[:-1]],
                     [self.outer[:-1]+["256"]], [self.outer[:-3]+["a", "dark", "72"]],
                     [self.outer[:-2]+["darker", "72"]], ["bad 5 3 5 7 g dark 10".split()],
                     ["bad 5 3 14 7 r dark 10".split()]):
            with self.subTest(rois=rois), self.assertRaises(ValueError):
                inkbox.parse_rois(rois, (13, 9))
        self.assertEqual(self.invoke(2, "--frame", "-1", "--roi", *self.outer)["status"], "NOT_CHECKED")
        self.assertEqual(self.invoke(2, "--frame", "1", "--roi", *self.outer)["status"], "NOT_CHECKED")

    def test_jpeg_and_last_decodable_movie_frame(self):
        jpg = ROOT / "examples/coast_review/frames/group0_0001.jpg"
        movie = ROOT / "examples/coast/01.mp4"
        rois = ["sample 5 5 13 10 b light 255".split()]
        for source, frame in ((jpg, 0), (movie, 113)):
            result = inkbox.measure(source, frame, rois)
            self.assertEqual(result["frame"], frame)
            self.assertEqual(result["regions"]["sample"]["flags"], ["empty"])
        with self.assertRaisesRegex(ValueError, "Frame 114"):
            inkbox.measure(movie, 114, rois)


if __name__ == "__main__":
    unittest.main()
