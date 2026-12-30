"""Read technical evidence from a local video file. Does not approve delivery."""

import argparse
import json
import os
import re
import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from typing import Optional


# Exclude URL protocols, manifests and concat scripts, including renamed inputs.
INPUT_OPTIONS = [
    "-protocol_whitelist", "file",
    "-format_whitelist", "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,mxf,avi,mpegts,flv,asf",
]
FIELDS = (
    "format=format_name,start_time,duration,size:"
    "stream=index,codec_type,codec_name,profile,width,height,sample_aspect_ratio,"
    "r_frame_rate,avg_frame_rate,time_base,start_pts,start_time,duration_ts,duration,"
    "nb_frames,pix_fmt,field_order,color_range,color_space,color_transfer,color_primaries,"
    "sample_rate,channels,channel_layout:stream_disposition=attached_pic:"
    "stream_side_data=rotation:stream_tags=language,timecode"
)


def run(command: list[str], timeout: int) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env.pop("FFREPORT", None)
    return subprocess.run(
        command, stdin=subprocess.DEVNULL, capture_output=True, env=env,
        timeout=timeout, encoding="utf-8", errors="replace", check=False,
    )


def probe(path: Path, timeout: int) -> dict:
    result = run([
        "ffprobe", "-v", "error", *INPUT_OPTIONS, "-show_entries", FIELDS,
        "-of", "json", "-i", str(path),
    ], timeout)
    if result.returncode or result.stderr.strip():
        raise ValueError(result.stderr[-1200:] or "ffprobe failed")
    data = json.loads(result.stdout)
    streams = [
        s for s in data["streams"] if s["codec_type"] in {"audio", "video"}
        and not s.get("disposition", {}).get("attached_pic")
    ]
    if not any(s["codec_type"] == "video" for s in streams):
        raise ValueError("No video track beyond cover art")
    return {"format": data["format"], "streams": streams}


def seconds(info: dict, key: str) -> Optional[Fraction]:
    # Prefer integer ticks to a duration string rounded to six decimal places.
    ticks = "duration_ts" if key == "duration" else "start_pts"
    try:
        return Fraction(info[ticks]) * Fraction(info["time_base"])
    except (KeyError, ValueError, ZeroDivisionError, TypeError):
        try:
            return Fraction(info["duration" if key == "duration" else "start_time"])
        except (KeyError, ValueError, ZeroDivisionError, TypeError):
            return None


def limit_check(data: dict, limit: Fraction) -> dict:
    origin = seconds(data["format"], "start")
    over, unknown = [], []
    for track in [data["format"], *data["streams"]]:
        label = str(track.get("index", "container"))
        duration = seconds(track, "duration")
        start = seconds(track, "start")
        if duration is None or duration <= 0:
            unknown.append(label)
        elif duration > limit:
            over.append(label)
        elif label != "container":
            if origin is None or start is None:
                unknown.append(label)
            elif start - origin + duration > limit:
                over.append(label)
    return {
        "status": "FAIL" if over else "NOT_CHECKED" if unknown else "PASS",
        "limit_seconds": str(limit), "over": over, "unknown": unknown,
    }


def measure(path: Path, timeout: int, audio_index: Optional[int] = None) -> dict:
    loudness = audio_index is not None
    output = (
        ["-map", f"0:{audio_index}", "-af", "loudnorm=print_format=json"]
        if loudness else ["-map", "0:V", "-map", "0:a?"]
    )
    command = [
        "ffmpeg", "-nostdin", "-nostats", "-hide_banner", "-xerror",
        "-abort_on", "empty_output_stream", "-v", "info" if loudness else "error",
        *INPUT_OPTIONS, "-i", str(path), *output, "-f", "null", "-",
    ]
    try:
        result = run(command, timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "NOT_CHECKED", "reason": str(exc)}
    if result.returncode or (not loudness and result.stderr.strip()):
        return {"status": "NOT_CHECKED" if loudness else "FAIL",
                "reason": result.stderr[-1200:] or "ffmpeg failed"}
    if not loudness:
        return {"status": "PASS"}
    matches = re.findall(r'\{\s*"input_i"\s*:[^{}]+\}', result.stderr)
    if matches:
        try:
            values = json.loads(matches[-1])
            # Keep "-inf" as reported, particularly for silence or short tracks.
            return {"status": "MEASURED", "LUFS_I": values["input_i"],
                    "dBTP": values["input_tp"]}
        except (ValueError, KeyError):
            pass
    return {"status": "NOT_CHECKED", "reason": "No usable loudnorm input readings"}


def inspect(args: argparse.Namespace) -> int:
    path = args.file.resolve()
    if not path.is_file():
        raise ValueError("Expected a local regular file")
    if not 1 <= args.timeout <= 86400:
        raise ValueError("Timeout must be between 1 and 86400 seconds")
    if args.max_seconds is not None and args.max_seconds <= 0:
        raise ValueError("Maximum duration must be positive")
    data = probe(path, args.timeout)
    report = {"file": path.name, **data, "scope": "technical evidence only"}
    statuses = []
    if args.max_seconds is not None:
        report["max_seconds"] = limit_check(data, args.max_seconds)
        statuses.append(report["max_seconds"]["status"])
    if args.decode:
        report["decode"] = measure(path, args.timeout)
        statuses.append(report["decode"]["status"])
    if args.loudness:
        readings = {
            str(s["index"]): measure(path, args.timeout, s["index"])
            for s in data["streams"] if s["codec_type"] == "audio"
        }
        report["loudness"] = readings or {"status": "NOT_APPLICABLE", "reason": "No audio track"}
        statuses.extend([r["status"] for r in readings.values()] or ["NOT_APPLICABLE"])
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if "FAIL" in statuses:
        return 1
    return 2 if any(s not in {"PASS", "MEASURED"} for s in statuses) else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--decode", action="store_true", help="Decode video and audio to null")
    parser.add_argument("--loudness", action="store_true", help="Measure each audio stream")
    parser.add_argument("--max-seconds", type=Fraction, help="Check container and A/V durations")
    parser.add_argument("--timeout", type=int, default=600, help="Seconds per tool invocation")
    try:
        return inspect(parser.parse_args())
    except (OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"status": "NOT_CHECKED", "reason": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
