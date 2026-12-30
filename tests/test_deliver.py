"""End-to-end evidence reconciliation on temporary local file sets."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "video-production"
sys.path.insert(0, str(SKILL / "scripts"))
import deliver


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "files"
        self.folder.mkdir()
        self.manifest = {"files": [{"path": "film.mp4", "is_film": True}]}
        self.item = {"review": "sheet.json", "proof": "proof.json", "required": ["physics"]}
        self.config = {"inventory": "inventory.json", "budget": {"free": "test only"},
                       "films": {"film.mp4": self.item}}
        self.sheet = json.loads((SKILL / "assets/release.json").read_text(encoding="utf-8"))
        # Simulated assertions exercise the reconciler, never the actual media decoder.
        self.data = b"fixture"
        (self.folder / "film.mp4").write_bytes(self.data)
        sha = hashlib.sha256(self.data).hexdigest()
        self.sheet.update(export="film.mp4", sha256=sha)
        for row in self.sheet["checks"].values():
            row.update(status="PASS", evidence="simulated frame check")
        self.proof = {"status": "PASS", "sha256": sha, "failed": [], "review_regions": []}

    def write(self, file, data):
        (self.root / file).write_text(json.dumps(data), encoding="utf-8")

    def run_check(self, target=None):
        for file, value in [("inventory.json", self.manifest), ("sheet.json", self.sheet),
                            ("proof.json", self.proof), ("order.json", self.config)]:
            self.write(file, value)
        return deliver.audit(self.root / "order.json", target or self.folder)

    def test_valid_and_changed_package(self):
        self.assertEqual(self.run_check()["status"], "FINAL")
        bundle = self.root / "result.zip"
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.writestr("film.mp4", b"new version")
        result = self.run_check(bundle)
        self.assertEqual(result["status"], "DRAFT")
        self.assertEqual(result["films"]["film.mp4"]["failed"], ["proof.sha256", "review.sha256"])

    def test_missing_other_film_or_sheet(self):
        self.manifest["files"].append({"path": "B.mp4", "is_film": True})
        result = self.run_check()
        self.assertEqual(result["status"], "DRAFT")
        self.assertEqual(result["films"]["B.mp4"]["status"], "NO_EXPORT")
        (self.folder / "B.mp4").write_bytes(b"second")
        self.assertEqual(self.run_check()["status"], "REVIEW")

    def test_no_export(self):
        other = self.root / "empty"
        other.mkdir()
        self.assertEqual(self.run_check(other)["status"], "NO_EXPORT")

    def test_missing_or_failed_proof(self):
        self.proof["status"] = "FAIL"
        self.assertEqual(self.run_check()["status"], "DRAFT")
        self.item["proof"] = "unavailable.json"
        self.assertEqual(self.run_check()["status"], "REVIEW")
        self.sheet["checks"]["story"]["status"] = "FAIL"
        self.assertEqual(self.run_check()["status"], "DRAFT")

    def test_hard_and_optional_checks(self):
        self.item["proof"] = {"manual": "inspection log A1"}
        self.sheet["checks"]["opening"]["status"] = "NOT_APPLICABLE"
        self.assertEqual(self.run_check()["status"], "FINAL")
        self.sheet["checks"]["physics"]["status"] = "NOT_APPLICABLE"
        self.assertEqual(self.run_check()["status"], "REVIEW")
        self.sheet["checks"]["physics"]["status"] = "FAIL"
        self.assertEqual(self.run_check()["status"], "DRAFT")

    def test_flags_require_resolution(self):
        self.proof.update(status="NOT_CHECKED", review_regions=["cut-30"])
        self.assertEqual(self.run_check()["status"], "REVIEW")
        self.sheet["checks"]["verify.cut-30"] = {"status": "PASS", "evidence": "manual pair"}
        self.assertEqual(self.run_check()["status"], "FINAL")
        del self.sheet["checks"]["outcome"]
        self.assertEqual(self.run_check()["status"], "REVIEW")

    def test_attachments_must_be_examined(self):
        self.manifest["files"].append({"path": "film.srt", "is_film": False})
        self.assertEqual(self.run_check()["status"], "DRAFT")
        (self.folder / "film.srt").write_bytes(b"subtitle")
        self.sheet["checks"]["extras"]["status"] = "NOT_APPLICABLE"
        self.assertEqual(self.run_check()["status"], "REVIEW")

    def test_real_ledger_status(self):
        self.config["budget"] = "ledger.json"
        self.assertEqual(self.run_check()["status"], "REVIEW")
        entry = {"id": "test", "max": "1.5", "category": "video", "purpose": "test"}
        data = {"unit": "points", "categories": {"video": {"limit": "2", "approval": "test"}},
                "entries": [entry]}
        self.write("ledger.json", data)
        self.assertEqual(self.run_check()["status"], "REVIEW")
        entry.update(actual="2.05", receipt="receipt-1")
        self.write("ledger.json", data)
        result = self.run_check()
        self.assertEqual(result["status"], "DRAFT")
        self.assertEqual(result["films"]["film.mp4"]["status"], "FINAL")

    def test_extra_and_duplicate_order_keys(self):
        self.config["films"]["unexpected"] = self.item
        with self.assertRaises(ValueError):
            self.run_check()
        (self.root / "order.json").write_text('{"budget":1,"budget":2}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            deliver.audit(self.root / "order.json", self.folder)


if __name__ == "__main__":
    unittest.main()
