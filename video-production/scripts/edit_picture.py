"""Frame-addressed SDR assembly; local inputs and new outputs only."""
from __future__ import annotations

from fractions import Fraction
from pathlib import Path
import re
import tempfile

import media_check
from edit_analysis import ffmpeg, picture, displayed_size
from timeline import require, endpoint


def cues(source, duration):
    """Load an approved UTF-8 sidecar without inferring transcript text."""
    def stamp(value):
        parts = list(map(int, re.split("[:,]", value)))
        h, m, s, ms = parts
        require(m < 60 and s < 60, "Invalid SRT time")
        return (3600*h + m*60 + s)*1000 + ms

    content = source.read_text(encoding="utf-8-sig").strip()
    time = r"(\d{2,}:\d{2}:\d{2},\d{3})"
    previous = 0
    rows = []
    for i, group in enumerate(re.split(r"\n[ \t]*\n", content), 1):
        lines = group.splitlines()
        require(len(lines) >= 3 and lines[0].strip().isdigit(), f"SRT #{i}: malformed cue")
        match = re.fullmatch(time + r"\s+-->\s+" + time, lines[1].strip())
        require(match and any(line.strip() for line in lines[2:]), f"SRT #{i}: invalid time/text")
        start, end = map(stamp, match.groups())
        require(previous <= start < end <= duration * 1000, f"SRT #{i}: overlap or out of range")
        rows.append((start, end, lines[2:]))
        previous = end
    return rows


def captions(source, destination, duration, *, dialogue=None):
    def clock(ms):
        seconds, sub = divmod(ms, 1000)
        minutes, sec = divmod(seconds, 60)
        hours, minute = divmod(minutes, 60)
        return f"{hours:02d}:{minute:02d}:{sec:02d},{sub:03d}"

    finish = int(duration * 1000)
    if dialogue:
        track, count = dialogue
        original = count / track.fps
    else:
        original = duration
    blocks, warnings = [], []
    last = 0
    for i, (start, end, text) in enumerate(cues(source, original), 1):
        if dialogue:
            row = next((e for e in track.events if e.first*1000 <= start*track.fps
                        and e.last*1000 >= end*track.fps), None)
            require(row is not None, f"SRT #{i}: crosses a trimmed pause")
            shift = endpoint((row.first-row.start) * 1000/track.fps)
            start, end = start-shift, min(end-shift, finish)
        require(last <= start < end <= finish, f"SRT #{i}: check retimed boundaries")
        if len(text) > 2 or end - start < 800 or len("".join(text)) * 1000 > 16*(end-start):
            warnings.append(f"字幕 {i} 较密，复查最终显示尺寸下的阅读速度")
        blocks.append(f"{i}\n{clock(start)} --> {clock(end)}\n"+"\n".join(text))
        last = end
    with destination.open("x", encoding="utf-8", newline="\n") as target:
        target.write("\n\n".join(blocks) + "\n")
    return warnings


def encoder(fps, crf):
    return ["-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", str(crf),
            "-preset", "medium", "-r", str(fps), "-video_track_timescale", str(fps.numerator),
            "-movie_timescale", str(fps.numerator), "-map_metadata", "-1", "-map_chapters", "-1"]


def cut_clip(event, path, folder, number, fps, width, height, cover, crf, color):
    out = folder / f"shot_{number:04d}.mp4"
    length = event.end - event.start
    shape = "increase" if cover else "decrease"
    framing = (f"crop={width}:{height}" if cover else
               f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black")
    # trim is zero-based on decoded frames, independent of container edit lists.
    rate = event.source_fps * event.speed
    filters = (f"trim=start_frame={event.first}:end_frame={event.last},"
               f"settb=1/{rate.numerator},setpts=N*{rate.denominator},"
               f"fps=fps={fps}:round=up:eof_action=pass,"
               f"tpad=stop_mode=clone:stop=1,trim=end_frame={length},"
               f"scale={width}:{height}:force_original_aspect_ratio={shape}:"
               f"force_divisible_by=2:flags=lanczos:out_range=tv:out_color_matrix=bt709,"
               f"{framing},setsar=1,format=yuv420p")
    ffmpeg(*media_check.INPUT_OPTIONS, "-i", path, "-map", "0:V:0", "-an", "-vf", filters,
           *encoder(fps, crf), *color, "-colorspace", "bt709", "-color_range", "tv", out)
    stream = picture(media_check.probe(out, 300))
    require(int(stream.get("nb_frames", 0)) == length, f"{event.ident}: wrong clip length")
    return out


def join(track, segments, folder, crf):
    fps = track.fps
    if not any(e.overlap for e in track.events):
        # Specify absolute differences, avoiding per-file rounding at e.g. 30000/1001.
        listfile = folder / "cuts.ffconcat"
        with listfile.open("x", encoding="ascii", newline="\n") as target:
            target.write("ffconcat version 1.0\n")
            for event, segment in zip(track.events, segments):
                us = endpoint(event.end*1000000/fps) - endpoint(event.start*1000000/fps)
                target.write(f"file {segment.name}\nduration {us/1000000:.6f}\n")
        return (["-protocol_whitelist", "file", "-f", "concat", "-safe", "1", "-i", listfile],
                ["-map", "0:v:0", "-c:v", "copy", "-video_track_timescale", str(fps.numerator)])
    # All clips have been trimmed and converted. A declared overlap means a dissolve.
    inputs, graph = [], []
    base = f"settb=expr={fps.denominator}/{fps.numerator},setpts=N"
    for i, (item, segment) in enumerate(zip(track.events, segments)):
        inputs.extend(["-i", segment])
        graph.append(f"[{i}:v:0]{base},format=yuv444p[c{i}]")
        if not i:
            label = "[c0]"
            continue
        transition = (f"xfade=transition=fade:duration={float(item.overlap/fps):.9f}:"
                      f"offset={float(item.start/fps):.9f}" if item.overlap else "concat=n=2:v=1:a=0")
        graph.append(f"{label}[c{i}]{transition},{base}[v{i}]")
        label = f"[v{i}]"
    graph.append(label + "format=yuv420p[finished]")
    inputs.extend(["-filter_complex", ";".join(graph)])
    return inputs, ["-map", "[finished]", *encoder(fps, crf)]


def render(track, paths, infos, out, movie, mix, size, cover, crf, handoff):
    width, height = size
    warnings = []
    for key, info in infos.items():
        w, h = displayed_size(info)
        if w * height != h * width:
            warnings.append(f"{key} 画幅不同，复查" + ("中心裁切" if cover else "留边") + "和主体位置")
        if (max if cover else min)(width / w, height / h) > 1.01:
            warnings.append(f"{key} 有放大，核对真实细节")
        if not picture(info).get("color_space"):
            warnings.append(f"{key} 缺色彩矩阵标记，复查色偏")
    # Only declare primaries and transfer characteristics when verified on all chosen clips.
    color = []
    for key, flag in (("color_primaries", "-color_primaries"), ("color_transfer", "-color_trc")):
        tags = {picture(infos[e.source]).get(key) for e in track.events}
        if tags == {"bt709"}:
            color.extend([flag, "bt709"])
        elif len(tags) > 1:
            warnings.append(f"{key} 不一致，按源画面与显示设备检查色彩，未自动统一色域。")
    fade = any(e.overlap for e in track.events)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        folder = out / "segments" if handoff else Path(tmp)
        if handoff:
            folder.mkdir()
        clips = [cut_clip(event, paths[event.source], folder, i, track.fps,
                          width, height, cover, 12 if fade else crf, color)
                 for i, event in enumerate(track.events, 1)]
        inputs, mapping = join(track, clips, folder, crf)
        if mix:
            index = inputs.count("-i")
            inputs.extend(["-i", mix])
            mapping.extend(["-map", f"{index}:a:0", "-c:a", "aac", "-ar", "48000", "-b:a", "256k"])
        else:
            mapping.append("-an")
        ffmpeg(*inputs, *mapping, "-map_chapters", "-1", "-map_metadata", "-1",
               "-movie_timescale", "1000000", "-movflags", "+faststart", movie)
        return (clips if handoff else []), warnings
