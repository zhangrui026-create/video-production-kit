"""Verify portable handoff and optional adapter calls without installing an editor."""
import csv
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "video-production/scripts"))
import edit_handoff as bridge
import timeline


class HandoffTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT, prefix="导入测试 ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "segments").mkdir()
        self.clips = [self.root / "segments" / name for name in ("甲.mp4", "乙.mp4")]
        self.mix = self.root / "混音.wav"
        self.text = self.root / "字幕.srt"
        for path in [*self.clips, self.mix, self.text]:
            path.write_bytes(b"synthetic fixture")
        self.edl = {
            "fps": 30, "target_frames": 30, "sources": {"A": {"fps": 30, "frames": 30}},
            "events": [
                {"id": "=A1", "source": "A", "start": 0, "end": 11, "in": 0, "out": 11},
                {"id": "B", "source": "A", "start": 11, "end": 30, "in": 11, "out": 30},
            ],
        }

    def write(self, audio=True):
        return bridge.write_handoff(timeline.validate(self.edl), self.root, self.clips,
                                    self.mix if audio else None, self.text if audio else None,
                                    1920, 1080)

    def test_order_and_timing(self):
        info = self.write()
        self.assertEqual(info["draft"], "NOT_CREATED")
        with (self.root / info["order"]).open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(rows[1][1:6], ["'=A1", "segments/甲.mp4", "0", "11", "11"])
        self.assertEqual(rows[1][7], "00:00:00.367")
        self.assertEqual(rows[2][6:8], ["00:00:00.367", "00:00:01.000"])
        self.assertIn("混音.wav", (self.root / info["guide"]).read_text(encoding="utf-8"))
        self.assertNotIn(str(self.root), (self.root / info["manifest"]).read_text(encoding="utf-8"))
        with self.assertRaises(FileExistsError):
            self.write()

    def test_refuse_overlap_and_missing_clips(self):
        self.edl["events"][1].update(start=10, end=29, overlap=1)
        self.edl["target_frames"] = 29
        with self.assertRaisesRegex(ValueError, "Hard cuts"):
            self.write()
        self.clips.pop()
        with self.assertRaisesRegex(ValueError, "One clip"):
            self.write()
        self.assertFalse((self.root / bridge.ORDER).exists())

    def test_fractional_rate_manual_only(self):
        self.edl["fps"] = self.edl["sources"]["A"]["fps"] = "30000/1001"
        self.write(audio=False)
        with self.assertRaisesRegex(ValueError, "integer fps"):
            bridge.make_draft(self.root)
        guide = (self.root / bridge.GUIDE).read_text(encoding="utf-8")
        self.assertIn("00:00:01.001", guide)
        self.assertNotIn("--draft", guide)

    def test_reject_external_media(self):
        self.write()
        manifest = self.root / bridge.MANIFEST
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["clips"][0]["path"] = "../elsewhere.mp4"
        manifest.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "inside this delivery"):
            bridge.make_draft(self.root)

    @patch.object(bridge.metadata, "version", return_value="unsupported")
    def test_wrong_adapter_version(self, _):
        self.write()
        with self.assertRaisesRegex(ValueError, "0.3.1"):
            bridge.make_draft(self.root)
        self.assertFalse((self.root / "draft-staging").exists())

    @patch.object(bridge, "_library")
    def test_adapter_call_contract(self, library):
        self.write()
        api = library.return_value
        script = Mock(duration=1_000_000)
        api.trange.side_effect = lambda a, b: (a, b)
        api.VideoMaterial.side_effect = [SimpleNamespace(duration=367000),
                                         SimpleNamespace(duration=633000)]
        api.AudioMaterial.return_value.duration = 1_000_000

        def factory(directory):
            output = Path(directory) / "AutoCut"
            output.mkdir()
            script.save.side_effect = lambda: (output / "simulated").write_bytes(b"fake")
            return Mock(create_draft=Mock(return_value=script))

        api.DraftFolder.side_effect = factory
        report = bridge.make_draft(self.root)
        self.assertEqual(report["draft"], "GENERATED_UNVERIFIED")
        self.assertEqual(report["playback"], "NOT_CHECKED")
        self.assertEqual(report["segments"], 2)
        self.assertEqual(len(report["warnings"]), 1)
        self.assertEqual([c.args[1] for c in api.VideoSegment.call_args_list],
                         [(0, 366667), (366667, 633333)])
        self.assertEqual(script.add_segment.call_count, 3)
        script.import_srt.assert_called_once_with(str(self.text.resolve()), track_name="captions")
        self.assertTrue((Path(report["folder"]) / "simulated").is_file())
        with self.assertRaises(FileExistsError):
            bridge.make_draft(self.root)
