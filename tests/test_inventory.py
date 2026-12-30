"""Delivery contract tests using temporary files, not playable media."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import warnings
import zipfile

SKILL = Path(__file__).resolve().parents[1] / "video-production"
sys.path.insert(0, str(SKILL / "scripts"))
import inventory


def contract(*names: str) -> dict:
    return {"files": [{"path": name, "is_film": i == 0} for i, name in enumerate(names)]}


class InventoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "delivery"
        self.folder.mkdir()
        self.bundle = self.root / "delivery.zip"
        self.manifest = self.root / "contract.json"

    def pack(self, *names: str) -> None:
        with zipfile.ZipFile(self.bundle, "w") as archive, warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Duplicate name:", category=UserWarning)
            for name in names:
                archive.writestr(name, b"" if name.endswith("/") else b"content")

    def test_same_directory_and_zip_results(self):
        payload = b"synthetic" * (inventory.CHUNK_BYTES // 8)
        digest = hashlib.sha256(payload).hexdigest()
        files = {"clip/v1.mp4": payload, "source.mp4": b"shot"}
        doc = contract(*files)
        doc["files"][0]["sha256"] = digest.upper()
        (self.folder / "clip").mkdir()
        with zipfile.ZipFile(self.bundle, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("clip/", b"")
            for name, data in files.items():
                archive.writestr(name, data)
                (self.folder / name).write_bytes(data)
        with patch.object(zipfile.ZipFile, "extractall", side_effect=AssertionError), \
                patch.object(zipfile.ZipFile, "read", side_effect=AssertionError):
            result = inventory.audit(doc, self.bundle)
        self.assertEqual(result, inventory.audit(doc, self.folder))
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["files"]["clip/v1.mp4"],
                         {"is_film": True, "size": len(payload), "sha256": digest})
        self.assertFalse(result["files"]["source.mp4"]["is_film"])

    def test_references_in_a_note_do_not_deliver_files(self):
        doc = contract("A.mp4", "B.mp4", "交付.md", "A.srt", "B.srt", "cover.jpg")
        doc["files"][1]["is_film"] = True
        self.pack("A.mp4", "B.mp4", "交付.md")
        result = inventory.audit(doc, self.bundle)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["missing"], ["A.srt", "B.srt", "cover.jpg"])
        self.assertTrue(result["files"]["B.mp4"]["is_film"])

    def test_exact_paths_and_extra_files(self):
        self.pack("left/film.mp4", "right/film.mp4", ".DS_Store")
        result = inventory.audit(contract("film.mp4"), self.bundle)
        self.assertEqual(result["missing"], ["film.mp4"])
        self.assertEqual(result["extra"], [".DS_Store", "left/film.mp4", "right/film.mp4"])
        result = inventory.audit(contract("left/film.mp4", "right/film.mp4"), self.bundle)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["extra"], [".DS_Store"])

    def test_matching_payload_across_paths_is_reported(self):
        self.pack("A.srt", "B.srt")
        result = inventory.audit(contract("A.srt", "B.srt"), self.bundle)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["duplicate_content"], [["A.srt", "B.srt"]])

    def test_empty_and_replaced_files(self):
        path = self.folder / "clip.mp4"
        path.touch()
        doc = contract(path.name)
        self.assertEqual(inventory.audit(doc, self.folder)["status"], "FAIL")
        path.write_bytes(b"new edit")
        doc["files"][0]["sha256"] = hashlib.sha256(b"old edit").hexdigest()
        result = inventory.audit(doc, self.folder)
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("SHA-256 mismatch", result["errors"][0])
        self.assertEqual(result["files"][path.name]["sha256"],
                         hashlib.sha256(b"new edit").hexdigest())

    def test_unsafe_paths(self):
        for name in ("../escape", "/abs", "./file", "file/../escape", "dir//file",
                     "C:/film", "dir\\file", "CON.txt", "x:stream", "file. ", "f\nile"):
            with self.subTest(name=name):
                self.pack(name)
                result = inventory.audit(contract("film"), self.bundle)
                self.assertEqual(result["status"], "FAIL")
                self.assertIn("Unsafe", result["errors"][0])
                self.assertEqual(inventory.audit(contract(name), self.folder)["status"],
                                 "NOT_CHECKED")
        self.assertFalse((self.root / "escape").exists())

    def test_duplicate_paths_aliases_and_file_directory_conflicts(self):
        for names in (("a", "a"), ("A", "a"), ("A/file", "a/other"),
                      ("é", "e\u0301"), ("a", "a/b"), ("file/sub", "file")):
            with self.subTest(names=names):
                self.pack(*names)
                result = inventory.audit(contract("film"), self.bundle)
                self.assertEqual(result["status"], "FAIL")
                self.assertRegex(result["errors"][0], "Ambiguous|Duplicate")
                self.assertEqual(inventory.audit(contract(*names), self.folder)["status"],
                                 "NOT_CHECKED")

    def test_directory_and_zip_links(self):
        target = self.root / "original"
        target.write_bytes(b"external")
        with zipfile.ZipFile(self.bundle, "w") as archive:
            item = zipfile.ZipInfo("film")
            item.create_system = 3
            item.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(item, b"../original")
        self.assertEqual(inventory.audit(contract("film"), self.bundle)["status"], "FAIL")
        link = self.folder / "film"
        try:
            link.symlink_to(target)
        except PermissionError:
            # Some Windows accounts cannot create a symlink.
            with patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=stat.S_IFLNK)):
                self.assertEqual(inventory.audit(contract("film"), self.folder)["status"], "FAIL")
        else:
            self.assertEqual(inventory.audit(contract("film"), self.folder)["status"], "FAIL")

    def test_missing_corrupt_and_unreadable(self):
        doc = contract("film")
        self.assertEqual(inventory.audit(doc, self.bundle)["status"], "NOT_CHECKED")
        self.bundle.write_bytes(b"invalid")
        self.assertEqual(inventory.audit(doc, self.bundle)["status"], "FAIL")
        self.pack("film")
        with patch.object(zipfile.ZipFile, "open", side_effect=PermissionError("denied")):
            self.assertEqual(inventory.audit(doc, self.bundle)["status"], "NOT_CHECKED")
        self.bundle.write_bytes(self.bundle.read_bytes().replace(b"content", b"altered"))
        self.assertEqual(inventory.audit(doc, self.bundle)["status"], "FAIL")

    def test_contract_and_cli(self):
        inventory.load_manifest(SKILL / "assets/inventory.json")
        self.manifest.write_text('{"files": [], "files": []}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Duplicate JSON key"):
            inventory.load_manifest(self.manifest)
        for row in ({"path": "a"}, {"is_film": False}, {"path": "a", "is_film": 1},
                    {"path": "a", "is_film": True, "sha256": ""},
                    {"path": "a", "is_film": False, "hash": "abc"}):
            self.assertEqual(inventory.audit({"files": [row]}, self.folder)["status"],
                             "NOT_CHECKED")
        self.pack("film")
        for source, code, status in ((contract(), 2, "NOT_CHECKED"),
                                     (contract("other"), 1, "FAIL"),
                                     (contract("film"), 0, "PASS")):
            self.manifest.write_text(json.dumps(source), encoding="utf-8")
            run = subprocess.run([sys.executable, "-B", str(SKILL / "scripts/inventory.py"),
                                  str(self.manifest), str(self.bundle)], capture_output=True,
                                 timeout=15, check=False)
            self.assertEqual(run.returncode, code, run.stderr)
            self.assertEqual(json.loads(run.stdout)["status"], status)


if __name__ == "__main__":
    unittest.main()
