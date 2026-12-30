# Video Production Kit (通用视频制作体系)

**Deterministic AI video production, editing, Decimal budget ledger, and frame-level QA harness with Agent Skills.**

**2.3　|　设计 → 生成 → 剪辑 → 交付 → 局部返修**

---

## English Overview

Most AI video repositories are just prompt collections. **Video Production Kit** turns end-to-end AI video production into a verifiable engineering pipeline powered by **19 pure-Python deterministic scripts**, **16 on-demand reference modules**, **123 unit tests**, and a portable **Agent Skill** (`video-production/`).

### Key Capabilities

- **Exact Frame-Rate Editing (`autocut.py`, `timeline.py`, `direct.py`)**: Uses exact `Fraction` arithmetic (no floating-point frame drift, e.g. `15s` at `30000/1001 fps` = `449` complete frames), supports montage, dialogue pause trimming, explicit EDL rendering, and locked audio/subtitle checks.
- **Pre-Reserve / Settle Budget Ledger (`budget.py`)**: Uses `Decimal` arithmetic to reserve maximum quoted spend *before* generation and settle against receipts afterward, preventing concurrent retry overspending.
- **Frame-Level Proof & Layout Verification (`proof.py`, `layout.py`, `media_check.py`)**: Verifies actual decoded CFR frame boundaries, interval unions, region RGB diffs, commercial layout clearances, and loudness measurements.
- **Anti-Fake-FINAL Release Gate (`release.py`, `deliver.py`, `inventory.py`)**: Separates `NO_EXPORT`, `DRAFT`, `REVIEW`, and `FINAL` states so unverified or unplayed exports can never be falsely approved.
- **Portable Packaging (`build.py`)**: Generates a standalone single-file markdown guide, a skill ZIP, and a full distribution ZIP directly from `video-production/`. Prebuilt `.zip` artifacts are ignored in Git and published on **GitHub Releases** (or rebuild locally anytime with `python3 -B build.py`).

### Quick Start (Python 3.9+ & FFmpeg)

```bash
# Check local tool capabilities
python3 -B video-production/scripts/autocut.py --doctor

# Run the full test suite (123 tests)
python3 -B -m unittest discover -s tests -p "test_*.py" -v

# Rebuild portable single-file guide and ZIP packages
python3 -B build.py
```

---

## 中文完整说明

把一句需求变成可核验的交付物。可在一个智能体中完成，也可在对话模型、图像或视频生成器、剪辑软件和审片人之间接力。所有必要规则和模板都在本目录内，整个目录可独立移动。无需原来的技能、账号或工程。

> **发行包下载说明**：为保持源码仓精简，Git 仓库不提交 `portable/*.zip` 二进制压缩包。你可以直接从 [GitHub Releases](https://github.com/zhangrui026-create/video-production-kit/releases) 下载 `v2.3.0` 对应的 `video-production.zip` 与 `通用视频制作体系-完整版.zip`，或在本地运行 `python3 -B build.py` 现场重建。

## 2.3 快速选择

- **只要 5 秒提示词**　用 TINY，直接交正文。简单单段成片保留真实验收记录。
- **Windows 自检**　将下列路径换成实际加载的技能目录，运行 `py -3 -B "技能目录/scripts/autocut.py" --doctor`。缺工具时仍可在宿主完成提示词、方案和已有记录复核。见[工具映射](video-production/references/tools.md)。
- **从 2.2 迁移**　自由选段命令须追加 `--free-montage`。必保动作或对白走 `--edl` 并传 `--require`。详见[自动剪辑](video-production/references/autocut.md)。旧状态表仍可读，新版响度 MEASURED 需要按项目标准判定。
- **交付复查**　[锁定音轨与字幕](video-production/references/timeline.md) · [独立复核和回看记录](video-production/references/qa.md)。叠化交接提供手工重建表。

## WorkBuddy 升级

保留旧版，从 GitHub Releases 下载并导入 `video-production.zip`（或本地运行 `python3 -B build.py` 生成），只启用一个同名技能。重新开会话，粘贴[启动与验收](portable/WorkBuddy-启动与验收.txt)的第一段。无生成费用即可验证规则、预算试算与脚本能力。

| 想解决的问题 | 2.3 的使用路径 |
|---|---|
| 信息贴主体、按钮字偏、换价后溢出 | [商业画面设计](video-production/references/visual.md) · [版式工作表](video-production/assets/visual-brief.md) · [按实帧量取与复验](video-production/references/layout.md) |
| 画面漂亮，观众仍不明白 | [导演决策](video-production/references/direction.md) · [导演工作表](video-production/assets/director.md)，用现有素材验证开头、行动与结果 |
| 选段截断动作、状态跳变 | [已审候选排表](video-production/references/execution.md)第 1 节，标记必要事件后用 direct.py 输出硬切表 |
| 切点早一帧、叠化重复计时、手机字小 | 同页第 2 节，proof.py 校验时间戳、定位切点、提取实帧、核算并集和标注框 |
| 试音、重试或并发任务超支 | [分项预算](video-production/references/budget.md)，budget.py 先预留再核销。需要宿主按顺序执行，无法代管平台扣费 |
| 记录说交了，包里找不到 | [交付清点](video-production/references/inventory.md)与[整单校验](video-production/references/execution.md)第 3 节，核实际文件、逐片证据、附件和费用 |

## 直接看自动剪辑效果

[播放 9 秒海岸样片](examples/coast_review/film_review.mp4) · [打开逐镜审片页](examples/coast_review/review.html) · **[开始自动剪辑](04-自动剪辑与剪映使用指南.md)**

本地命令环境已可执行视觉混剪、口播精简、指定剪辑表渲染和配乐混音。默认生成 MP4 待审片，硬切或手工重建叠化均可保留分段。复杂剧情与必保对白先由能看懂原片的执行者核定剪点。程序不操作剪映界面。

## 先选一种使用方式

| 你的工作环境 | 直接使用 | 第一步 |
|---|---|---|
| 可上传文档的聊天模型 | [通用视频制作单文件](portable/通用视频制作-单文件.md) | 附上此文件和经允许使用的素材，发送下方启动指令 |
| 能读取项目文件的智能体 | [SKILL.md](video-production/SKILL.md) | 给它读取整个 video-production 目录的权限，指定入口 |
| 支持 Agent Skills 的宿主 | Release 中的 `video-production.zip` 或 [技能目录](video-production/) | 按宿主支持的方式导入技能，运行安装自检 |
| 只有一个文本框或小上下文 | [短指令](portable/短指令.txt) | 复制短指令，再贴本次需要的章节和需求 |
| 能调用命令行的剪辑工作站 | [时间线](video-production/references/timeline.md) · [媒体检查](video-production/references/media.md) | 按 [自动剪辑指南](04-自动剪辑与剪映使用指南.md) 运行本地脚本，或仅复核时间线和成片 |

**第一次使用，从这里复制**

```text
本项目使用《通用视频制作体系》。先读主入口，按本次任务选相关章节。
只接收资料和自检，不生成、不扣费、不上传素材。
请说明你能读到哪些模块、能否真实看视频和听声音、能否调用生成和剪辑工具。
再回答三个问题：15 秒硬上限在 30000/1001 fps 下最多多少完整帧？
没有播放器能否交付 FINAL？同一衔接段失败两次后怎么办？
```

合格回答应包括 **449 帧**、**缺完整回看证据时不能标 FINAL**、**停止自动生成，改用已有素材或提出非生成衔接**。能答对只说明读到了相关规则。工具可用性还要靠实际回执验证。

## 使用资料

1. [安装教程](01-安装教程.md)　从免安装到本地技能、项目规则、API 和命令行，含自检、升级和卸载。
2. [使用手册](02-使用手册.md)　六种任务、短指令范例、如何换模型、如何核实交付状态。
3. [完整示例与验收](03-完整示例与验收.md)　从 15 秒双角色片、38 秒混剪到只修 2 秒，附可运行的示范剪辑表。
4. [自动剪辑与剪映使用指南](04-自动剪辑与剪映使用指南.md)　含 WorkBuddy 指令、样片复现、个人素材替换与剪映交接。

## 资料放在哪里

| 目录 | 用途 |
|---|---|
| [video-production/references](video-production/references/) | 16 个按需阅读的制作模块，包括 15 类场景、生成示例、剪辑、声音、验收与工具适配 |
| [video-production/assets](video-production/assets/) | 交接单、分镜表、身份卡、剪辑表、审片单和状态数据模板 |
| [video-production/scripts](video-production/scripts/) | 自动选段与渲染、声音、交接、时间线核算、媒体技术检查、验收记录汇总 |
| [examples](examples/) · [tests](tests/) | 无声演示素材、待审片、模拟数据和本地回归测试，不含真实客户媒体 |
| [portable](portable/) | 可单独分发的短指令与单文件指南（ZIP 包见 GitHub Releases 或通过 `build.py` 重建） |

**交付边界**　这个包提供制作方法、可复制模板、本地自动剪辑和核验程序。实际生成、剪辑、声音、播放与导出取决于接入的模型、工具、素材和授权。只有规划能力的模型交付方案和接力资料。没有真实导出就没有成片，完整回看缺失时不能正式放行。

## 搬到其他电脑与后续维护

转交完整教程、示例、测试和技能时使用 Release 中的 `通用视频制作体系-完整版.zip`，在单独的空目录解压后打开 README.md。只安装技能时选较小的 `video-production.zip`。完整版不包含自身的重复副本。

`video-production/` 为可维护原件。只在更新本套规则、程序或模板时，从发行目录执行 `python3 -B build.py`，可重新生成单文件及两个 ZIP，覆盖这三个派生文件。短指令单独维护。新增模块需同步更新 build.py 的发布清单。打包前检查清单内的模板未混入项目数据，客户素材和证据记录应放在单独的制作项目内。

## License

Released under the [MIT License](LICENSE).
