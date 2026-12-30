"""Audit declared visual boxes or measure selected boxes on a local frame."""
from __future__ import annotations

import argparse
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys

from inventory import _unique_object
from timeline import name, natural, require

Box = tuple[int, int, int, int]
BASE = {"width", "safe", "protect", "text"}
EXTRA = {"buttons", "groups", "align", "gaps", "frame", "basis", "probe"}
EDGES = {"left": 0, "top": 1, "right": 2, "bottom": 3, "cx": 4, "cy": 5}


def rect(box, size) -> Box:
    require(isinstance(box, list) and len(box) == 4, "Expected [left,top,right,bottom]")
    x, y, right, bottom = (natural(v, "box") for v in box)
    require(x < right <= size[0] and y < bottom <= size[1], "Box outside display")
    return x, y, right, bottom


def anchor(box: Box, edge: str) -> float:
    index = EDGES[edge]
    if index < 4:
        return box[index]
    return (box[index-4] + box[index-2]) / 2


def union(boxes: list[Box]) -> Box:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def inset(outer: Box, inner: Box) -> list[int]:
    return [inner[0]-outer[0], inner[1]-outer[1], outer[2]-inner[2], outer[3]-inner[3]]


def pair(values, count, label):
    require(isinstance(values, list) and len(values) == count, f"Expected {count} {label} values")
    return [natural(v, label) for v in values]


def fields(obj, required, optional, label):
    require(isinstance(obj, dict) and required <= obj.keys() <= required | optional,
            f"Invalid {label} fields")


def names(values, label):
    require(isinstance(values, list) and values, f"Expected nonempty list of {label}")
    for key in values:
        name(key, label)
    require(len(set(values)) == len(values), f"Duplicate {label}")
    return values


def level(rule):
    value = rule.get("level", "guide")
    require(value in ("guide", "required"), "Use guide or required")
    return value


def layout(spec, size, *, samples=None, pending=None):
    """Compute geometry only. Unknown boxes remain unresolved, never zero-sized."""
    fields(spec, BASE, EXTRA, "layout")
    width = natural(spec["width"], "preview width")
    require(width > 0 and isinstance(spec["protect"], list) and isinstance(spec["text"], dict)
            and spec["text"], "Invalid layout")
    for field in ("groups", "buttons"):
        require(isinstance(spec.get(field, {}), dict), f"Invalid {field}")
    for field in ("gaps", "align"):
        require(isinstance(spec.get(field, []), list), f"Invalid {field}")
    safe = rect(spec["safe"], size)
    issues, advice, unknown = [], [], list(pending or [])
    heights, buttons, gaps, alignment = {}, {}, [], []
    boxes = {}
    layers = []
    captions = set()
    sampled = set()
    scale = Fraction(width, size[0])

    def scaled(px):
        return round(float(px * scale), 2)

    def add(key, value):
        name(key, "element")
        require(key not in boxes, f"Duplicate element {key}")
        if isinstance(value, str):
            require(value.startswith("@") and value[1:] in (samples or {}),
                    f"Unknown probe {value}")
            sampled.add(value[1:])
            region = samples[value[1:]]
            value = None if region["flags"] else region["box"]
        if value is None:
            unknown.append(f"{key}: missing or uncertain box")
        boxes[key] = None if value is None else rect(value, size)
        layers.append(key)
        return boxes[key]

    def get(key):
        require(name(key, "reference") in boxes, f"Unknown reference {key}")
        return boxes[key]

    def warn(rule, message):
        (issues if level(rule) == "required" else advice).append(message)

    for i, value in enumerate(spec["protect"], 1):
        add(f"protected-{i}", value)
    for key, item in spec["text"].items():
        fields(item, {"box"}, {"min_px"}, "text box")
        box = add(key, item["box"])
        minimum = natural(item.get("min_px", 0), "min_px")
        if box is not None:
            height = box[3] - box[1]
            heights[key] = scaled(height)
            if height * scale < minimum:
                issues.append(f"{key}: below declared minimum")

    for key, item in spec.get("buttons", {}).items():
        fields(item, {"box", "label"}, {"min_pad", "max_offset", "level"}, "button")
        label = name(item["label"], "button label")
        require(label in spec["text"] and label not in captions, "Expected a unique label in text")
        captions.add(label)
        box, glyph = add(key, item["box"]), get(label)
        pad = pair(item.get("min_pad", [0]*4), 4, "min_pad")
        tolerance = pair(item["max_offset"], 2, "max_offset") if "max_offset" in item else None
        kind = level(item)
        if box is None or glyph is None:
            continue
        edges = inset(box, glyph)
        delta = [(edges[0]-edges[2])/2, (edges[1]-edges[3])/2]
        buttons[key] = {"padding": edges, "preview_padding": [scaled(n) for n in edges],
                        "offset": delta, "center_shift": [-v for v in delta], "level": kind}
        if min(edges) < 0:
            issues.append(f"{label}: outside {key}")
        elif any(n < p for n, p in zip(edges, pad)):
            warn(item, f"{key}: insufficient padding")
        if tolerance and any(abs(n) > t for n, t in zip(delta, tolerance)):
            warn(item, f"{key}: label off center")

    # A button occupies its full footprint. Only its own caption may be nested.
    for i, key in enumerate(layers):
        box = boxes[key]
        if box is None or i < len(spec["protect"]):
            continue
        if min(inset(safe, box)) < 0:
            issues.append(f"{key}: outside safe area")
        own = spec.get("buttons", {}).get(key, {}).get("label")
        for prior in layers[:i]:
            ref = boxes[prior]
            if ref is None or prior == own:
                continue
            if box[0] < ref[2] and ref[0] < box[2] and box[1] < ref[3] and ref[1] < box[3]:
                issues.append(f"{key}: overlaps {prior}")

    for key, members in spec.get("groups", {}).items():
        require(name(key, "group") not in boxes, f"Duplicate group {key}")
        require(all(m in layers for m in names(members, "group members")), "Use layer IDs in groups")
        parts = [get(m) for m in members]
        boxes[key] = union(parts) if None not in parts else None

    for rule in spec.get("gaps", []):
        fields(rule, {"from", "to", "axis", "min"}, {"level"}, "gap")
        a, b, axis = rule["from"], rule["to"], rule["axis"]
        require(a != b and axis in ("x", "y"), "Expected distinct elements and x or y")
        first, second = get(a), get(b)
        minimum = natural(rule["min"], "gap min")
        kind = level(rule)
        if first is None or second is None:
            continue
        i = 0 if axis == "x" else 1
        value = second[i] - first[i+2]
        gaps.append({**rule, "level": kind, "px": value, "preview_px": scaled(value),
                     "shortfall": max(0, minimum-value)})
        if value < minimum:
            warn(rule, f"{a} -> {b}: {axis} gap below minimum")

    for rule in spec.get("align", []):
        fields(rule, {"items", "edge", "to", "tolerance"}, {"level"}, "alignment")
        edge, to = rule["edge"], rule["to"]
        require(isinstance(edge, str) and edge in EDGES, "Unknown edge")
        tolerance = natural(rule["tolerance"], "tolerance")
        kind = level(rule)
        if isinstance(to, str):
            ref = get(to)
            target = None if ref is None else anchor(ref, edge)
        else:
            target = natural(to, "axis coordinate")
            require(target <= size[EDGES[edge] % 2], "Target outside display")
        for key in names(rule["items"], "aligned items"):
            box = get(key)
            if box is None or target is None:
                continue
            value = anchor(box, edge)
            delta = value-target
            alignment.append({"item": key, "edge": edge, "target": target, "px": value,
                              "offset": delta, "shift": -delta, "level": kind, "tolerance": tolerance})
            if abs(delta) > tolerance:
                warn(rule, f"{key}: {edge} outside tolerance")
    require(sampled == set(samples or {}), "Reference each probe using @name in a box")
    return {"at_width": width, "glyph_px": heights, "boxes": boxes, "buttons": buttons,
            "gaps": gaps, "align": alignment, "issues": issues, "advice": advice,
            "unchecked": unknown, "status": "FAIL" if issues else "NOT_CHECKED" if unknown else "PASS"}


def evaluate(plan, size, media=None, count=None):
    cases = plan.get("layouts", {})
    require(isinstance(cases, dict), "Expected layouts object")
    expected = names(plan["expected_layouts"], "expected layouts") if "expected_layouts" in plan else []
    result = {}
    for key, spec in cases.items():
        name(key, "layout ID")
        fields(spec, BASE, EXTRA, "layout")
        pending, samples, trace = [], {}, None
        frame = spec.get("frame")
        if "frame" in spec:
            natural(frame, "frame")
            require(count is None or frame < count, "Layout frame beyond EOF")
        if count is not None and frame is None and EXTRA.intersection(spec):
            pending.append("missing frame on video")
        basis = name(spec["basis"], "basis") if "basis" in spec else None
        if "probe" in spec:
            rows = spec["probe"]
            require(isinstance(rows, list) and rows, "Supply a nonempty probe list")
            for row in rows:
                require(isinstance(row, list) and len(row) == 8 and
                        all(type(x) in (int, str) for x in row), "Invalid probe row")
                key_roi = name(row[0], "ROI")
                require(key_roi not in samples, "Duplicate ROI")
                samples[key_roi] = {"flags": ["no media"], "box": None}
            if media is None or frame is None:
                pending.append("probe requires media and frame")
            else:
                from inkbox import measure
                trace = measure(media, frame, [[str(v) for v in r] for r in rows])
                require(tuple(trace["size"]) == tuple(size), "Measured canvas differs from plan")
                samples = trace["regions"]
                if trace["status"] != "PASS":
                    pending.append("uncertain probe")
        if media is not None and EXTRA.intersection(spec) and not basis:
            pending.append("missing source or annotation basis")
        row = layout(spec, size, samples=samples, pending=pending)
        row.update(frame=frame, basis=basis)
        if trace is not None:
            row["probe"] = trace
        result[key] = row
    for key in expected:
        if key not in result:
            result[key] = {"status": "NOT_CHECKED", "frame": None, "issues": [], "advice": [],
                           "unchecked": ["expected layout missing"]}
    return result


def audit(plan, media=None):
    fields(plan, {"size", "layouts"}, {"expected_layouts"}, "plan")
    size = pair(plan["size"], 2, "size")
    require(min(size) > 0 and (plan["layouts"] or plan.get("expected_layouts")), "Missing size or layout states")
    rows = evaluate(plan, size, media)
    states = {v["status"] for v in rows.values()}
    return {"layout_advice": {k: v["advice"] for k, v in rows.items() if v["advice"]},
            "status": "FAIL" if "FAIL" in states else "NOT_CHECKED" if "NOT_CHECKED" in states else "PASS",
            "size": size, "layouts": rows,
            "scope": "Geometry only. Only @ references use sampled pixels. Guide findings are advisory."}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("plan", type=Path)
    cli.add_argument("--media", type=Path, help="Local frame source for probe rows only")
    args = cli.parse_args()
    try:
        plan = json.loads(args.plan.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_object)
        if args.media:
            require(args.media.is_file(), "Missing media file")
            require(isinstance(plan, dict) and isinstance(plan.get("layouts"), dict)
                    and all(isinstance(v, dict) and "probe" in v for v in plan["layouts"].values()),
                    "Each supplied layout needs probe rows when using --media")
        report = audit(plan, args.media)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return int(report["status"] != "PASS")
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
