"""Classify an evidence sheet. Does not inspect, approve or rename any media."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import math
import re
from pathlib import Path
import sys

from inventory import _unique_object

ALWAYS = {"decode", "duration", "format", "playback", "story", "sound", "boundaries"}
CONDITIONAL = {"cuts", "identity", "sync", "loudness", "text", "repair", "extras",
               "opening", "outcome", "physics", "layout"}
STATES = {"PASS", "FAIL", "NOT_CHECKED", "NOT_APPLICABLE"}


def independent_record(sheet):
    record = sheet.get("independent_review")
    if not isinstance(record, dict):
        return False
    for key in ("editor", "reviewer", "viewed_at", "log", "sha256"):
        if not isinstance(record.get(key), str) or not record[key].strip():
            return False
    try:
        when = datetime.fromisoformat(record["viewed_at"].replace("Z", "+00:00"))
    except ValueError:
        return False
    return (record["editor"].strip().casefold() != record["reviewer"].strip().casefold()
            and when.tzinfo is not None and record.get("full_playback_1x") is True
            and bool(re.fullmatch("[0-9a-f]{64}", record["sha256"]))
            and record["sha256"] == sheet.get("sha256"))


def classify(sheet: dict) -> dict:
    if not isinstance(sheet, dict) or set(sheet) - {
            "sha256", "required", "independent_review"} != {"export", "checks"}:
        raise ValueError("Expected export and checks")
    output = sheet["export"]
    rows = sheet["checks"]
    if not isinstance(rows, dict):
        raise ValueError("checks must be an object")
    if output is None:
        return {"status": "NO_EXPORT"}
    if not isinstance(output, str) or not output.strip():
        raise ValueError("Use a verified export identifier, or null without evidence")
    required = sheet.get("required", [])
    if not isinstance(required, list) or not all(isinstance(k, str) and k.strip() for k in required):
        raise ValueError("Expected required check names")
    failed, pending = [], []
    keys = ALWAYS | CONDITIONAL | set(rows) | set(required)
    if "independent_review" in sheet:
        keys.add("independent_review")
    for key in sorted(keys):
        row = rows.get(key, {"status": "NOT_CHECKED", "evidence": ""})
        if key == "loudness" and isinstance(row, dict) and "measurement" in row:
            row = row.copy()
            values = row.pop("measurement")
            if (not isinstance(values, dict) or set(values) != {"LUFS_I", "dBTP"} or
                    not all(type(v) in (int, float) and math.isfinite(v) for v in values.values())):
                raise ValueError("Invalid loudness measurement")
        if not isinstance(row, dict) or set(row) != {"status", "evidence"} or not key.strip():
            raise ValueError(f"Invalid record: {key}")
        state = row["status"]
        proof = row["evidence"]
        measured = key == "loudness" and state == "MEASURED"
        if not isinstance(state, str) or (state not in STATES and not measured) or not isinstance(proof, str):
            raise ValueError(f"Invalid status or evidence: {key}")
        if state == "FAIL":
            failed.append(key)
        elif (not proof.strip() or state == "NOT_CHECKED" or measured or
              (key == "independent_review" and not independent_record(sheet)) or
              (key in required and state != "PASS") or
              (state == "NOT_APPLICABLE" and key not in CONDITIONAL)):
            pending.append(key)
    status = "DRAFT" if failed else "REVIEW" if pending else "FINAL"
    return {"status": status, "export": output, "failed": failed,
            "pending": pending, "scope": "declared evidence only, not media verification"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sheet", type=Path)
    args = parser.parse_args()
    try:
        result = classify(json.loads(args.sheet.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_object))
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result["status"] == "FINAL" else 1


if __name__ == "__main__":
    sys.exit(main())
