"""Build local evidence for inspection; never authorize a final delivery."""
from __future__ import annotations

from fractions import Fraction
import html
import json
import math
from pathlib import Path
import re

import media_check
from edit_analysis import ffmpeg, picture, inspect_video, fingerprint
from timeline import require, endpoint
from release import classify


def save(folder, name, data):
    with (folder / name).open("x", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2, allow_nan=False)
        file.write("\n")


def thumbs(path, folder, prefix, frames):
    """One decode, numbered stills mapped to exact input indices, grouped in HTML."""
    picks = sorted(set(frames))
    folder.mkdir(exist_ok=True)
    expr = "+".join(f"eq(n\\,{int(f)})" for f in picks)
    pattern = folder / (prefix + "_%04d.jpg")
    ffmpeg(*media_check.INPUT_OPTIONS, "-i", path, "-map", "0:V:0", "-vf",
           f"select={expr},scale=384:256:force_original_aspect_ratio=decrease:flags=lanczos",
           "-vsync", "0", "-frames:v", len(picks), "-q:v", "3", pattern)
    names = {n: f"{folder.name}/{prefix}_{i:04d}.jpg" for i, n in enumerate(picks, 1)}
    require(all((folder.parent / x).is_file() for x in names.values()), "Missing review frames")
    return names


def stills(count, fps, maximum=24):
    n = min(count, maximum, max(2, math.ceil(count * 2 / fps)))
    return [endpoint(Fraction((count-1)*i, n-1)) for i in range(n)]


def risks(movie):
    _, log = ffmpeg(*media_check.INPUT_OPTIONS, "-i", movie, "-map", "0:V:0",
                    "-vf", "scale=384:-2,blackdetect=d=0.1:pix_th=0.08:pic_th=0.98,"
                    "freezedetect=n=-49dB:d=0.8", "-an", "-f", "null", "-", level="info")
    found = []
    for line in log.splitlines():
        if "black_start:" in line or "freeze_start:" in line or "freeze_end:" in line:
            found.append(line.rsplit("] ", 1)[-1].strip())
    return found


def loudness_check(reading, spec):
    if reading is None:
        if spec is not None:
            return "FAIL", "已指定响度标准，但导出没有音轨"
        return "NOT_APPLICABLE", "文件无音轨，仍需确认静音符合要求"
    if reading["status"] != "MEASURED":
        return "NOT_CHECKED", "未取得响度值，复核 loudnorm 和音轨 " + reading.get("reason", "")
    lufs, peak = float(reading["LUFS_I"]), float(reading["dBTP"])
    evidence = f"FFmpeg loudnorm · LUFS_I={lufs} LUFS-I · dBTP={peak}"
    if not math.isfinite(lufs) or not math.isfinite(peak):
        return "NOT_CHECKED", evidence + "，检查静音或时长不足"
    if spec is None:
        return "MEASURED", evidence + "，待核项目标准"
    target, tolerance, ceiling = spec
    ok = target - tolerance <= lufs <= target + tolerance and peak <= ceiling
    return ("PASS" if ok else "FAIL"), evidence + f"，要求 {target} ± {tolerance} LUFS-I，峰值 ≤ {ceiling} dBTP"


def check(movie, track, size, audio, limit, folder, *, spec=None, required=(), srt=None):
    info = media_check.probe(movie, 900)
    actual = inspect_video(movie, info)
    video = picture(info)
    count = track.events[-1].end
    require(actual["frames"] == count and Fraction(actual["fps"]) == track.fps,
            f"Export frame or rate mismatch: {actual}")
    require((video["width"], video["height"]) == size and video["codec_name"] == "h264",
            "Unexpected output raster or video codec")
    tracks = [s for s in info["streams"] if s["codec_type"] == "audio"]
    require(len(tracks) == int(audio), "Audio stream count mismatch")
    decoded = media_check.measure(movie, 1800)
    require(decoded["status"] == "PASS", f"Decode failed: {decoded}")
    bounds = media_check.limit_check(info, limit if limit else (count + 1)/track.fps)
    require(bounds["status"] == "PASS", f"Duration check failed: {bounds}")
    template = Path(__file__).resolve().parent.parent / "assets" / "release.json"
    evidence = json.loads(template.read_text(encoding="utf-8"))
    evidence["export"] = movie.name
    evidence["sha256"] = fingerprint(movie)
    checks = evidence["checks"]
    def mark(key, status, text):
        checks[key] = {"status": status, "evidence": text}
    mark("decode", "PASS", "FFmpeg -xerror 全音视频流解码通过")
    mark("duration", "PASS", f"{count} frames @ {track.fps} fps, {bounds}")
    mark("format", "PASS", f"H.264 {size[0]}×{size[1]} {track.fps}fps，音频轨数 {len(tracks)}")
    mark("playback", "NOT_CHECKED", "需正常速度完整回看，含声音、字幕与剪点")
    warnings = []
    reading = None
    if audio:
        sound = tracks[0]
        require(sound["codec_name"] == "aac" and int(sound["sample_rate"]) == 48000
                and sound["channels"] == 2, "Unexpected audio format")
        duration = media_check.seconds(sound, "duration")
        require(duration and abs(duration - count / track.fps) <= 1 / track.fps + Fraction(1,48000),
                "Output sound duration mismatch")
        reading = media_check.measure(movie, 1800, sound["index"])
    state, proof = loudness_check(reading, spec)
    if "loudness" in required and state == "NOT_APPLICABLE":
        state, proof = "FAIL", "必查响度，但导出没有音轨"
    mark("loudness", state, proof)
    if reading and state in ("MEASURED", "PASS", "FAIL"):
        checks["loudness"]["measurement"] = {key: float(reading[key]) for key in ("LUFS_I", "dBTP")}
    if state in ("FAIL", "NOT_CHECKED"):
        warnings.append(proof)
    elif state == "MEASURED":
        if float(reading["dBTP"]) > -1 or abs(float(reading["LUFS_I"]) + 16) > 1:
            warnings.append(proof + "，超出网络首版参考范围")
    if required:
        evidence["required"] = list(required)
        for key in required:
            checks.setdefault(key, {"status": "NOT_CHECKED", "evidence": ""})
    if srt:
        mark("text", "NOT_CHECKED", f"{srt.name} · SHA-256 {fingerprint(srt)} · 时间结构已验，需对片核文案与显示")
    marks = [e.start for e in track.events[1:]]
    if marks:
        mark("cuts", "NOT_CHECKED", f"进入帧 {marks}，见 frames.json，待查接缝与动作")
    else:
        mark("cuts", "NOT_CHECKED" if "cuts" in required else "NOT_APPLICABLE",
             "时间线仅一段，无组装切点，源片内部仍需回看")
    mark("boundaries", "NOT_CHECKED", f"首尾帧 0 / {count-2} / {count-1}，见 frames.json，待查画面")
    defects = risks(movie)
    if defects:
        warnings.append("疑似黑场或定格，核查是否有意设计。" + " / ".join(defects))
    save(folder, "release.json", evidence)
    return {"required": list(required), "streams": info, "verified": actual, "decode": decoded, "max_seconds": bounds,
            "loudness": reading, "suspect_windows": defects, "warnings": warnings,
            "sha256": evidence["sha256"], "release": classify(evidence)}


STYLE = """
<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>逐镜审片</title>
<style>
*{box-sizing:border-box}body{background:#10151a;color:#f5f2e9;margin:auto;max-width:1120px;
font:16px/1.7 system-ui,sans-serif;padding:4vw}h1{font-size:clamp(26px,5vw,46px);margin:6px 0 10px}
h2{font-size:21px;margin:36px 0 10px}small,button:hover{color:#6cddcc}
small{font:600 13px/1.5 monospace;letter-spacing:.09em}p,li{color:#c6cfd4}
video{width:100%;max-height:60vh;background:black}section{display:grid;grid-template-columns:
repeat(auto-fit,minmax(min(100%,210px),1fr));gap:10px}button{font:inherit;text-align:left;
border:1px solid #323f48;cursor:pointer;padding:0;background:#19222b;color:#d5dee5;
border-radius:9px;overflow:hidden}span{display:block;padding:6px 12px;font-size:14px}
img{width:100%;height:162px;object-fit:contain;background:#0b0e11;display:block}
ul{padding-left:20px}a{color:#6cddcc}li{overflow-wrap:anywhere}
</style><body><small>VIDEO PRODUCTION　 /　LOCAL REVIEW</small>
"""


def grid(images, indices, fps, clickable=True):
    cells = []
    for i in indices:
        secs = float(i/fps)
        action = (f'onclick="jump({secs:.7f})"' if clickable else
                  f'onclick="location.href=\'{images[i]}\'"')
        cells.append(f'<button {action}><img alt="第 {i} 帧" src="{images[i]}">'
                     f'<span>{secs:.3f} s　·　帧 {i}</span></button>')
    return "<section>" + "".join(cells) + "</section>"


def source_sheet(paths, sources, folder):
    content = [STYLE, "<h1>原片选镜</h1><p>点击查看抽样图。对白、动作与切点须回到原片复核。</p>"]
    for i, (key, path) in enumerate(paths.items(), 1):
        fps, count = Fraction(sources[key]["fps"]), sources[key]["frames"]
        positions = stills(count, fps)
        names = thumbs(path, folder / "frames", f"source{i}", positions)
        content.extend([f"<h2>{html.escape(key)} · {html.escape(path.name)}</h2>",
                        f"<p>{fps} fps　·　{count} 帧</p>", grid(names, positions, fps, False)])
    (folder/"sources.html").write_text("".join(content)+"</body></html>", encoding="utf-8")


def page(movie, track, report, warnings, folder, srt):
    fps = track.fps
    total = track.events[-1].end
    overview = sorted(set(stills(total, fps, 48) + [total-2]))
    groups = []
    for event in track.events[1:]:
        k = event.start
        indices = {k-1, k}
        if event.overlap:
            indices.update([k+event.overlap//2, k+event.overlap-1, k+event.overlap])
        groups.append((event.ident, sorted(indices)))
    all_frames = sorted(set(overview + [n for _, items in groups for n in items]))
    names = {}
    for i in range(0, len(all_frames), 120):
        names.update(thumbs(movie, folder / "frames", f"group{i}", all_frames[i:i+120]))
    save(folder, "frames.json", names)
    title = f"{float(total/fps):.3f} 秒　·　{len(track.events)} 镜　·　{fps} fps"
    links = '<a href="timeline.json">剪辑表</a>　<a href="report.json">技术记录</a>　<a href="release.json">验收记录</a>'
    if srt:
        links += f'　<a href="{srt.name}">外挂字幕</a>（需在播放器另载）'
    levels = report["loudness"]
    meter = (f'{levels.get("LUFS_I", "待查")} LUFS-I　·　{levels.get("dBTP", "待查")} dBTP'
             if levels else "无音轨")
    status = report["release"]["status"]
    content = [STYLE, f"<h1>待审片　/　{status}</h1>", f"<p>{title}　·　{meter}</p>",
               f'<video id="movie" controls playsinline preload="metadata" src="{movie.name}"></video>',
               f"<p>{links}</p><p>请先正常速度完整回看。点下方画面可从前半秒复查。浏览器跳转有误差，帧号以抽帧记录为准。</p>",
               "<p>本页记录导出时状态。后续复核结论以对应版本的验收记录为准。</p>"]
    if report["required"]:
        content.append("<h2>本次必查项</h2><ul>")
        for key in report["required"]:
            state = ("FAIL" if key in report["release"]["failed"] else
                     "待验" if key in report["release"]["pending"] else "PASS")
            label = "独立复核 · independent_review" if key == "independent_review" else key
            content.append(f"<li>{html.escape(label)} · {state}</li>")
        content.append("</ul>")
    content.append("<h2>复查提示</h2><ul>")
    content.extend(f"<li>{html.escape(x)}</li>" for x in warnings)
    content.append("</ul><h2>全片抽样</h2>"+grid(names, overview, fps))
    for event, indices in groups:
        content.append(f"<h2>进入 {html.escape(event)} 前后</h2>" + grid(names, indices, fps))
    content.append("""<script>function jump(t){const v=document.getElementById('movie');
    v.currentTime=Math.max(0,t-0.5);v.scrollIntoView({block:'center'});v.play()}</script></body></html>""")
    (folder/"review.html").write_text("".join(content), encoding="utf-8")
