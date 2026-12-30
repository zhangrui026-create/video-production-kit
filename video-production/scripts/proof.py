"""Check real CFR boundaries and declared layout/coverage. No semantic classification."""
from __future__ import annotations

import argparse
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys

import edit_analysis as analysis
import media_check
from inventory import _unique_object
from layout import evaluate, layout, rect
from timeline import name, natural, ratio, require


def span(pair, count):
    require(isinstance(pair, list) and len(pair) == 2, "Expected frame interval [in,out)")
    a, b = (natural(x, "frame") for x in pair)
    require(a < b <= count, f"Empty or out-of-bounds window {pair}")
    return a, b


def merged(intervals):
    result = []
    for a, b in sorted(intervals):
        if result and a <= result[-1][1]:
            result[-1][1] = max(result[-1][1], b)
        else:
            result.append([a, b])
    return result


def coverage(spec, count, fps):
    require(isinstance(spec, dict) and set(spec) <= {"ranges", "min_total", "min_run"},
            "Invalid coverage fields")
    ranges = spec.get("ranges")
    require(isinstance(ranges, list), "Supply an array of observed intervals")
    original = [span(x, count) for x in ranges]
    union = merged(original)
    total = sum(b-a for a, b in union)
    longest = max((b-a for a, b in union), default=0)
    minimum = natural(spec.get("min_total", 0), "min_total")
    continuous = natural(spec.get("min_run", 0), "min_run")
    return {"union": union, "frames": total, "seconds": str(total / fps), "longest": longest,
            "overlap_removed": sum(b-a for a, b in original) - total,
            "meets": total >= minimum and longest >= continuous}


def compare_region(movie, spec, size, count):
    require(isinstance(spec, dict) and set(spec) <= {
        "window", "box", "reference", "tolerance", "start_at", "min_run", "through_last"
    }, "Invalid region")
    a, b = span(spec.get("window"), count)
    ref = natural(spec.get("reference"), "reference")
    require(a <= ref < b and b - a <= 2400, "Reference outside window, or window >2400 frames")
    x, y, right, bottom = rect(spec.get("box"), size)
    tol = ratio(spec.get("tolerance"), "tolerance")
    require(tol < 255, "Invalid RGB threshold")
    # Compare in the decoded display coordinate system, using a small RGB grid.
    chain = (f"trim=start_frame={a}:end_frame={b},crop={right-x}:{bottom-y}:{x}:{y}:exact=1,"
             "scale=64:64:flags=area,format=rgb24")
    raw = analysis.ffmpeg(*media_check.INPUT_OPTIONS, "-i", movie, "-map", "0:V:0",
                          "-vf", chain, "-vsync", "0", "-f", "rawvideo", "-", raw=True)
    step = 64 * 64 * 3
    require(len(raw) == step * (b-a), "Unexpected decoded region length")
    ref_bytes = raw[(ref-a)*step:(ref-a+1)*step]
    errors = [sum(abs(u-v) for u, v in zip(raw[i:i+step], ref_bytes))
              for i in range(0, len(raw), step)]
    runs = merged((a+i, a+i+1) for i, delta in enumerate(errors) if delta <= tol * step)
    longest = max(y-x for x, y in runs)
    flags = []
    if "start_at" in spec:
        start = natural(spec["start_at"], "start_at")
        require((a == start == 0 or a < start) and start < b, "Include the frame before start_at")
        if runs[0][0] != start:
            flags.append("first_match_differs")
    if longest < natural(spec.get("min_run", 0), "min_run"):
        flags.append("short_match")
    require(type(spec.get("through_last", False)) is bool, "through_last must be boolean")
    if spec.get("through_last"):
        require(b == count, "through_last requires a window ending at the actual EOF")
        if runs[-1][1] != count:
            flags.append("missing_last_frame")
    return {"similar": runs, "longest": longest, "flags": flags, "reference": ref,
            "window": [a, b], "box": spec["box"], "tolerance": str(tol),
            "last_mae": round(errors[-1] / step, 4)}


def cut_peaks(movie, cuts, count, radius):
    """Flag a displaced peak near a planned hard cut. Cannot infer editorial intent."""
    require(1 <= natural(radius, "radius") <= 15, "Cut radius must be 1..15 frames")
    require(count <= 120000, "Split long movies before measuring nearby cuts")
    raw = analysis.ffmpeg(*media_check.INPUT_OPTIONS, "-i", movie, "-map", "0:V:0",
                          "-vf", "scale=64:36:flags=area,format=gray", "-vsync", "0",
                          "-f", "rawvideo", "-", raw=True)
    step = 64 * 36
    require(len(raw) == count * step, "Cut scan length mismatch")
    result = {}
    for cut in cuts:
        diffs = {}
        for i in range(max(1, cut-radius), min(count, cut+radius+1)):
            diffs[i] = sum(abs(x-y) for x, y in zip(raw[(i-1)*step:i*step], raw[i*step:(i+1)*step]))
        peak = max(diffs, key=diffs.get)
        unique = sum(v == diffs[peak] for v in diffs.values()) == 1
        result[str(cut)] = {"strongest": peak if unique else None,
                            "mae": round(diffs[peak] / step, 3),
                            "review": not unique or peak != cut}
    return result


def positions(plan, count):
    picks = {0, count-2, count-1}
    for n in plan.get("cuts", []):
        require(0 < natural(n, "cut") < count, "Cut outside movie")
        picks.update([n-1, n])
    for key in ("actions", "transitions"):
        for interval in plan.get(key, []):
            a, b = span(interval, count)
            picks.update([max(0, a-1), a, (a+b)//2, b-1, min(b, count-1)])
    for n in plan.get("marks", []):
        require(natural(n, "mark") < count, "Mark beyond EOF")
        picks.add(n)
    for interval in plan.get("each", []):
        a, b = span(interval, count)
        require(b-a <= 300, "Split frame-by-frame evidence into smaller batches")
        picks.update(range(a, b))
    return picks


def check(movie, plan):
    require(isinstance(plan, dict) and set(plan) <= {
        "frames", "fps", "cuts", "actions", "transitions", "marks", "each", "coverage",
        "regions", "layouts", "cut_radius", "expected_layouts"
    }, "Unknown plan fields")
    for key in ("cuts", "actions", "transitions", "marks", "each"):
        require(isinstance(plan.get(key, []), list), f"Invalid {key}")
    for key in ("coverage", "regions", "layouts"):
        require(isinstance(plan.get(key, {}), dict), f"Invalid {key}")
    require(movie.is_file(), "Use a local video file")
    movie = movie.resolve()
    info = media_check.probe(movie, 900)
    actual = analysis.inspect_video(movie, info)
    size = analysis.displayed_size(info)
    count, fps = actual["frames"], Fraction(actual["fps"])
    require(count == natural(plan.get("frames"), "frames") and fps == ratio(plan.get("fps"), "fps"),
            f"Plan and decoded frame count/rate differ: {actual}. Rebase before indexing.")
    picks = positions(plan, count)
    peaks = {}
    if "cut_radius" in plan:
        require(plan.get("cuts"), "Supply expected hard cuts for peak search")
        peaks = cut_peaks(movie, plan["cuts"], count, plan["cut_radius"])
        for peak in peaks.values():
            if peak["strongest"] is not None:
                picks.update([peak["strongest"] - 1, peak["strongest"]])
    measures = {k: coverage(v, count, fps) for k, v in plan.get("coverage", {}).items()}
    layouts = evaluate(plan, size, movie, count)
    fingerprint = analysis.fingerprint(movie)
    for row in layouts.values():
        if row["frame"] is not None:
            picks.add(row["frame"])
        if "probe" in row:
            require(row["probe"]["sha256"] == fingerprint, "Source changed during measurement")
    regions = {k: compare_region(movie, v, size, count) for k, v in plan.get("regions", {}).items()}
    for item in regions.values():
        picks.add(item["reference"])
        for a, b in item["similar"]:
            picks.update((max(0, a-1), a, b-1, min(b, count-1)))
    failed = [k for k, v in measures.items() if not v["meets"]]
    failed += [k for k, v in layouts.items() if v["issues"]]
    pending = [k for k, v in regions.items() if v["flags"]]
    pending.extend("layout." + k for k, v in layouts.items() if v["unchecked"])
    pending.extend("cut-" + k for k, v in peaks.items() if v["review"])
    return {"status": "FAIL" if failed else "NOT_CHECKED" if pending else "PASS",
            "file": movie.name, "sha256": fingerprint, "size": size, **actual,
            "cut_peaks": peaks, "coverage": measures, "layouts": layouts, "regions": regions, "failed": failed,
            "layout_advice": {k: v["advice"] for k, v in layouts.items() if v["advice"]},
            "review_regions": pending, "picks": sorted(picks),
            "scope": "CFR, declared ranges and geometry. Only @ boxes sample pixels. RGB flags need visual review. No OCR or playback."}


def export(movie, report, folder):
    picks = report["picks"]
    require(len(picks) <= 360, "Over 360 images. Split the plan before exporting.")
    folder.mkdir()
    expr = "+".join(f"eq(n\\,{i})" for i in picks)
    analysis.ffmpeg(*media_check.INPUT_OPTIONS, "-i", movie.resolve(), "-map", "0:V:0", "-vf",
                    f"select={expr}", "-vsync", "0", "-q:v", "2", folder.resolve() / "pick_%04d.jpg")
    mapping = {n: f"pick_{i:04d}.jpg" for i, n in enumerate(picks, 1)}
    require(all((folder / f).stat().st_size for f in mapping.values()), "Missing evidence frames")
    report["images"] = mapping
    with (folder / "proof.json").open("x", encoding="utf-8") as dest:
        json.dump(report, dest, indent=2, ensure_ascii=False)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("movie", type=Path)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--out", type=Path, help="Optionally export frame evidence to a new folder")
    args = parser.parse_args()
    try:
        report = check(args.movie, json.loads(args.plan.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_object))
        if args.out:
            export(args.movie, report, args.out)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return int(report["status"] != "PASS")
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
