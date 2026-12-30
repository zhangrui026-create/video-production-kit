"""Short-form local editor. A successful render is always pending viewing."""
from __future__ import annotations

import argparse
from fractions import Fraction
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import automix
import autoselect
from capabilities import doctor, require_features
import edit_analysis as analysis
import edit_handoff
import edit_picture
import edit_review as review
import media_check
import timeline
from timeline import require, ratio


def parser():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("inputs", nargs="*", type=Path, help="Local files in story order")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--doctor", action="store_true", help="Check tools only")
    mode.add_argument("--scan", action="store_true", help="Source metadata and sample frames only")
    mode.add_argument("--seconds", help="Montage target / hard cap, rounded down to complete frames")
    mode.add_argument("--dialogue", action="store_true", help="Shorten long pauses in one talking clip")
    mode.add_argument("--edl", type=Path, help="Execute a timeline.py JSON with --bind ID=file")
    p.add_argument("--free-montage", action="store_true",
                   help="Confirm no protected actions, dialogue, cuts or timing anchors")
    p.add_argument("--require", action="append", default=[], metavar="CHECK",
                   help="Record a mandatory content check in the EDL and review sheet (repeatable)")
    p.add_argument("--loudness-spec", nargs=3, type=float, metavar=("LUFS", "TOL", "MAX_DBTP"),
                   help="Approved integrated target, absolute tolerance and true peak ceiling")
    p.add_argument("--manual-dissolves", action="store_true",
                   help="Allow manual reconstruction of overlaps with --handoff")
    p.add_argument("--bind", action="append", default=[], metavar="ID=FILE")
    p.add_argument("--out", type=Path, help="New output folder (required unless --doctor)")
    p.add_argument("--plan-only", action="store_true", help="Write EDL and source sheet without rendering")
    p.add_argument("--fps", help="Montage rate (e.g. 30, 30000/1001); defaults to first input")
    p.add_argument("--conform-vfr", metavar="FPS", help="Create CFR copies for VFR sources before planning")
    p.add_argument("--size", help="Output canvas, e.g. 1080x1920; defaults to first input")
    p.add_argument("--cover", action="store_true", help="Center crop instead of preserving full frame")
    p.add_argument("--profile", choices=["balanced", "fast", "calm"])
    p.add_argument("--allow-audio-cuts", action="store_true",
                   help="Montage: source sound may be cut with picture, no protected speech")
    p.add_argument("--mute", action="store_true", help="Remove original sound only")
    p.add_argument("--music", type=Path, help="Approved music, at least as long as picture")
    p.add_argument("--voice", type=Path, help="Approved narration from t=0, no longer than picture")
    p.add_argument("--music-db", type=float, default=-18)
    p.add_argument("--no-duck", action="store_true", help="Disable automatic background level reduction")
    p.add_argument("--normalize", action="store_true", help="Aim for -16 LUFS with peak headroom")
    subs = p.add_mutually_exclusive_group()
    subs.add_argument("--source-srt", type=Path, help="Protect and retime approved dialogue source cues")
    subs.add_argument("--srt", type=Path, help="UTF-8 subtitles already timed to the output")
    p.add_argument("--crf", type=int, default=17, choices=range(12, 24), metavar="12..23")
    p.add_argument("--handoff", action="store_true", help="Keep shot media and editing manifest")
    p.add_argument("--threshold", type=float, default=-42, help="Dialogue silence threshold in dB")
    p.add_argument("--gap", type=float, default=1.1, help="Minimum silence in seconds")
    p.add_argument("--handle", type=float, default=.24, help="Seconds kept at each side of a pause")
    return p


def resolve_file(path):
    require(path.is_file(), f"Expected a readable local file: {path}")
    return path.resolve(strict=True)


def bindings(args):
    if args.edl:
        require(not args.inputs and args.bind, "Use --bind ID=path for every timeline source")
        paths = {}
        for value in args.bind:
            key, sep, path = value.partition("=")
            require(sep and key.strip() and key not in paths, f"Invalid or duplicate binding: {value}")
            paths[key] = resolve_file(Path(path))
        return paths
    require(not args.bind and args.inputs, "Supply local input files in story order")
    return {f"A{i:02}": resolve_file(x) for i, x in enumerate(args.inputs, 1)}


def verify_edl(data, sources):
    track = timeline.validate(data)
    require(set(data["sources"]) == set(sources), "Bind all and only EDL sources")
    for key, src in sources.items():
        expected = data["sources"][key]
        require(src["frames"] == expected["frames"]
                and Fraction(src["fps"]) == ratio(expected["fps"], key),
                f"{key}: actual source rate or frame count differs from EDL")
    require(all(e.media == e.source for e in track.events),
            "Render from the bound master only; map proxy decisions back to source frames")
    require(all(Fraction(1, 16) <= e.speed <= 16 for e in track.events), "Speed outside 1/16..16")
    require(1 <= track.fps <= 240, "Invalid delivery rate")
    return track


def plan(args, paths, sources, infos):
    if args.edl:
        data = json.loads(args.edl.read_text(encoding="utf-8-sig"))
        notes = {"mode": "edl", "warnings": ["核实每个源 ID 对应的母素材版本和剪辑意图。"]}
    elif args.dialogue:
        require(len(paths) == 1 and not args.mute, "Dialogue mode needs one clip, with source audio")
        src = sources["A01"]
        protected = (edit_picture.cues(args.source_srt, src["frames"]/Fraction(src["fps"]))
                     if args.source_srt else [])
        data, notes = analysis.dialogue(paths["A01"], sources, infos["A01"],
                                        args.threshold, args.gap, args.handle, protected)
        notes["mode"] = "dialogue"
    else:
        has_sound = any(s["codec_type"] == "audio" for i in infos.values() for s in i["streams"])
        require(not has_sound or args.mute or args.allow_audio_cuts,
                "素材有声音。必须保护对白时请用 --dialogue 或 --edl。"
                "仅在允许按画面切原声时用 --allow-audio-cuts，获准移除原声才用 --mute。")
        fps = ratio(args.fps or sources["A01"]["fps"], "fps")
        seconds = ratio(args.seconds, "seconds")
        frames = int(fps * seconds)
        require(1 <= fps <= 240 and frames > 0, "Check target fps and duration")
        beats = analysis.onsets(args.music, fps, frames) if args.music else []
        data, notes = autoselect.plan(paths, sources, fps, frames, beats=beats,
                                      profile=args.profile or "balanced")
        data["max_seconds"] = str(seconds)
        notes["mode"] = "montage"
        if args.music and not beats:
            notes["warnings"].append("没有检测到明确重音，按画面选段，勿宣称已卡点。")
    if args.require:
        existing = data.get("required", [])
        require(isinstance(existing, list), "Invalid EDL requirements")
        data["required"] = existing + [key for key in args.require if key not in existing]
    notes["free_montage"] = args.free_montage
    return data, notes, verify_edl(data, sources)


def run(args, folder, capabilities):
    paths = bindings(args)
    require(args.seconds or not (args.profile or args.fps or args.allow_audio_cuts),
            "--fps, --profile and --allow-audio-cuts apply to montage only")
    require(not (args.mute and args.allow_audio_cuts), "Specify one source sound policy")
    require(not (args.handoff and (args.scan or args.plan_only)), "Handoff requires rendering")
    require(args.dialogue or (args.threshold, args.gap, args.handle) == (-42, 1.1, .24),
            "Pause parameters require --dialogue")
    require(args.dialogue or not args.source_srt, "--source-srt requires --dialogue")
    for name in ("music", "voice", "srt", "source_srt"):
        path = getattr(args, name)
        if path:
            setattr(args, name, resolve_file(path))
    require(not (args.conform_vfr and args.edl), "Existing EDL requires an already mapped CFR source")
    infos, sources, inventory, digests = {}, {}, {}, set()
    for key, path in paths.items():
        digest = analysis.fingerprint(path)
        require(digest not in digests, "Repeated source bytes. Bind intentional replay once in the EDL.")
        digests.add(digest)
        info = media_check.probe(path, 600)
        extra = {}
        try:
            source = analysis.inspect_video(path, info)
        except analysis.VariableRate:
            if not args.conform_vfr:
                raise
            require_features(capabilities, ["fps", "setpts"], ["libx264"])
            target = folder / (key + "_CFR.mov")
            extra = {"original": {"file": path.name, "sha256": digest, "probe": info},
                     "mapping": "CFR coordinates, nearest timestamps relative to the first video frame"}
            info, source = analysis.conform(path, info, target, ratio(args.conform_vfr, "fps"))
            path = paths[key] = target
            digest = analysis.fingerprint(target)
        sources[key], infos[key] = source, info
        inventory[key] = {"file": path.name, "sha256": digest, **source, "probe": info, **extra}
    if args.edl and args.edl.with_name("sources.json").is_file():
        previous = json.loads(args.edl.with_name("sources.json").read_text(encoding="utf-8-sig"))
        for key, item in inventory.items():
            require(key in previous and previous[key]["sha256"] == item["sha256"],
                    f"{key}: source changed since this plan was created")
    review.save(folder, "sources.json", inventory)
    if args.scan or args.plan_only:
        review.source_sheet(paths, sources, folder)
    if args.scan:
        return {"status": "NO_EXPORT", "inspect": "sources.html", "sources": sources}
    data, notes, track = plan(args, paths, sources, infos)
    require(not (args.handoff and not args.manual_dissolves and any(e.overlap for e in track.events)),
            "--handoff supports hard cuts only. For manual reconstruction add --manual-dissolves.")
    size = analysis.displayed_size(infos[track.events[0].source])
    if args.size:
        require(re.fullmatch(r"[0-9]+x[0-9]+", args.size), "Canvas example: 1080x1920")
        size = tuple(map(int, args.size.split("x")))
    require(all(16 <= x <= 8192 and not x % 2 for x in size),
            "Provide even canvas dimensions in 16..8192 via --size")
    total = track.events[-1].end
    notes["output"] = {"width": size[0], "height": size[1], "fit": "cover" if args.cover else "contain",
                       "crf": args.crf, "mute": args.mute, "fps": str(track.fps),
                       "frames": total, "seconds": float(total/track.fps)}
    notes["extras"] = {key: {"file": value.name, "sha256": analysis.fingerprint(value)}
                       for key in ("music", "voice", "srt", "source_srt") if (value := getattr(args, key))}
    review.save(folder, "timeline.json", data)
    notes["warnings"].extend(f"{key} 由 VFR 转换，时间线引用新 CFR 文件，复核口型与运动节奏。"
                             for key, row in inventory.items() if "original" in row)
    review.save(folder, "selection.json", notes)
    if args.plan_only:
        return {"status": "NO_EXPORT", "timeline": "timeline.json", **notes["output"]}
    if any(e.overlap for e in track.events):
        require_features(capabilities, ["xfade"])
    source_audio = not args.mute and any(
        s["codec_type"] == "audio" for e in track.events for s in infos[e.source]["streams"])
    if source_audio or args.voice or args.music:
        filters = ["atrim", "alimiter", "aresample", "asetpts", "aformat", "apad"]
        if source_audio and any(e.overlap for e in track.events):
            filters.append("acrossfade")
        if args.normalize:
            filters.append("loudnorm")
        require_features(capabilities, filters, ["aac", "pcm_s24le"])
    warnings = notes["warnings"] + track.warnings
    srt = None
    if args.srt or args.source_srt:
        srt = folder / "film_review.srt"
        retime = (track, sources["A01"]["frames"]) if args.source_srt else None
        warnings += edit_picture.captions(args.srt or args.source_srt, srt, total/track.fps,
                                          dialogue=retime)
    mix = folder / "mix.wav"
    audio = automix.render(track, paths, infos, mix, music=args.music, voice=args.voice,
                           music_db=args.music_db, mute=args.mute, normalize=args.normalize,
                           duck=not args.no_duck)
    if not audio["audio"]:
        mix = None
    warnings += audio["warnings"]
    movie = folder / "film_review.mp4"
    clips, alerts = edit_picture.render(track, paths, infos, folder, movie, mix,
                                       size, args.cover, args.crf, args.handoff)
    limit = ratio(data["max_seconds"], "max_seconds") if "max_seconds" in data else None
    report = review.check(movie, track, size, bool(mix), limit, folder,
                          spec=args.loudness_spec, required=data.get("required", []), srt=srt)
    warnings += alerts + report["warnings"]
    if args.handoff:
        report["handoff"] = edit_handoff.write_handoff(track, folder, clips, mix, srt, *size,
                                                       manual=args.manual_dissolves)
    report["warnings"] = list(dict.fromkeys(warnings))
    report["mix"] = audio
    report["file"] = movie.name
    review.page(movie, track, report, report["warnings"], folder, srt)
    review.save(folder, "report.json", report)
    return {"status": report["release"]["status"], "movie": movie.name, "review": "review.html",
            **notes["output"], "warnings": report["warnings"]}


def execute(args):
    if args.doctor:
        return doctor()
    require(args.seconds is None or (args.free_montage and not args.require),
            "--seconds 只适用于无必保动作、对白、剪点或锚点的自由选段。"
            "确认后加 --free-montage，存在硬要求请用 --edl 和 --require。")
    require(not args.free_montage or args.seconds is not None, "--free-montage requires --seconds")
    require(not args.require or args.edl, "--require requires --edl")
    require(not args.manual_dissolves or (args.edl and args.handoff),
            "--manual-dissolves requires --edl and --handoff")
    if args.loudness_spec is not None:
        require(not (args.plan_only or args.scan) and all(map(math.isfinite, args.loudness_spec))
                and args.loudness_spec[1] >= 0, "Expected finite render loudness limits and tolerance >= 0")
    capabilities = doctor()
    if capabilities["mode"] == "TEXT_ONLY":
        return {**capabilities, "status": "NO_EXPORT", "blocked": True}
    require(args.out is not None, "Specify --out followed by a new folder name")
    require_features(capabilities, ["select", "scale"], ["mjpeg"])
    if args.dialogue:
        require_features(capabilities, ["asetpts", "silencedetect"])
    if args.seconds:
        require_features(capabilities, ["format"], ["rawvideo"])
    if not (args.scan or args.plan_only):
        require_features(capabilities, ["trim", "fps", "tpad", "setpts", "settb", "setsar",
                         "format", "crop" if args.cover else "pad", "blackdetect", "freezedetect"],
                         ["libx264"])
    dest = args.out.absolute()
    require(not dest.exists() and not dest.is_symlink(), "Output exists. Use a new version folder.")
    require(dest.parent.is_dir(), "Output parent must be an existing directory")
    with tempfile.TemporaryDirectory(prefix=".autocut-", dir=dest.parent) as tmp:
        folder = Path(tmp)
        report = run(args, folder, capabilities)
        dest.mkdir(exist_ok=False)
        for item in folder.iterdir():
            item.rename(dest/item.name)
    return {"folder": str(dest), **report}


def main():
    try:
        result = execute(parser().parse_args())
        print(json.dumps(result, indent=2, ensure_ascii=False))
        if result.get("blocked"):
            return 2
        return int(result.get("features") == "INCOMPLETE" or result.get("status") == "DRAFT")
    except (OSError, ValueError, KeyError, TypeError, OverflowError, subprocess.TimeoutExpired) as exc:
        print(f"AutoCut stopped: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    sys.exit(main())
