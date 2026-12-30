"""Read-only capability discovery. A listed feature is not a render test."""
from __future__ import annotations

import subprocess
import sys

import edit_analysis as analysis
from timeline import require

FILTERS = """
scale select fps trim tpad settb setpts setsar format crop pad xfade concat
blackdetect freezedetect silencedetect loudnorm aformat asetpts aresample
atrim adelay apad atempo anullsrc acrossfade afade asplit sidechaincompress
amix alimiter volume
""".split()
ENCODERS = "libx264 mjpeg rawvideo aac pcm_s16le pcm_s24le pcm_f32le".split()
FALLBACK = ["PROMPT", "PLAN", "QA_RECORDS_ONLY"]


def probe(command):
    try:
        output, _ = analysis.tool(command, timeout=10)
        if output.strip():
            return "AVAILABLE", output.strip()
        return "ERROR", "Empty response"
    except FileNotFoundError:
        return "MISSING", "Not found on PATH"
    except subprocess.TimeoutExpired:
        return "ERROR", "Timed out after 10 seconds"
    except (ValueError, OSError) as exc:
        return "ERROR", str(exc)[:300]


def doctor():
    tools, missing, errors = {}, [], {}
    for name in ("ffmpeg", "ffprobe"):
        state, detail = probe([name, "-version"])
        tools[name] = {"status": state, "detail": (detail.splitlines() or [state])[0]}
        if state != "AVAILABLE":
            missing.append(name)

    matrix = {}
    for group, needed in (("filters", FILTERS), ("encoders", ENCODERS)):
        state = "NOT_CHECKED"
        available = set()
        if tools["ffmpeg"]["status"] == "AVAILABLE":
            state, output = probe(["ffmpeg", "-hide_banner", "-" + group])
            if state == "AVAILABLE":
                # Only the second column is a name. Descriptions may mention other codecs.
                available = {parts[1] for line in output.splitlines()
                             if len(parts := line.split()) >= 2 and parts[1] != "="
                             and len(parts[0]) in (2, 3, 6)}
                if not available:
                    state, output = "ERROR", "Unrecognized FFmpeg listing"
            if state != "AVAILABLE":
                errors[group] = output
        matrix[group] = {key: ("NOT_CHECKED" if state != "AVAILABLE" else
                               "AVAILABLE" if key in available else "MISSING") for key in needed}
        missing.extend(f"{group}.{k}" for k, v in matrix[group].items() if v == "MISSING")

    blocked = any(v["status"] != "AVAILABLE" for v in tools.values())
    mode = "TEXT_ONLY" if blocked else "PARTIAL" if missing or errors else "READY"
    return {"skill": "video-production 2.3", "python": sys.version.split()[0],
            "mode": mode, "features": "FOUND" if mode == "READY" else "INCOMPLETE",
            "missing_or_unusable": missing, "errors": errors, "tools": tools, **matrix,
            "fallback": FALLBACK if mode != "READY" else [],
            "next": {"TEXT_ONLY": "仅执行提示词、策划和已有记录复核。将含 ffmpeg、ffprobe 的 bin 目录加入宿主 PATH，重启宿主后复查。",
                     "PARTIAL": "仅使用已核实的功能，核对缺失组件或更换完整构建后复查。",
                     "READY": "静态检查通过，仍须按实际素材验证。"}[mode],
            "scope": "Local executable listings only. No media, generation or playback tested."}


def require_features(report, filters, encoders=()):
    unavailable = [f"{group}.{name}" for group, needed in (("filters", filters), ("encoders", encoders))
                   for name in needed if report[group][name] != "AVAILABLE"]
    require(not unavailable, "本次操作缺少或未能确认组件 " + ", ".join(unavailable)
            + "。运行 --doctor 核对，可继续提示词、策划或已有记录复核。")
