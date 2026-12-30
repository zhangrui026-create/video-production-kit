"""Prepare hard-cut media or a manual dissolve map. Optional third-party draft export is opt-in."""
from __future__ import annotations

import argparse
import csv
from fractions import Fraction
from importlib import metadata
import json
from pathlib import Path
import sys
import tempfile

from timeline import Track, endpoint, natural, ratio, require


ORDER = "剪映分段顺序.csv"
GUIDE = "剪映导入说明.md"
MANIFEST = "handoff.json"
ADAPTER = "pyJianYingDraft"
VERSION = "0.3.1"


def _local(root: Path, ref: str, suffix: str) -> Path:
    require(isinstance(ref, str) and bool(ref) and not any(c in ref for c in "\\\r\n:\0"),
            "Invalid relative media reference")
    relative = Path(ref)
    require(not relative.is_absolute() and ".." not in relative.parts,
            "Expected a path inside this delivery")
    path = (root / relative).resolve(strict=True)
    require(root in path.parents and path.suffix.lower() == suffix and path.is_file()
            and path.stat().st_size > 0, f"Invalid local {suffix} file: {ref}")
    return path


def _clock(frames: int, fps: Fraction) -> str:
    seconds, ms = divmod(endpoint(frames * 1000 / fps), 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}.{ms:03}"


def _cell(value: str) -> str:
    # Escape user-provided labels that spreadsheets could treat as formulas.
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def write_handoff(track: Track, folder: Path, clips: list[Path], mix: Path | None,
                  subtitles: Path | None, width: int, height: int, *, manual=False) -> dict:
    root = folder.resolve(strict=True)
    require(track.events and len(clips) == len(track.events), "One clip per event required")
    fade = any(event.overlap for event in track.events)
    require(not fade or manual, "Hard cuts only unless manual dissolve reconstruction is enabled")
    require(natural(width, "width") and natural(height, "height"), "Invalid canvas")
    for target in (ORDER, GUIDE, MANIFEST):
        if (root / target).exists() or (root / target).is_symlink():
            raise FileExistsError(root / target)

    def ref(path: Path, suffix: str) -> str:
        relative = path.resolve(strict=True).relative_to(root).as_posix()
        _local(root, relative, suffix)
        return relative

    fps = track.fps
    total = track.events[-1].end
    cuts = [{"path": ref(path, ".mp4"), "end": event.end}
            for path, event in zip(clips, track.events)]
    audio = ref(mix, ".wav") if mix is not None else None
    srt = ref(subtitles, ".srt") if subtitles is not None else None
    data = {"version": 1, "width": width, "height": height, "fps": str(fps),
            "clips": cuts, "mix": audio, "subtitles": srt}
    if fade:
        data.update(version=2, mode="manual_dissolves")
        for cut, event in zip(cuts, track.events):
            cut.update(start=event.start, overlap=event.overlap)
    with (root / ORDER).open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["序号", "镜头", "已裁片段", "成片入帧", "成片出帧(不含)", "帧数",
                         "入点(时分秒.毫秒)", "出点(不含)", "母素材", "源入帧", "源出帧(不含)",
                         "源帧率", "已应用速度"] + (["与前镜重叠帧"] if fade else []))
        for i, (event, cut) in enumerate(zip(track.events, cuts), 1):
            writer.writerow([i, _cell(event.ident), _cell(cut["path"]), event.start, event.end,
                             event.end - event.start, _clock(event.start, fps), _clock(event.end, fps),
                             _cell(event.source), event.first, event.last, str(event.source_fps),
                             str(event.speed)] + ([event.overlap] if fade else []))

    sound = f"从零点铺入 `{audio}` 一次。它是合并后的混音，重排镜头后请重查同步。" if audio else "本次无混音文件，请核实静音要求。"
    text = f"使用本地字幕导入 `{srt}`，检查文字、断行、位置与结尾。" if srt else "本次无外挂字幕。"
    supported = ("另有可选的第三方草稿生成方式，见下方。" if fps.denominator == 1 else
                 "本项目使用分数帧率，可选草稿工具仅接收整数帧率，请手动导入并核帧。")
    style = "硬切"
    placement = "从零点依次紧贴放置无声片段"
    if fade:
        style = "素材，含叠化"
        supported = "叠化须手工重建，不提供原生转场草稿。"
        placement = ("按成片入帧、出帧放置各段，无重叠处硬切。重叠处将后镜放在上层，"
                     "在所列重叠帧内将上层不透明度从 0% 线性升至 100%，下层保持不透明。"
                     "按预览检查重叠首帧、中点和结束帧，勿再缩短时间线或重复淡化混音")
    guide = f"""# 剪映桌面端交接

本工程有 {len(cuts)} 段{style}，画幅 {width} × {height}，{fps} fps，共 {total} 帧，约 {_clock(total, fps)}。
此处提供可重排的分段素材。{supported}

## 导入与复核

1. 整个输出目录放到长期位置。新建空工程，按上方画幅和帧率设置。目标软件若不支持精确帧率，先核实转换方案，切勿直接取整。
2. 对照 [{ORDER}]({ORDER}) 的序号，{placement}。CSV 供核对。每段已裁切和变速，保持 1 倍速，不加自动转场。不要同时放入整片预览。
3. {sound}
4. {text}
5. 逐一检查切点两侧。表内从第 0 帧起算，出点不包含该帧，毫秒仅作近似定位。核对总帧数后另存，重开检查离线素材并完整回看。新导出需重新验收。

切点外没有额外源画面。需要拉长片段、分轨改声音或重做速度曲线时，请回到源素材和剪辑计划重新渲染。
"""
    if not fade and fps.denominator == 1:
        guide += f"""
## 可选的剪映草稿实验

此路径未在剪映客户端实机复开验证。仅在目标 Windows 电脑、确认第三方依赖可信且已授权时使用。请先移好整个交接目录，再用已准备好 [{ADAPTER} {VERSION}](https://pypi.org/project/{ADAPTER}/{VERSION}/) 的 Python 环境执行。两条命令按所在目录任选一条，替换输出目录。

```text
发行根目录    py -3 -B video-production/scripts/edit_handoff.py "输出目录" --draft
技能目录      py -3 -B scripts/edit_handoff.py "输出目录" --draft
```

只在输出目录新建 `draft-staging/AutoCut`。不操作剪映配置或原草稿，不启动软件、不自动导出。
确认目标版本支持后，在隔离项目中按该版本的草稿导入方式复开。草稿引用本机绝对路径，移动素材会导致离线。
复核实际画面、混音、字幕及时间线长度。跨平台或版本不兼容时按上面的分段方式导入。
"""
    with (root / GUIDE).open("x", encoding="utf-8") as stream:
        stream.write(guide)
    with (root / MANIFEST).open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
    return {"guide": GUIDE, "order": ORDER, "manifest": MANIFEST, "draft": "NOT_CREATED"}


def _library():
    try:
        require(metadata.version(ADAPTER) == VERSION, f"Only {ADAPTER}=={VERSION} is supported")
        import pyJianYingDraft
        return pyJianYingDraft
    except ImportError as exc:
        raise ValueError(f"Missing optional {ADAPTER}=={VERSION} or dependency. "
                         f"Use {GUIDE} for manual import.") from exc


def make_draft(folder: Path) -> dict:
    root = folder.resolve(strict=True)
    staging = root / "draft-staging"
    if staging.exists() or staging.is_symlink():
        raise FileExistsError(staging)
    data = json.loads(_local(root, MANIFEST, ".json").read_text(encoding="utf-8-sig"))
    require(isinstance(data, dict) and data.get("version") == 1 and not data.get("mode")
            and isinstance(data.get("clips"), list)
            and all(isinstance(c, dict) and set(c) == {"path", "end"} for c in data["clips"]),
            "Invalid handoff or manual dissolve map. Drafts require hard cuts.")
    fps = ratio(data["fps"], "fps")
    require(fps.denominator == 1, "Third-party draft requires integer fps")
    width, height = natural(data["width"], "width"), natural(data["height"], "height")
    require(width and height and isinstance(data["clips"], list) and data["clips"], "Invalid project")
    videos = []
    last = 0
    for clip in data["clips"]:
        end = endpoint(natural(clip["end"], "end") * 1_000_000 / fps)
        require(end > last, "Non-increasing cut")
        videos.append((_local(root, clip["path"], ".mp4"), last, end - last))
        last = end
    mix = _local(root, data["mix"], ".wav") if data["mix"] is not None else None
    srt = _local(root, data["subtitles"], ".srt") if data["subtitles"] is not None else None
    draft = _library()
    warnings = []

    def segment(path: Path, start: int, duration: int, video: bool):
        material = (draft.VideoMaterial if video else draft.AudioMaterial)(str(path))
        # MediaInfo durations may be quantized to milliseconds.
        require(abs(duration - material.duration) <= 1000, f"Duration mismatch: {path.name}")
        span = min(duration, material.duration)
        if span != duration:
            warnings.append(f"{path.name}: mapped {span} us to {duration} us. Verify sync.")
        factory = draft.VideoSegment if video else draft.AudioSegment
        return factory(material, draft.trange(start, duration),
                       source_timerange=draft.trange(0, span))

    with tempfile.TemporaryDirectory(dir=root) as temp:
        script = draft.DraftFolder(temp).create_draft(
            "AutoCut", width, height, fps=int(fps), allow_replace=False)
        script.append_track(draft.TrackSpec(draft.TrackType.video, "picture"))
        for path, start, duration in videos:
            script.add_segment(segment(path, start, duration, True), "picture")
        if mix is not None:
            script.append_track(draft.TrackSpec(draft.TrackType.audio, "mix"))
            script.add_segment(segment(mix, 0, last, False), "mix")
        if srt is not None:
            script.import_srt(str(srt), track_name="captions")
        require(script.duration == last, "Draft duration differs from picture")
        script.save()
        built = Path(temp) / "AutoCut"
        require(any(p.is_file() and p.stat().st_size for p in built.iterdir()), "Empty draft")
        staging.mkdir()
        built.rename(staging / "AutoCut")
    return {"draft": "GENERATED_UNVERIFIED", "folder": str(staging / "AutoCut"),
            "segments": len(videos), "warnings": warnings, "playback": "NOT_CHECKED"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Folder containing handoff.json")
    parser.add_argument("--draft", action="store_true", required=True,
                        help="Create an isolated draft using an optional third-party package")
    args = parser.parse_args()
    try:
        result = make_draft(args.folder)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, ImportError) as exc:
        print(f"Draft not completed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
