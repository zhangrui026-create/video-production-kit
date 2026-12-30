"""Rebuild portable copies in this distribution from the canonical skill."""
from pathlib import Path
import re
import zipfile


ROOT = Path(__file__).resolve().parent
SKILL = ROOT / "video-production"
OUT = ROOT / "portable"
MODULES = ["design", "scenes", "generation", "tools", "edit", "timeline", "audio", "media", "qa", "autocut",
           "direction", "budget", "inventory", "execution", "visual", "layout"]
FORMS = ["handoff", "storyboard", "identity", "review", "director", "visual-brief"]


DATA = {"edl.csv": "剪辑表表头", "release.json": "状态表模板", "takes.json": "已审候选模板",
        "proof-plan.json": "帧与版式检查计划", "inventory.json": "交付清单模板",
        "budget.json": "分项预算模板", "order.json": "整单校验模板",
        "layout-plan.json": "版式测量模板"}


def sections() -> list[Path]:
    return ([SKILL / "SKILL.md"] +
            [SKILL / "references" / (key + ".md") for key in MODULES] +
            [SKILL / "assets" / (key + ".md") for key in FORMS] +
            [SKILL / "assets" / key for key in DATA])


def standalone() -> str:
    files = sections()
    labels = {f: f"M{i:02d}" for i, f in enumerate(files)}
    content = [
        "# 通用视频制作体系 · 单文件版 2.3",
        "可上传为项目知识或在对话中阅读。先执行 M00 的路由，按任务检索对应模块。"
        "每个模块标题保留源文件名供定位。无须另找外部规则。"
        "命令仅供具备授权的本地执行环境参考，独立附件不内嵌可执行脚本。"
        "没有脚本时按同一字段和标准手工复核。示例均为练习数据。",
    ]
    for doc in files:
        text = doc.read_text(encoding="utf-8").strip()
        if doc.suffix == ".md":
            if doc.name == "SKILL.md":
                text = text.split("---", 2)[2].strip()

            def module(match: re.Match) -> str:
                if match[2].startswith("https://"):
                    return match[0]
                target = (doc.parent / match[2]).resolve()
                if target.parent == SKILL / "scripts" and target.is_file():
                    return f"{match[1]}（本地可选 {target.name}）"
                return f"{match[1]}（{labels[target]}）"

            text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", module, text)
            text = re.sub(r"^#(#+) ", r"##\1 ", text, flags=re.M)
            title, text = text.split("\n", 1)
            title = title.lstrip("# ")
        else:
            title = DATA[doc.name]
            text = "~~~" + doc.suffix[1:] + "\n" + text + "\n~~~"
        content.append(f"## {labels[doc]}　{title} · {doc.name}\n\n{text.strip()}")
    return "\n\n".join(content) + "\n"


def archive(destination: Path, files: list[Path]) -> None:
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for file in sorted(files):
            if file.is_symlink() or not file.is_file():
                raise ValueError(f"Unexpected input: {file}")
            bundle.write(file, file.relative_to(ROOT).as_posix())
    with zipfile.ZipFile(destination) as bundle:
        bad = bundle.testzip()
        if bad:
            raise ValueError(f"CRC error: {bad}")


def main() -> None:
    OUT.mkdir(exist_ok=True)
    guide = OUT / "通用视频制作-单文件.md"
    guide.write_text(standalone(), encoding="utf-8")
    skill_files = sections() + [SKILL / "agents/openai.yaml"] + [
        SKILL / "scripts" / (key + ".py") for key in [
            "capabilities", "timeline", "release", "media_check", "autocut", "autoselect", "automix",
            "edit_analysis", "edit_picture", "edit_handoff", "edit_review",
            "direct", "proof", "inventory", "budget", "deliver", "selfcheck", "layout", "inkbox"]]
    skill_zip = OUT / "video-production.zip"
    archive(skill_zip, skill_files)
    extras = [ROOT / key for key in [
        "README.md", "01-安装教程.md", "02-使用手册.md", "03-完整示例与验收.md", "build.py",
        "examples/layout_variants.json", "examples/ip15.json", "examples/cut38.json", "examples/repair38.json",
        "tests/test_portability.py", "tests/test_media.py", "tests/test_workflow.py", "portable/短指令.txt",
        "04-自动剪辑与剪映使用指南.md", "tests/test_autocut.py", "tests/test_autoselect.py",
        "tests/test_automix.py", "tests/test_edit_handoff.py", "tests/test_direct.py",
        "tests/test_proof.py", "tests/test_layout.py", "tests/test_inkbox.py", "tests/test_inventory.py", "tests/test_budget.py", "tests/test_deliver.py",
        "portable/WorkBuddy-启动与验收.txt", "examples/coast_takes.json", "examples/coast_cut.json",
        "examples/coast_plan.json", "examples/coast_proof.json"]]
    # Only ship the bundled, synthetic example. Never recurse into user projects.
    extras += [ROOT / "examples/coast" / key for key in
               ("01.mp4", "02.mp4", "03.mp4")]
    review = ROOT / "examples/coast_review"
    extras += [review / key for key in [
        "film_review.mp4", "review.html", "report.json", "timeline.json",
        "frames.json", "sources.json", "selection.json", "release.json", "handoff.json",
        "剪映导入说明.md", "剪映分段顺序.csv", "segments/cuts.ffconcat"]]
    extras += [review / "frames" / f"group0_{i:04d}.jpg" for i in range(1, 24)]
    extras += [review / "segments" / f"shot_{i:04d}.mp4" for i in range(1, 4)]
    archive(OUT / "通用视频制作体系-完整版.zip", skill_files + extras + [guide, skill_zip])
    print("Rebuilt standalone guide, skill ZIP and full distribution.")


if __name__ == "__main__":
    main()
