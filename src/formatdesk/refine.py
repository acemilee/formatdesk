"""精修档：直接复用 OCR_test 工作区已经走通的页面识别链路。

链路（OCR_test 的 ``scripts/pdf_page_m1.py``）：180 dpi 渲染 → PP-DocLayout_plus-L
版面 → 涂白行间公式与编号 → RapidOCR 正文 → 编号识别 → PP-FormulaNet_plus-M
（espcn_x3）行间公式 → 组装 markdown。本模块只做外部进程编排、多页拼接、
细粒度阶段进度与日志转发，不复制其实现，保证结果与 OCR_test 工作区一致。

工作区需具备 ``scripts/``、``src/ocr_hub``、``envs/{tools,paddle,rapidocr}`` 与
``models/``（即 OCR_test 仓库结构）。
"""

from __future__ import annotations

import shutil
import subprocess
import threading
from pathlib import Path

from formatdesk.tasks import (
    JobError, PageRange, page_numbers, parse_page_range, resolve_page_ranges,
)

PAGE_SCRIPT = Path("scripts") / "pdf_page_m1.py"
DPI = 180
FORMULA_ENGINE = "ppformulanet-plus-m"
SUPER_RESOLUTION = "espcn_x3"
NO_WINDOW = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0

# 外部脚本的阶段行 ->（状态栏显示名，页内完成比例）。同页内进度只增不减。
_STAGES = (
    ("渲染", "渲染页面", 0.06),
    ("版面检测", "版面分析", 0.24),
    ("复用版面", "版面分析", 0.24),
    ("忽略上次失败", "版面分析", 0.18),
    ("涂白", "涂白公式区", 0.34),
    ("正文识别", "正文 OCR", 0.55),
    ("公式编号识别", "公式编号", 0.68),
    ("行间公式识别", "公式识别", 0.86),
    ("复用公式识别", "公式识别", 0.86),
    ("表格识别", "表格识别", 0.94),
    ("复用表格", "表格识别", 0.94),
)


def _stage(line: str) -> tuple[str, float] | None:
    for keyword, name, fraction in _STAGES:
        if keyword in line:
            return name, fraction
    return None


def _orchestrator(workspace: Path) -> Path:
    for relative in ("envs/tools/Scripts/python.exe", "envs/paddle/Scripts/python.exe"):
        candidate = workspace / relative
        if candidate.is_file():
            return candidate
    found = shutil.which("python")
    if not found:
        raise JobError("精修档需要 OCR 工作区里的 Python 环境。", "dependency")
    return Path(found)


def _page_count(source: Path) -> int:
    try:
        import pymupdf

        with pymupdf.open(source) as document:
            return document.page_count
    except (OSError, RuntimeError, ValueError) as exc:
        raise JobError("无法读取 PDF 页数，请检查文件后重试。", "input") from exc


def _run_page(script: Path, python: Path, workspace: Path, source: Path, page: int, out_dir: Path,
              pages_dir: Path, emit, log, done: int, total: int, timeout: float) -> str:
    command = [
        str(python), str(script),
        "--pdf", str(source),
        "--page", str(page),
        "--dpi", str(DPI),
        "--out", str(out_dir),
        "--pages-dir", str(pages_dir),
        "--formula-engine", FORMULA_ENGINE,
        "--sr", SUPER_RESOLUTION,
    ]
    try:
        process = subprocess.Popen(
            command, cwd=str(workspace), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW,
        )
    except OSError as exc:
        raise JobError(f"第 {page} 页精修无法启动：{exc}", "engine") from exc
    killer = threading.Timer(timeout, process.kill)
    killer.start()
    base = (done - 1) * 100 / total
    share = 100 / total
    reached = -1.0
    output: list[str] = []
    try:
        assert process.stdout is not None
        for raw in process.stdout:
            line = raw.strip()
            if not line or line.startswith("{"):
                continue
            output.append(line)
            log(line.removeprefix("[m1] ").strip())
            staged = _stage(line)
            if staged is None:
                continue
            name, fraction = staged
            percent = min(99, int(base + share * fraction))
            if percent > reached:
                reached = percent
                emit(f"精修第 {page} / {total} 页 · {name}", percent)
        code = process.wait()
    finally:
        killer.cancel()
    if code != 0:
        detail = "\n".join(output[-8:])[-800:]
        raise JobError(f"第 {page} 页精修失败。{detail}", "engine")
    markdown = out_dir / f"page-{page:04d}.md"
    if not markdown.is_file():
        raise JobError(f"第 {page} 页精修没有产出 Markdown。", "output")
    return markdown.read_text(encoding="utf-8").strip()


def convert(source: Path, target: Path, workspace: Path | None, emit,
            page_range: str | PageRange | None = None, log=None,
            timeout: float = 1800.0) -> tuple[str, ...]:
    """把 PDF（或其中的页码范围）转成精修 Markdown，写到 target。"""
    log = log or (lambda _: None)
    source, target = Path(source).resolve(), Path(target).resolve()
    workspace = Path(workspace) if workspace else None
    if not workspace or not workspace.is_dir():
        raise JobError("精修档需要设置 OCR 工作区。", "dependency")
    script = workspace / PAGE_SCRIPT
    if not script.is_file():
        raise JobError("OCR 工作区里没有 scripts/pdf_page_m1.py。", "dependency")
    python = _orchestrator(workspace)

    count = _page_count(source)
    parsed = parse_page_range(page_range) if isinstance(page_range, str) else page_range
    resolved = resolve_page_ranges(parsed, count) if parsed else None
    pages = page_numbers(resolved, count)
    total = len(pages)
    work = target.parent.parent / "work" / "refine"
    work.mkdir(parents=True, exist_ok=True)
    pages_dir = work / "pages"

    log(f"精修：{total} 页，{DPI} dpi，公式引擎 {FORMULA_ENGINE}（{SUPER_RESOLUTION}）")
    chunks: list[str] = []
    warnings: list[str] = []
    for done, page in enumerate(pages, 1):
        base = (done - 1) * 100 // total
        emit(f"精修第 {page} / {total} 页 · 准备", base)
        text = _run_page(script, python, workspace, source, page, work / f"page-{page:04d}",
                         pages_dir, emit, log, done, total, timeout)
        if not text:
            warnings.append(f"第 {page} 页没有识别出正文。")
        chunks.append(f"<!-- page {page} refine -->\n\n{text}")
        emit(f"精修第 {page} / {total} 页 · 完成", min(99, base + (100 // total)))

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n\n".join(chunks) + "\n", encoding="utf-8")
    images_dir = target.parent / "images"
    for page in pages:
        page_images = work / f"page-{page:04d}" / "images"
        if not page_images.is_dir():
            continue
        images_dir.mkdir(parents=True, exist_ok=True)
        for image in page_images.glob("*.png"):
            shutil.copyfile(image, images_dir / image.name)
    emit(f"已处理完 {total} / {total} 页", 100)
    return tuple(warnings)
