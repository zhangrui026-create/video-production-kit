# Showcase: Rui & Rio 38s Multi-Shot Production (v6)

![Rui & Rio 38s Showcase Storyboard](preview-storyboard.jpg)

A real 38-second multi-shot AI video assembly produced with this workflow: two 15s primary clips bridged by an optical-flow slow-motion handoff, two 5s continuity bridge clips, and a custom soundtrack with a 1s tail fade-out. Finalized at **v6** after six rounds of targeted local repair (removing duplicate footage, fixing weapon continuity, optical-flow frame interpolation for slow motion, and tightening the opening cut).

## Downloads (GitHub Releases v2.3.0)

Large media binaries are intentionally kept out of Git history and attached to the release:

- **Final Cut MP4 (16.4 MB)**: [showcase-rui-rio-v6.mp4](https://github.com/zhangrui026-create/video-production-kit/releases/download/v2.3.0/showcase-rui-rio-v6.mp4)
- **Project Bundle ZIP (~28 MB)**: [showcase-rui-rio-project.zip](https://github.com/zhangrui026-create/video-production-kit/releases/download/v2.3.0/showcase-rui-rio-project.zip) — includes the final MP4, sanitized Concat project files, 4s slow-motion handoff clip, soundtrack WAV, storyboard preview, and technical report.

## Timeline Structure (38.00s / 912 Frames @ 24 fps)

Derived directly from [`concat-project/project.concat`](concat-project/project.concat) (all absolute workspace paths replaced with `./media/`):

| Time Window | Duration | Track | Clip | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `00.00s - 09.00s` | `9.00s` (216 f) | Video (`t2`) | `rui-rio-rainy-crossing-15s-final.mp4` | Rainy-night crossing opener (original audio muted) |
| `09.00s - 13.00s` | `4.00s` (96 f) | Video (`t2`) | `handoff-slowmo-interp-4s.mp4` | Optical-flow interpolated slow-motion handoff |
| `13.00s - 18.00s` | `5.00s` (120 f) | Video (`t2`) | `bridge1-rio-note-closeup-5s-final.mp4` | Generated close-up continuity bridge (note) |
| `18.00s - 23.00s` | `5.00s` (120 f) | Video (`t2`) | `bridge2-converge-pistol-v2-5s-final.mp4` | Re-shot bridge fixing weapon consistency |
| `23.00s - 38.00s` | `15.00s` (360 f) | Video (`t2`) | `cyber-city-duo-shooting-15s-final.mp4` | Cyber-city action finale |
| `00.00s - 38.00s` | `38.00s` | Audio (`t18`) | `neon-encounter.wav` | Full-length soundtrack with `1.00s` fade-out |

## Measured Technical Specs

Verified via `video-production/scripts/media_check.py` (full output in [`media-report.json`](media-report.json)) and FFmpeg `loudnorm`:

| Metric | Measured Value |
| :--- | :--- |
| Container / Size | MP4 (`16,427,774` bytes / `15.67 MiB`) |
| Duration | `38.000000s` (video & audio aligned, `start_time=0.000000`) |
| Video Stream | H.264 High, `1280x720`, `yuv420p`, BT.709, Progressive, `24/1 fps`, `912` frames |
| Audio Stream | AAC LC, `48000 Hz`, Stereo (`2` channels), `1783` packets |
| Loudness (FFmpeg `loudnorm`) | `-14.05 LUFS-I`, `+1.04 dBTP` true peak, `10.20 LU` LRA |

> **Honest QA Note**: True peak measured at `+1.04 dBTP` (above a typical `-1.0 dBTP` delivery ceiling). Recorded transparently here rather than hidden — run `automix.py` with `alimiter` / `--normalize` if re-mastering for strict broadcast/platform ceilings.

## Files in This Directory

- `preview-storyboard.jpg` — 3x2 contact sheet sampled at `2.0s`, `7.5s`, `11.0s`, `15.5s`, `20.5s`, `30.0s`
- `media-report.json` — Raw technical probe output from `media_check.py`
- `concat-project/concat.json` & `concat-project/project.concat` — Sanitized Concat project definition

## 中文说明

本目录展示使用本仓库流程完成的实战作品 **《Rui 与 Rio 双片合剪 v6》**（38 秒 / 24 fps / 1280x720 / H.264 + AAC 48kHz 立体声）：由两段 15 秒主素材、一段 4 秒光流补帧慢动作交接、两段 5 秒生成衔接镜头及定制配乐合剪而成，历经 6 轮局部返修定版。

- 高清成片与完整工程包位于 [GitHub Releases v2.3.0](https://github.com/zhangrui026-create/video-production-kit/releases/tag/v2.3.0)（不占用 Git 源码历史）。
- 仓库内保留高清分镜预览图、脱敏工程文件与 `media_check.py` 实测 JSON 报告，供对照时间线结构与验收口径。
