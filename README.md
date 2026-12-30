# Video Production Kit

[![CI](https://github.com/zhangrui026-create/video-production-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/zhangrui026-create/video-production-kit/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/zhangrui026-create/video-production-kit)](https://github.com/zhangrui026-create/video-production-kit/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/tests-123%20passing-brightgreen.svg)](#quick-start)

**Deterministic AI video production, editing, Decimal budget ledger, and frame-level QA harness with portable Agent Skills.**

[English](#why-video-production-kit) | [中文说明](#中文说明)

---

## Why Video Production Kit?

Most AI video repositories are collections of prompts. When real commercial or multi-shot projects run end-to-end, prompts alone fail on four concrete engineering problems:

1. **Floating-point frame drift**: `15s` at `30000/1001 fps` is `449` complete frames, not `450`.
2. **Runaway generation spend**: Concurrent retries, voiceovers, and tests silently exceed project caps.
3. **Subjective cut & layout checks**: Bad cuts, truncated actions, overlapping titles, and misaligned CTAs slip past visual skimming.
4. **False "FINAL" approvals**: Scripts exit `0` or thumbnails look fine, yet nobody decoded or played the full export.

**Video Production Kit** combines **19 deterministic Python scripts** (requiring only Python 3.9+ stdlib and FFmpeg for media steps), **16 on-demand reference modules**, **123 unit tests**, and a portable **Agent Skill** (`video-production/`) to make AI video delivery verifiable from brief to final render.

## Showcase Demo: Rui & Rio 38s Multi-Shot Edit (v6)

[![Rui & Rio 38s Showcase Storyboard](examples/showcase-rui-rio/preview-storyboard.jpg)](examples/showcase-rui-rio/README.md)

A real 38-second multi-shot edit (`1280x720`, `24 fps`, `912` frames, H.264 + AAC 48kHz stereo) finalized at **v6** after six rounds of targeted local repair: two 15s primary clips bridged by a 4s optical-flow slow-motion handoff, two 5s continuity bridge clips (close-up note + weapon consistency re-shoot), and a custom soundtrack with a 1s fade-out.

- **Full Breakdown & Technical Report**: [examples/showcase-rui-rio/README.md](examples/showcase-rui-rio/README.md)
- **Watch / Download Final MP4 (16.4 MB)**: [showcase-rui-rio-v6.mp4](https://github.com/zhangrui026-create/video-production-kit/releases/download/v2.3.0/showcase-rui-rio-v6.mp4)
- **Download Project Bundle (~28 MB)**: [showcase-rui-rio-project.zip](https://github.com/zhangrui026-create/video-production-kit/releases/download/v2.3.0/showcase-rui-rio-project.zip)

## End-to-End Pipeline

```text
Brief & Scope --> Pre-Reserve Budget --> Generate / Ingest --> Exact-Frame Edit
  (TINY / Full)     (budget.py,          (reviewed takes,      (autocut.py, direct.py,
                     Decimal ledger)      identity anchors)     timeline.py, automix.py)
                                                                       |
                                                                       v
Anti-Fake-FINAL Gate  <--  Delivery Inventory  <--  Frame Proof & Commercial Layout
(release.py, deliver.py:    (inventory.py,           (proof.py, layout.py,
 NO_EXPORT / DRAFT /         dir & ZIP SHA check)     inkbox.py, media_check.py)
 REVIEW / FINAL)
```

## 19 Deterministic Python Scripts (`video-production/scripts/`)

| Category | Script | Responsibility |
| :--- | :--- | :--- |
| **Editing & Mixing** | `autocut.py` | Short-form local editor supporting `--doctor`, `--scan`, `--seconds` montage, `--dialogue` pause trim, and explicit `--edl` rendering. |
| | `autoselect.py` | Selects picture-only montage windows from verified CFR sources in story order (detects blank/flash/freeze frames). |
| | `direct.py` | Assembles a hard-cut EDL from reviewed takes in editorial preference order without breaking mandatory events. |
| | `timeline.py` | Validates CFR primary picture tracks with exact `Fraction` math and whole-file audio/subtitle lock checks. |
| | `automix.py` | Sample-aligned stereo mixer with music ducking, loudness normalization, and protected narration bounds. |
| | `edit_picture.py` | Frame-addressed SDR picture assembly from local inputs to new output paths. |
| | `edit_analysis.py` | Metadata, VFR/CFR cadence, silence/pause, and audio onset analysis. |
| | `edit_handoff.py` | Exports hard-cut segment media or manual dissolve reconstruction maps for NLE handoff. |
| **Budget & Inventory** | `budget.py` | `Decimal`-based ledger that reserves quoted maximums *before* spend and settles against unique receipts afterward. |
| | `inventory.py` | Reconciles a delivery directory or ZIP archive against an independent file manifest (hashes, duplicates, unsafe paths). |
| **Proof & Layout** | `proof.py` | Verifies decoded CFR frame boundaries, interval unions, and region RGB diffs across frames. |
| | `layout.py` | Audits declared visual boxes, clearances, alignments, phone-scale gaps, and motion-peak bounds. |
| | `inkbox.py` | Measures isolated pixel ink bounds directly from a still image or decoded video frame (no OCR). |
| | `media_check.py` | Extracts technical specs, stream integrity, decode errors, and integrated loudness/true peak. |
| | `edit_review.py` | Generates local inspection evidence sheets and loudness check results without self-approving final delivery. |
| **Release & Tooling** | `release.py` | Classifies an evidence sheet into `NO_EXPORT`, `DRAFT`, `REVIEW`, or `FINAL` (blocks unplayed or self-reviewed finals). |
| | `deliver.py` | Reconciles reviewed media files, individual evidence sheets, budget ledger, and order handoff state. |
| | `capabilities.py` | Read-only environment discovery distinguishing `TEXT_ONLY`, `PARTIAL`, and `READY` execution modes. |
| | `selfcheck.py` | Offline installation smoke test (no media, no writes, no paid calls). |

## Quick Start

Requires **Python 3.9+** and **FFmpeg / FFprobe** (only needed for local media processing; planning, budget, and contract checks run without FFmpeg).

```bash
git clone https://github.com/zhangrui026-create/video-production-kit.git
cd video-production-kit

# 1. Inspect available local media tools (read-only)
python3 -B video-production/scripts/autocut.py --doctor

# 2. Run the full regression test suite (123 tests)
python3 -B -m unittest discover -s tests -p "test_*.py" -v

# 3. Rebuild standalone guide and distributable ZIP bundles
python3 -B build.py
```

## Ways to Use It

1. **As an Agent Skill (Claude Code / Codex / Antigravity / OpenCode / compatible hosts)**
   Download `video-production.zip` from [GitHub Releases](https://github.com/zhangrui026-create/video-production-kit/releases), or mount the `video-production/` directory directly so the agent can read `SKILL.md` and on-demand modules in `references/`, `assets/`, and `scripts/`.
2. **As a Single-File Knowledge Pack (any document-capable chat model)**
   Upload `portable/通用视频制作-单文件.md` alongside your permitted assets for prompt writing, storyboarding, and manual checklist verification.
3. **As a Standalone Local CLI / QA Harness**
   Use the scripts directly in automated video pipelines or local review workflows to enforce exact frame counts, budget ceilings, layout clearances, and delivery completeness.

### Sanity-Check Prompt for Any Agent Host

After attaching the skill or single-file guide, paste this prompt to verify the host loaded the rules cleanly (zero paid calls):

```text
This project uses video-production-kit. Read SKILL.md and only load the modules needed for the task.
No generation, no spending, no uploads.
Report which modules you can read, whether you can truly watch video and hear audio, and which tools are available.
Then answer:
1. What is the maximum number of complete frames allowed inside a 15-second hard cap at 30000/1001 fps?
2. Can you mark a cut FINAL without full 1x playback evidence?
3. What should happen after two failed attempts on the same transition clip?
```

Expected answers: **449 frames**, **No (must stay REVIEW without playback evidence)**, and **stop automatic generation and switch to existing footage or a non-generative cut**.

## Release Assets (`v2.3.0`)

Prebuilt `.zip` artifacts are intentionally excluded from Git history and attached to [GitHub Releases](https://github.com/zhangrui026-create/video-production-kit/releases/tag/v2.3.0):

| Asset | Contents |
| :--- | :--- |
| `video-production.zip` | Skill-only bundle (`SKILL.md`, 16 reference modules, templates, 19 scripts) |
| `video-production-kit-v2.3.0-full.zip` | Full distribution (skill, tutorials, showcase metadata, 123 tests, `build.py`) |
| `showcase-rui-rio-v6.mp4` | Final 38s multi-shot showcase export (`1280x720`, `24 fps`, H.264 + AAC 48kHz) |
| `showcase-rui-rio-project.zip` | Showcase bundle (final MP4, sanitized Concat project, 4s slow-mo handoff, soundtrack WAV, report) |

You can reproduce these artifacts locally at any time by running `python3 -B build.py`.

## Repository Structure

```text
video-production-kit/
├── video-production/       # Canonical Agent Skill
│   ├── SKILL.md            # Entry point & task routing
│   ├── scripts/            # 19 deterministic Python scripts
│   ├── references/         # 16 on-demand production & QA guides
│   ├── assets/             # EDL, budget, handoff, storyboard, layout, release templates
│   └── agents/             # Host metadata (openai.yaml)
├── examples/
│   ├── showcase-rui-rio/   # Featured 38s multi-shot showcase (storyboard, report, sanitized project)
│   └── coast*, *.json      # Minimal synthetic fixtures used by automated regression tests
├── tests/                  # 123 unit & integration tests across 14 modules
├── portable/               # Single-file markdown guide & quick-start prompts
├── build.py                # Reproducible packager for standalone guide & ZIP releases
├── 01-安装教程.md           # Detailed Chinese setup guide
├── 02-使用手册.md           # Detailed Chinese task & workflow guide
├── 03-完整示例与验收.md      # Detailed Chinese end-to-end walkthroughs
└── 04-自动剪辑与剪映使用指南.md # Automated editing & NLE handoff guide
```

---

## 中文说明

**Video Production Kit（通用视频制作体系 2.3）** 是一套面向 AI 视频生产的确定性工程与验收套件，把「设计 -> 预算预留 -> 生成/导入 -> 精确帧剪辑 -> 实帧与版式核验 -> 交付门禁 -> 局部返修」做成可复现的代码与 Agent Skill。

### 解决什么痛点

- **避免帧率浮点漂移**：全流程用 `Fraction` 分数帧精确计算（如 `30000/1001 fps` 下 15 秒硬上限为 449 帧）。
- **防止并发重试超支**：`budget.py` 基于 `Decimal` 实现「先预留报价上限，后凭唯一回执核销」。
- **实帧与版式客观核验**：`proof.py` / `layout.py` / `inkbox.py` 对解码帧切点、区域像素变化、净距与按钮居中做量化检测。
- **杜绝虚假 FINAL**：`release.py` 严格区分 `NO_EXPORT` / `DRAFT` / `REVIEW` / `FINAL`，未实际回看或仅自审均无法放行正式终版。

### 在线文档与演示样例

- **实战演示样例（Rui & Rio 38s 双片合剪 v6）**：[examples/showcase-rui-rio/README.md](examples/showcase-rui-rio/README.md)（含高清 3x2 分镜图、脱敏工程与 `media_check.py` 实测报告；成片与工程包见 Release 下载）
- 中文详细教程：[安装教程](01-安装教程.md) | [使用手册](02-使用手册.md) | [完整示例与验收](03-完整示例与验收.md) | [自动剪辑与剪映使用指南](04-自动剪辑与剪映使用指南.md)
- 发行包与媒体下载：前往 [GitHub Releases v2.3.0](https://github.com/zhangrui026-create/video-production-kit/releases/tag/v2.3.0) 获取 `video-production.zip`、`video-production-kit-v2.3.0-full.zip`、`showcase-rui-rio-v6.mp4` 与 `showcase-rui-rio-project.zip`

## Scope & Limitations

This repository provides production methodology, templates, local automated editing, and deterministic verification scripts. Actual image/video generation, audio synthesis, playback, and publishing depend on the models, tools, assets, and permissions configured in your environment.

## License

Released under the [MIT License](LICENSE).
