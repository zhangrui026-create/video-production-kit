"""Offline installation smoke test. No media, writes or paid calls."""
from __future__ import annotations

from fractions import Fraction
import json
from pathlib import Path
import re
import shutil
import sys

import budget
import deliver
import direct
import inventory
import inkbox
import layout
import proof
import release
from timeline import require


def run(root: Path) -> dict:
    entry = (root / "SKILL.md").read_text(encoding="utf-8")
    require("# 通用视频制作 2.3" in entry, "Unexpected skill version")
    for doc in [root / "SKILL.md", *root.glob("references/*.md"), *root.glob("assets/*.md")]:
        for link in re.findall(r"\]\(([^)]+)\)", doc.read_text(encoding="utf-8")):
            if not link.startswith("https://"):
                require((doc.parent / link).is_file(), f"Missing {doc.name} -> {link}")

    def sample(file):
        return deliver.read(root / "assets", file + ".json")

    inventory.load_manifest(root / "assets/inventory.json")
    require(set(sample("order")) == {"inventory", "films", "budget"}, "Missing order fields")
    require(release.classify(sample("release"))["status"] == "NO_EXPORT", "Unsafe default")
    require(direct.assemble(sample("takes"))["status"] == "BLOCKED", "Unreviewed takes accepted")
    plan = sample("proof-plan")
    result = proof.coverage(plan["coverage"]["demo"], plan["frames"], Fraction(plan["fps"]))
    require(result["frames"] == 120 and result["overlap_removed"] == 10, "Unexpected overlap")
    preview = sample("layout-plan")
    require(callable(inkbox.measure), "Missing pixel measurement tool")
    original = layout.audit(preview)["layouts"]["camera_card"]
    require(original["status"] == "PASS" and not original["advice"], "Layout control failed")
    card = preview["layouts"]["camera_card"]
    card["text"]["label"]["box"][1] += 14
    shifted = layout.audit(preview)["layouts"]["camera_card"]
    require(shifted["buttons"]["cta"]["center_shift"] == [0, -7] and shifted["advice"],
            "Misaligned label not detected")
    card["text"]["label"]["box"][2] = 1080
    require(layout.audit(preview)["status"] == "FAIL", "Caption overflow was not blocked")
    ledger = {"unit": "test", "categories": {"demo": {"limit": "10", "approval": "simulation"}},
              "entries": [{"category": "demo", "id": "one", "purpose": "test", "max": "8"}]}
    next_item = {"id": "two", "category": "demo", "purpose": "test", "max": "3"}
    require(budget.preflight(ledger, next_item)["status"] == "FAIL", "Overspend was not blocked")
    require(budget.preflight(ledger, dict(next_item, max="2"))["status"] == "PASS",
            "Exact limit should be accepted")
    return {"skill": "video-production 2.3", "offline_checks": "PASS", "layout_checks": "PASS",
            "host_tools_on_path": {key: bool(shutil.which(key)) for key in ("ffmpeg", "ffprobe")},
            "python": sys.version.split()[0], "scope": "templates and dry runs only, use autocut.py --doctor for media tools"}


if __name__ == "__main__":
    try:
        print(json.dumps(run(Path(__file__).resolve().parents[1]), ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)
