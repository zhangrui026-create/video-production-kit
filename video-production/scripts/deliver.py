"""Reconcile reviewed files, individual evidence, a project ledger and an actual handoff."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import budget
import inventory
import release
from timeline import name, require


def read(root: Path, file: str) -> dict:
    path = (root / name(file, "evidence file")).resolve()
    require(path.is_relative_to(root.resolve()), "Keep control files in the order folder or below")
    result = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=inventory._unique_object)
    require(isinstance(result, dict), f"Expected JSON object: {file}")
    return result


def review_film(root, path, item, actual, extras):
    if not actual or not actual["size"]:
        return {"status": "NO_EXPORT", "reason": "No nonempty file verified in this package"}
    if item is None:
        return {"status": "REVIEW", "pending": ["review"]}
    require(isinstance(item, dict) and set(item) - {"required_layouts"} == {"review", "proof", "required"},
            f"{path}: expected review, proof and required")
    sheet = read(root, item["review"])
    result = release.classify(sheet)
    if result["status"] == "NO_EXPORT":
        return {"status": "REVIEW", "pending": ["sheet.export"]}
    required = item["required"]
    require(isinstance(required, list) and all(name(k, "required check") for k in required),
            "Expected a list of hard requirements")
    checks = sheet["checks"]
    failed, pending = set(result["failed"]), set(result["pending"])
    if sheet["export"] != path:
        failed.add("export.path")
    if not sheet.get("sha256"):
        pending.add("review.sha256")
    elif sheet["sha256"] != actual["sha256"]:
        failed.add("review.sha256")
    mandatory = set(required)
    if extras:
        mandatory.add("extras")
    expected = item.get("required_layouts", [])
    require(isinstance(expected, list) and all(name(k, "required layout") for k in expected)
            and len(set(expected)) == len(expected), "Invalid required_layouts")
    if expected:
        mandatory.add("layout")
    proof = item["proof"]
    if isinstance(proof, str):
        try:
            evidence = read(root, proof)
        except (ValueError, OSError) as exc:
            evidence = None
            pending.add(f"proof: {exc}")
    else:
        evidence = None
    if evidence is not None:
        if evidence.get("sha256") != actual["sha256"]:
            failed.add("proof.sha256")
        if evidence.get("status") == "FAIL" or evidence.get("failed"):
            failed.add("proof")
        flags = evidence.get("review_regions")
        if not isinstance(flags, list) or not all(isinstance(x, str) for x in flags):
            pending.add("proof.review_regions")
            flags = []
        if evidence.get("status") != "PASS" and not (evidence.get("status") == "NOT_CHECKED" and flags):
            pending.add("proof")
        mandatory.update("verify." + k for k in flags)
    elif not (isinstance(proof, dict) and set(proof) == {"manual"}
              and isinstance(proof["manual"], str) and proof["manual"].strip()):
        pending.add("proof")
    layouts = evidence.get("layouts", {}) if evidence else {}
    for key in expected:
        row = layouts.get(key) if isinstance(layouts, dict) else None
        if isinstance(row, dict) and (row.get("status") == "FAIL" or row.get("issues")):
            failed.add("layout." + key)
        elif not (isinstance(row, dict) and row.get("status") == "PASS"
                  and row.get("issues") == [] and row.get("unchecked") == []
                  and type(row.get("frame")) is int and row["frame"] >= 0
                  and isinstance(row.get("basis"), str) and row["basis"].strip()):
            mandatory.add("verify.layout." + key)
    for key in mandatory:
        if checks.get(key, {}).get("status") not in ("PASS", "FAIL"):
            pending.add(key)
    return {"status": "DRAFT" if failed else "REVIEW" if pending else "FINAL",
            "layout_advice": evidence.get("layout_advice", {}) if evidence else {},
            "failed": sorted(failed), "pending": sorted(pending), "sha256": actual["sha256"]}


def audit(order: Path, target: Path) -> dict:
    root = order.parent
    config = read(root, order.name)
    require(set(config) == {"inventory", "budget", "films"}, "Expected inventory, budget, films")
    manifest = read(root, config["inventory"])
    listing = inventory.audit(manifest, target)
    inventory._contract(manifest)
    films = {x["path"] for x in manifest["files"] if x["is_film"]}
    require(films and isinstance(config["films"], dict), "Declare actual films and reviews")
    require(not set(config["films"]) - films, "Review path absent from film manifest")
    policy = config["budget"]
    if isinstance(policy, dict) and set(policy) == {"free"}:
        ledger = {"status": "PASS", "basis": name(policy["free"], "free project rationale")}
    else:
        try:
            ledger = budget.audit(read(root, policy))
        except (ValueError, OSError) as exc:
            ledger = {"status": "NOT_CHECKED", "issues": [str(exc)]}
    reviews = {}
    for path in sorted(films):
        try:
            reviews[path] = review_film(root, path, config["films"].get(path),
                                        listing["files"].get(path), len(manifest["files"]) > len(films))
        except (OSError, ValueError) as exc:
            reviews[path] = {"status": "REVIEW", "pending": [str(exc)]}
    states = {r["status"] for r in reviews.values()}
    controls = {ledger["status"], listing["status"]}
    if states == {"NO_EXPORT"}:
        status = "NO_EXPORT"
    elif "FAIL" in controls or "DRAFT" in states:
        status = "DRAFT"
    elif controls != {"PASS"} or states != {"FINAL"}:
        status = "REVIEW"
    else:
        status = "FINAL"
    return {"status": status, "inventory": listing, "budget": ledger, "films": reviews,
            "scope": "real inventory and supplied evidence only; no independent playback or billing access"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("order", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    try:
        result = audit(args.order, args.target)
    except (ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result["status"] != "FINAL")


if __name__ == "__main__":
    sys.exit(main())
