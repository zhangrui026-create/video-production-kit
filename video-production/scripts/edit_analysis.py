"""Local metadata, cadence, pause and onset analysis for the short-form editor."""
from __future__ import annotations

from array import array
from fractions import Fraction
import hashlib
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys

import media_check
from timeline import endpoint, require, ratio


def tool(args, *, raw=False, timeout=1800):
    env = os.environ.copy()
    env.pop("FFREPORT", None)
    result = subprocess.run([str(x) for x in args], stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=timeout, env=env)
    error = result.stderr.decode("utf-8", "replace")
    if result.returncode:
        raise ValueError(f"{args[0]} failed ({result.returncode}): {error[-1800:]}")
    return result.stdout if raw else (result.stdout.decode("utf-8", "replace"), error)


def ffmpeg(*args, level="error", raw=False):
    return tool(["ffmpeg", "-nostdin", "-n", "-hide_banner", "-nostats", "-v", level,
                 "-xerror", *args], raw=raw)


def fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def picture(info):
    streams = [s for s in info["streams"] if s["codec_type"] == "video"]
    require(len(streams) == 1, "Select exactly one video stream before editing.")
    return streams[0]


class VariableRate(ValueError):
    pass


def inspect_video(path, info):
    """Verify actual decoded presentation times instead of equating average fps to CFR."""
    stream = picture(info)
    require(stream.get("field_order") in {None, "unknown", "progressive"},
            f"{path.name}: deinterlace before editing")
    require(stream.get("color_transfer") not in {"smpte2084", "arib-std-b67"}
            and stream.get("color_primaries") not in {"bt2020", "smpte432", "smpte431"}
            and stream.get("color_space") not in {"bt2020nc", "bt2020c"},
            f"{path.name}: HDR/wide gamut needs approved SDR mapping")
    require(stream.get("sample_aspect_ratio") in {None, "1:1", "0:1", "N/A"},
            f"{path.name}: convert anamorphic footage to square pixels first")
    pts, errors = tool(["ffprobe", "-v", "error", *media_check.INPUT_OPTIONS,
                   "-select_streams", str(stream["index"]), "-show_frames",
                   "-show_entries", "frame=best_effort_timestamp", "-of", "csv=p=0", path])
    require(not errors.strip(), f"{path.name}: source decode error: {errors[-600:]}")
    times = [int(x) for x in re.findall(r"^(-?\d+)(?=,|\r?$)", pts, re.M)]
    require(len(times) > 1 and "N/A" not in pts, f"{path.name}: missing frame timestamps")
    step = ratio(stream.get("time_base"), "time_base")
    rates = []
    for field in ("r_frame_rate", "avg_frame_rate"):
        if stream.get(field) not in {"0/0", "0/1", None, "N/A"}:
            rates.append(ratio(stream[field], field))
    for fps in rates:
        period = 1 / fps / step
        if (all(x < y for x, y in zip(times, times[1:]))
                and all(abs((t - times[0]) * period.denominator - i * period.numerator)
                        <= min(period.denominator, period.numerator / 4) for i, t in enumerate(times))):
            return {"fps": str(fps), "frames": len(times)}
    require(all(x < y for x, y in zip(times, times[1:])), "Non-monotonic timestamps")
    raise VariableRate(f"{path.name}: VFR. Use --conform-vfr 30 with a new plan or convert separately.")


def conform(path, info, target, fps):
    """Normalize an irregular presentation clock before selecting any source frames."""
    require(1 <= fps <= 120, "--conform-vfr expects a rate between 1 and 120")
    tracks = [s for s in info["streams"] if s["codec_type"] == "audio"]
    require(len(tracks) <= 1, "Select one audio stream before frame-rate conversion")
    audio = ["-an"]
    if tracks:
        a, v = media_check.seconds(tracks[0], "start"), media_check.seconds(picture(info), "start")
        require(a is not None and v is not None, "Missing sync origin for VFR conversion")
        require(abs(a-v) <= 30, "Check large source sync offset before conversion")
        audio = ["-map", "0:a:0", "-af", f"asetpts=PTS-STARTPTS+({float(a-v):.9f})/TB,"
                 "aresample=48000:async=1:first_pts=0", "-c:a", "pcm_s24le"]
    ffmpeg(*media_check.INPUT_OPTIONS, "-i", path, "-map", "0:V:0",
           "-vf", f"setpts=PTS-STARTPTS,fps=fps={fps}:round=near", "-pix_fmt", "yuv420p",
           "-c:v", "libx264", "-crf", "12", "-video_track_timescale", str(fps.numerator),
           *audio, "-map_metadata", "-1", "-map_chapters", "-1", target)
    converted = media_check.probe(target, 900)
    new = inspect_video(target, converted)
    original = media_check.seconds(picture(info), "duration")
    require(Fraction(new["fps"]) == fps and original is not None
            and abs(new["frames"]/fps - original) <= 1/fps,
            "VFR conversion cannot establish timing within one target frame")
    return converted, new


def displayed_size(info):
    stream = picture(info)
    size = (stream["width"], stream["height"])
    for side in stream.get("side_data_list", []):
        rotation = int(side.get("rotation", 0))
        require(rotation % 90 == 0, "Normalize non-orthogonal rotation first")
        if rotation % 180:
            return size[::-1]
    return size


def onsets(music, fps, frames):
    """Broadband energy transients, not an assumed metronome or semantic downbeats."""
    pcm = ffmpeg("-protocol_whitelist", "file", "-format_whitelist",
                 "wav,mp3,flac,aac,ogg,mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,aiff",
                 "-i", music, "-t", f"{float(frames / fps):.8f}", "-map", "0:a:0",
                 "-ac", 1, "-ar", 8000, "-f", "s16le", "-", raw=True)
    samples = array("h", pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    energies = [math.sqrt(sum(v * v for v in samples[i:i + 160]) / 160)
                for i in range(0, len(samples) - 159, 160)]
    if len(energies) < 12:
        return []
    peaks = []
    floor = max(30, statistics.median(energies) * 0.5)
    for i in range(6, len(energies) - 1):
        baseline = statistics.median(energies[i - 6:i])
        delta = energies[i] - baseline
        if (delta > max(floor, baseline * .45) and
                energies[i] > energies[i - 1] and energies[i] >= energies[i + 1]):
            if peaks and i - peaks[-1][0] < 12:
                if peaks[-1][1] < delta:
                    peaks[-1] = (i, delta)
            else:
                peaks.append((i, delta))
    return sorted({endpoint(i * fps / 50) for i, _ in peaks if 0 < i * fps / 50 < frames})


def dialogue(path, sources, info, threshold, gap, handle, protected=()):
    """Remove only the interior of sustained silence. Keep the source cadence."""
    src = sources["A01"]
    fps = Fraction(src["fps"])
    count = src["frames"]
    tracks = [s for s in info["streams"] if s["codec_type"] == "audio"]
    require(len(tracks) == 1, "Dialogue mode requires one synchronized audio stream")
    start = media_check.seconds(tracks[0], "start")
    video_start = media_check.seconds(picture(info), "start")
    require(start is not None and video_start is not None, "Missing audio/video start time")
    require(-75 <= threshold <= -25 and .5 <= gap <= 30 and .12 <= handle <= 3
            and gap > 2 * handle, "Check silence threshold, gap and handles")
    _, log = ffmpeg(*media_check.INPUT_OPTIONS, "-i", path, "-map", "0:a:0",
                    "-af", f"asetpts=PTS-STARTPTS,silencedetect=n={threshold}dB:d={gap}",
                    "-f", "null", "-", level="info")
    pairs = re.findall(r"silence_(start|end):\s*([-+.\deE]+)", log)
    intervals, protected_pauses = [], []
    a = None
    for kind, text in pairs:
        pos = (Fraction(text) + start - video_start) * fps
        if kind == "start":
            a = pos
        elif a is not None:
            # Keep adjacent consonants and short breaths on both sides of a cut.
            left = max(0, math.ceil(a + Fraction(str(handle)) * fps))
            right = min(count, math.floor(pos - Fraction(str(handle)) * fps))
            if right > left and left >= (intervals[-1][1] if intervals else 0):
                if any(left*1000 < end*fps and right*1000 > first*fps for first, end, _ in protected):
                    protected_pauses.append((left, right))
                else:
                    intervals.append((left, right))
            a = None
    rows = []
    cursor = offset = 0
    for a, b in intervals + [(count, count)]:
        if a > cursor:
            rows.append({"id": f"D{len(rows)+1:03}", "source": "A01", "in": cursor, "out": a,
                         "start": offset, "end": offset + a - cursor, "purpose": "保留讲话与气口"})
            offset += a - cursor
        cursor = b
    require(offset > 0 and (not intervals or offset >= 0.3 * count),
            "More than 70% appears silent. Verify the track and threshold before trimming.")
    edl = {"fps": str(fps), "sources": sources, "target_frames": offset, "events": rows}
    return edl, {"removed_intervals": intervals, "kept_for_subtitles": protected_pauses, "threshold_db": threshold,
                 "min_gap_s": gap, "handle_s": handle,
                 "warnings": ["静音检测无法判断语义。请复听每个断句，尤其是气声和轻声。"]}
