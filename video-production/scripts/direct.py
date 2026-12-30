"""Assemble a hard-cut EDL from reviewed takes in editorial preference order."""
from __future__ import annotations

import argparse
from fractions import Fraction
import json
from pathlib import Path
import sys

import timeline
from timeline import endpoint, name, natural, ratio, require


def inspect_take(take: dict, slot: dict, sources: dict, fps: Fraction, start: int) -> str:
    """Return the first editorial exclusion. A malformed input is an error."""
    require(isinstance(take, dict) and set(take) <= {
        "source", "in", "out", "status", "evidence", "marks", "entry", "exit"
    }, "Invalid take fields")
    key = name(take.get("source"), "source")
    require(key in sources, f"Unknown source {key}")
    src = sources[key]
    require(isinstance(src, dict) and set(src) == {"fps", "frames"}, "Invalid source")
    rate = ratio(src["fps"], "source fps")
    a, b = natural(take.get("in"), "in"), natural(take.get("out"), "out")
    require(a < b <= natural(src["frames"], "frames"), f"{key}: invalid source window")
    for side in ("entry", "exit"):
        if side in take:
            name(take[side], side)
    state = take.get("status", "NOT_CHECKED")
    require(state in ("PASS", "FAIL", "NOT_CHECKED"), "Invalid take status")
    if state != "PASS":
        return state
    if not isinstance(take.get("evidence"), str) or not take["evidence"].strip():
        return "missing review evidence"
    marks = take.get("marks", {})
    require(isinstance(marks, dict), "marks must be an object")
    for beat in slot["needs"]:
        if beat not in marks:
            return f"missing beat: {beat}"
        span = marks[beat]
        require(isinstance(span, list) and len(span) == 2, "Expected beat [in,out)")
        first, stop = (natural(v, beat) for v in span)
        if not a <= first < stop <= b:
            return f"clipped beat: {beat}"
        left = start + endpoint((first-a)*fps/rate)
        right = start + endpoint((stop-a)*fps/rate)
        if left >= right:
            return f"beat lost at target frame rate: {beat}"
        timing = slot.get("timing", {}).get(beat, {})
        if "by" in timing and right > timing["by"]:
            return f"beat after deadline: {beat}"
        if "min_frames" in timing and right - left < timing["min_frames"]:
            return f"beat too short: {beat}"
    if (b - a) * fps / rate != slot["frames"]:
        return "duration mismatch (no automatic trimming or retiming)"
    return ""


def assemble(data: dict) -> dict:
    fields = {"fps", "target_frames", "sources", "slots"}
    require(isinstance(data, dict) and fields <= set(data) <= fields | {"max_seconds"},
            "Expected fps, target_frames, sources, slots")
    fps = ratio(data["fps"], "fps")
    sources, slots = data["sources"], data["slots"]
    require(isinstance(sources, dict) and isinstance(slots, list) and 1 <= len(slots) <= 200,
            "Expected sources and 1..200 slots")
    candidates, exclusions, ids = [], [], set()
    end = 0
    for slot in slots:
        slot_fields = {"id", "purpose", "frames", "needs", "takes"}
        require(isinstance(slot, dict) and slot_fields <= set(slot) <= slot_fields | {"timing"},
                "Invalid slot fields")
        key = name(slot["id"], "slot id")
        require(key not in ids, f"Duplicate slot {key}")
        ids.add(key)
        name(slot["purpose"], "purpose")
        count = natural(slot["frames"], "slot frames")
        needs = slot["needs"]
        require(count > 0 and isinstance(needs, list) and isinstance(slot["takes"], list),
                f"Invalid slot {key}")
        for beat in needs:
            name(beat, "beat")
        require(len(set(needs)) == len(needs), f"Duplicate beat in {key}")
        timing = slot.get("timing", {})
        require(isinstance(timing, dict) and set(timing) <= set(needs), f"Unknown timing beat in {key}")
        for rule in timing.values():
            require(isinstance(rule, dict) and rule and set(rule) <= {"by", "min_frames"},
                    "Expected by or min_frames")
            for field, value in rule.items():
                require(natural(value, field) > 0, f"{field} must be positive")
        options = []
        for index, take in enumerate(slot["takes"], 1):
            why = inspect_take(take, slot, sources, fps, end)
            if why:
                exclusions.append({"slot": key, "rank": index, "reason": why})
            else:
                options.append((index, take))
        candidates.append(options)
        end += count
    require(end == natural(data["target_frames"], "target_frames"), "Slot length sum differs from target")

    # Earlier choices may use the only source window available to a later shot.
    chosen = []
    attempts = 0

    def search(i: int) -> bool:
        nonlocal attempts
        if i == len(slots):
            return True
        for option in candidates[i]:
            attempts += 1
            require(attempts <= 20000, "Search limit reached. Narrow reviewed choices or split the edit.")
            take = option[1]
            if chosen and chosen[-1][1].get("exit") != take.get("entry"):
                continue
            if any(old["source"] == take["source"] and old["in"] < take["out"]
                   and take["in"] < old["out"] for _, old in chosen):
                continue
            chosen.append(option)
            if search(i + 1):
                return True
            chosen.pop()
        return False

    if not search(0):
        return {"status": "BLOCKED", "empty": [s["id"] for s, opts in zip(slots, candidates) if not opts],
                "excluded": exclusions, "reason": "Check empty slots, state boundaries and source reuse"}
    events, decisions = [], []
    start = 0
    for slot, (rank, take) in zip(slots, chosen):
        end = start + slot["frames"]
        events.append({"id": slot["id"], "purpose": slot["purpose"], "source": take["source"],
                       "in": take["in"], "out": take["out"], "start": start, "end": end})
        unit = fps / ratio(sources[take["source"]]["fps"], "fps")
        spans = {beat: [start + endpoint((v - take["in"]) * unit) for v in take["marks"][beat]]
                 for beat in slot["needs"]}
        require(all(a < b for a, b in spans.values()), "Beat lost at delivery frame rate. Recheck cuts.")
        decisions.append({"id": slot["id"], "rank": rank, "evidence": take["evidence"],
                          "expected_marks": spans})
        start = end
    edl = {"fps": str(fps), "target_frames": end, "events": events,
           "sources": {e["source"]: sources[e["source"]] for e in events}}
    if "max_seconds" in data:
        edl["max_seconds"] = data["max_seconds"]
    return {"status": "PLAN", "edl": edl, "choices": decisions, "excluded": exclusions,
            "warnings": timeline.validate(edl).warnings,
            "scope": "reviewer-supplied states and beats, verify actual rendered frames"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--out", type=Path, help="New EDL file, only created on success")
    args = parser.parse_args()
    try:
        report = assemble(json.loads(args.plan.read_text(encoding="utf-8-sig")))
        if args.out and "edl" in report:
            with args.out.open("x", encoding="utf-8") as dest:
                json.dump(report["edl"], dest, indent=2, ensure_ascii=False)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return int(report["status"] != "PLAN")
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
