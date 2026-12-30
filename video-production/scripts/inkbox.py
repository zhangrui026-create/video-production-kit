"""Measure isolated pixel bounds in a local still or decoded video frame. No OCR."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

import edit_analysis as analysis
import media_check
from timeline import name, natural, require


def source(path: Path) -> tuple[dict, list[str]]:
    fmt = {".png": "png_pipe", ".jpg": "jpeg_pipe", ".jpeg": "jpeg_pipe"}.get(path.suffix.lower())
    if not fmt:
        return media_check.probe(path, 900), media_check.INPUT_OPTIONS
    # Read exactly one file, even when a filename resembles an image sequence.
    options = ["-protocol_whitelist", "file", "-format_whitelist", fmt, "-f", fmt]
    data, error = analysis.tool(["ffprobe", "-v", "error", *options, "-show_entries",
                                 media_check.FIELDS, "-of", "json", "-i", path])
    require(not error.strip(), error[-600:])
    return json.loads(data), options


def parse_rois(rois: list[list[str]], size: tuple[int, int]) -> dict:
    require(isinstance(rois, list) and rois, "Supply at least one ROI")
    regions = {}
    for row in rois:
        require(isinstance(row, list) and len(row) == 8 and all(isinstance(v, str) for v in row),
                "Expected NAME LEFT TOP RIGHT BOTTOM CHANNEL MODE THRESHOLD")
        label, channel, mode, threshold = name(row[0], "ROI name"), row[5], row[6], int(row[7])
        require(label not in regions, f"Duplicate ROI: {label}")
        l, t, r, b = map(int, row[1:5])
        require(0 <= l < r <= size[0] and 0 <= t < b <= size[1], f"{label}: invalid ROI bounds")
        require(channel in ("r", "g", "b", "gray"), f"{label}: use r, g, b or gray")
        require(mode in ("dark", "light") and 0 <= threshold <= 255,
                f"{label}: use dark or light and a threshold from 0 to 255")
        regions[label] = {"roi": [l, t, r, b], "channel": channel, "mode": mode, "threshold": threshold}
    return regions


def bounds(rgba: bytes, width: int, spec: dict) -> dict:
    left, top, right, bottom = spec["roi"]
    channel, threshold = spec["channel"], spec["threshold"]
    lookup = bytes(i < threshold if spec["mode"] == "dark" else i > threshold for i in range(256))
    x0, y0, x1, y1 = right, bottom, left, top
    hits = 0
    flags = []
    for y in range(top, bottom):
        row = rgba[(y*width+left)*4:(y*width+right)*4]
        if row[3::4].count(255) != right-left:
            # Transparent RGB has no definite on-screen brightness without a background.
            return {**spec, "flags": ["composite_alpha_first"], "pixels": None, "box": None}
        if channel == "gray":
            values = bytes((299*r + 587*g + 114*b + 500)//1000
                           for r, g, b in zip(row[::4], row[1::4], row[2::4]))
        else:
            values = row["rgb".index(channel)::4]
        mask = values.translate(lookup)
        first = mask.find(b"\x01")
        if first >= 0:
            hits += mask.count(1)
            x0, x1 = min(x0, left+first), max(x1, left+mask.rfind(b"\x01")+1)
            y0, y1 = min(y0, y), y+1
    if not hits:
        flags.append("empty")
    elif x0 == left or x1 == right or y0 == top or y1 == bottom:
        flags.append("touches_roi_border")
    return {**spec, "box": [x0, y0, x1, y1] if hits else None, "pixels": hits, "flags": flags}


def measure(path: Path, frame: int, rois: list[list[str]]) -> dict:
    path = path.resolve()
    require(path.is_file(), "Expected a local regular file")
    natural(frame, "frame")
    info, options = source(path)
    stream = analysis.picture(info)
    require(stream.get("sample_aspect_ratio") in (None, "1:1", "0:1", "N/A"),
            "Convert to square pixels before measuring")
    size = analysis.displayed_size(info)
    regions = parse_rois(rois, size)
    rgba = analysis.ffmpeg(*options, "-i", path, "-map", "0:V:0", "-an",
                           "-vf", f"select=eq(n\\,{frame}),format=rgba", "-vsync", "0",
                           "-frames:v", "1", "-f", "rawvideo", "-", raw=True)
    require(len(rgba) == size[0]*size[1]*4, f"Frame {frame} unavailable or unexpected display size")
    result = {k: bounds(rgba, size[0], v) for k, v in regions.items()}
    return {"status": "NOT_CHECKED" if any(v["flags"] for v in result.values()) else "PASS",
            "file": path.name, "sha256": analysis.fingerprint(path), "size": list(size),
            "frame": frame, "regions": result,
            "scope": "Threshold bounds only. Visually verify isolated shapes, copy and layout."}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("file", type=Path)
    parser.add_argument("--frame", type=int, default=0, help="Decoded frame number, starting at zero")
    parser.add_argument("--roi", action="append", required=True, nargs=8,
                        metavar=("NAME", "L", "T", "R", "B", "CHANNEL", "MODE", "THRESHOLD"),
                        help="Repeat for [L,T,R,B) in displayed pixels. r/g/b/gray, dark < or light >, 0..255.")
    args = parser.parse_args()
    try:
        result = measure(args.file, args.frame, args.roi)
    except (ValueError, KeyError, TypeError, OSError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"status": "NOT_CHECKED", "reason": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return int(result["status"] != "PASS")


if __name__ == "__main__":
    sys.exit(main())
