"""Validate a CFR primary picture track and optional whole-file audio/subtitle locks."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import sys


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def natural(value: object, label: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{label}: expected a nonnegative integer")
    return value


def ratio(value: object, label: str) -> Fraction:
    try:
        result = Fraction(str(value))
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"{label}: invalid decimal or fraction") from exc
    require(result > 0, f"{label}: expected positive value")
    return result


def name(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: expected non-empty text")
    return value


def endpoint(position: Fraction) -> int:
    return int(position + Fraction(1, 2))


@dataclass(frozen=True)
class Event:
    ident: str
    source: str
    media: str
    first: int
    last: int
    start: int
    end: int
    speed: Fraction
    source_fps: Fraction
    overlap: int


@dataclass
class Track:
    fps: Fraction
    events: list[Event]
    warnings: list[str]


def validate(data: dict) -> Track:
    require(isinstance(data, dict), "Expected an object")
    require(set(data) <= {"fps", "target_frames", "max_seconds", "sources", "events", "required"},
            "Unknown project fields; check format")
    required = data.get("required", [])
    require(isinstance(required, list) and all(isinstance(k, str) and k and k == k.strip()
            for k in required) and len(set(required)) == len(required), "Invalid or duplicate required checks")
    fps = ratio(data.get("fps"), "fps")
    target = natural(data.get("target_frames"), "target_frames")
    if "max_seconds" in data:
        limit = int(ratio(data["max_seconds"], "max_seconds") * fps)
        require(target <= limit, f"Hard limit exceeded: at most {limit} frames")
    sources = data.get("sources")
    rows = data.get("events")
    require(isinstance(sources, dict) and bool(sources), "Missing sources")
    require(isinstance(rows, list) and bool(rows), "Missing events")
    exact_end = Fraction(0)
    events: list[Event] = []
    warnings: list[str] = []
    fields = {"id", "source", "media", "in", "out", "start", "end", "speed",
              "overlap", "reuse_reason", "purpose"}
    for row in rows:
        require(isinstance(row, dict) and set(row) <= fields, "Invalid event fields")
        ident = name(row.get("id"), "id")
        require(all(x.ident != ident for x in events), f"Duplicate event: {ident}")
        source = name(row.get("source"), ident + ".source")
        media = name(row.get("media", source), ident + ".media")
        src = sources.get(source)
        require(isinstance(src, dict) and set(src) == {"fps", "frames"},
                f"{ident}: unknown or invalid source {source}")
        rate = ratio(src["fps"], source + ".fps")
        count = natural(src["frames"], source + ".frames")
        speed = ratio(row.get("speed", 1), ident + ".speed")
        a, b, start, end = (natural(row.get(key), ident + "." + key)
                             for key in ("in", "out", "start", "end"))
        overlap = natural(row.get("overlap", 0), ident + ".overlap")
        require(a < b <= count, f"{ident}: source bounds")
        require(start < end, f"{ident}: empty or reversed event")
        require(start == endpoint(exact_end) - overlap, f"{ident}: gap or unplanned overlap")
        if overlap:
            require(bool(events) and start > events[-1].start and end > events[-1].end,
                    f"{ident}: invalid transition")
            require(len(events) < 2 or start >= events[-2].end,
                    f"{ident}: triple overlap unsupported")
        # Preserve the fractional remainder across cuts.
        exact_end += (b - a) * fps / rate / speed - overlap
        require(end == endpoint(exact_end),
                f"{ident}: expected end frame {endpoint(exact_end)}, got {end}")
        for prev in events:
            lo, hi = max(a, prev.first), min(b, prev.last)
            if prev.source == source and lo < hi:
                reason = name(row.get("reuse_reason"), f"{ident}: reuse {source} [{lo},{hi})")
                warnings.append(f"{prev.ident}/{ident}: declared replay [{lo},{hi}): {reason}")
        if rate * speed < fps:
            warnings.append(f"{ident}: {rate * speed} effective fps; inspect motion cadence")
        events.append(Event(ident, source, media, a, b, start, end, speed, rate, overlap))
    require(events[-1].end == target, f"Declared target {target} != end {events[-1].end}")
    return Track(fps, events, warnings)


def compare_locked(old: Track, new: Track, left: int, right: int) -> None:
    """Conservative comparison. Split both lists at the same repair boundaries."""
    require(old.fps == new.fps and old.events[-1].end == new.events[-1].end,
            "Project length or fps changed")
    require(0 <= left < right <= old.events[-1].end, "Invalid editable range")
    def locked(track: Track) -> list[Event]:
        result = []
        for event in track.events:
            if event.end <= left or event.start >= right:
                result.append(event)
            else:
                require(left <= event.start and event.end <= right,
                        f"{event.ident}: split at repair boundaries or audit manually")
        return result
    require(locked(old) == locked(new), "Locked picture decisions changed")


def compare_files(label: str, before: Path, after: Path) -> dict:
    def digest(path: Path) -> str:
        require(path.is_file() and path.stat().st_size > 0, f"{label}: missing or empty file {path}")
        result = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                result.update(chunk)
        return result.hexdigest()

    require(not before.samefile(after), f"{label}: supply two independent versions")
    base = digest(before)
    require(base == digest(after), f"Locked {label} file changed: {before.name} / {after.name}")
    return {"status": "PASS", "sha256": base, "scope": "whole file, byte identical"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("edl", type=Path)
    parser.add_argument("--base", type=Path, help="Validated baseline for a repair")
    parser.add_argument("--editable", type=int, nargs=2, metavar=("IN", "OUT"))
    for key in ("audio", "subtitles"):
        parser.add_argument("--lock-" + key, nargs=2, type=Path, action="append", default=[],
                            metavar=("BASE_FILE", "REVISED_FILE"), help="Compare entire files, repeat per track")
    args = parser.parse_args()
    if (args.lock_audio or args.lock_subtitles) and args.base is None:
        parser.error("Track locks require --base and --editable")
    if (args.base is None) != (args.editable is None):
        parser.error("--base and --editable must be used together")
    try:
        track = validate(json.loads(args.edl.read_text(encoding="utf-8-sig")))
        if args.base is not None:
            old = validate(json.loads(args.base.read_text(encoding="utf-8-sig")))
            compare_locked(old, track, *args.editable)
        files = {key: [compare_files(key, *pair) for pair in pairs] or "NOT_CHECKED"
                 for key, pairs in (("audio", args.lock_audio), ("subtitles", args.lock_subtitles))}
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    total = track.events[-1].end
    print(json.dumps({"scope": "picture decisions and explicitly paired files", "track_locks": files, "frames": total,
                      "duration_seconds": str(total / track.fps), "fps": str(track.fps),
                      "compared_locks": args.base is not None, "warnings": track.warnings},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
