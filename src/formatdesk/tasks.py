"""任务的输入约定、暂存和最终结果发布。"""

from dataclasses import dataclass
import os
import sys
from pathlib import Path
from tempfile import mkdtemp
from typing import Literal


Route = Literal["R1", "R2", "R3", "R4", "R5"]
# Each pair is inclusive; a None end is an open range that only a page count can close.
PageRange = tuple[tuple[int, int | None], ...]
_PAGE_RANGE_HINT = "页码范围格式无效：请使用 15-25、3,5,7-9、1- 或 -25。"
_PAGE_RANGE_DASHES = str.maketrans({"－": "-", "–": "-", "—": "-", "，": ",", "；": ",", "、": ",", "　": " "})
OUTPUT_PDF = {"R2", "R3"}
ROUTE_NAMES = {
    "R1": "EPUB → Markdown",
    "R2": "Markdown → PDF",
    "R3": "EPUB → PDF",
    "R4": "PDF → Markdown",
    "R5": "Word → Markdown",
}
AUTO_ROUTES = dict.fromkeys((".md", ".markdown", ".mkd", ".mdown", ".txt"), "R2") | {
    ".pdf": "R4", ".docx": "R5", ".epub": "",
}
OCR_MODES = ("速读", "精修")
UNFINISHED = {"待选格式", "待就绪", "待转换", "排队中", "转换中", "正在取消"}


def parse_page_range(text: str) -> PageRange | None:
    """Parse ``15-25``, ``3,5,7-9``, ``1-``, ``-25``; empty means the whole document."""
    spec = (text or "").translate(_PAGE_RANGE_DASHES).strip()
    if not spec:
        return None
    ranges: list[tuple[int, int | None]] = []
    for token in spec.split(","):
        token = token.strip()
        if not token:
            raise ValueError(_PAGE_RANGE_HINT)
        start_text, dash, end_text = token.partition("-")
        start_text, end_text = start_text.strip(), end_text.strip()
        if not start_text and not end_text:
            raise ValueError(_PAGE_RANGE_HINT)
        try:
            start = int(start_text) if start_text else 1
            end: int | None = int(end_text) if end_text else (None if dash else start)
        except ValueError:
            raise ValueError(_PAGE_RANGE_HINT) from None
        if start < 1 or (end is not None and end < start):
            raise ValueError(_PAGE_RANGE_HINT)
        ranges.append((start, end))
    return tuple(ranges)


def resolve_page_ranges(ranges: PageRange, page_count: int) -> tuple[tuple[int, int], ...]:
    """Close open ends against the real page count, then merge overlapping ranges."""
    if not ranges:
        return ()
    resolved: list[tuple[int, int]] = []
    for start, end in ranges:
        end = page_count if end is None else end
        if start > page_count or end > page_count:
            raise ValueError(f"页码范围超出 PDF 页数（共 {page_count} 页）。")
        resolved.append((start, end))
    merged: list[tuple[int, int]] = []
    for start, end in sorted(resolved):
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return tuple(merged)


def page_range_suffix(ranges: tuple[tuple[int, int], ...] | None) -> str:
    """File-name suffix for a subset: ``-p15-25``, ``-p19``, ``-p3-5_7-9``."""
    if not ranges:
        return ""
    parts = [str(start) if start == end else f"{start}-{end}" for start, end in ranges]
    return "-p" + "_".join(parts)


def page_numbers(ranges: tuple[tuple[int, int], ...] | None, page_count: int) -> list[int]:
    if not ranges:
        return list(range(1, page_count + 1))
    return [number for start, end in ranges for number in range(start, end + 1)]


def _user_data_roots() -> list[Path]:
    """按 Windows 规范存放用户级数据的根目录（不随安装目录迁移）。"""
    roots: list[Path] = []
    local = os.environ.get("LOCALAPPDATA", "").strip()
    roaming = os.environ.get("APPDATA", "").strip()
    if local:
        roots.append(Path(local) / "FormatDesk")
    if roaming:
        roots.append(Path(roaming) / "FormatDesk")
    if not roots:
        roots.append(Path.home() / "FormatDesk")
    return roots


def _workspace_roots() -> list[Path]:
    """应用、仓库与用户数据根目录（用于自动查找 ocr-support / OCR_test）。"""
    if getattr(sys, "frozen", False):
        return [Path(sys.executable).resolve().parent, *_user_data_roots()]
    repo = Path(__file__).resolve().parents[2]
    return [repo, repo.parent, *_user_data_roots()]


def find_ocr_workspace(configured: str = "", roots: list[Path] | None = None) -> Path | None:
    """查找 OCR 工作区（精修档用）：设置值 → 环境变量 → 各级根目录下的 ocr-support/OCR_test。

    标准位置是 ``%LOCALAPPDATA%\\FormatDesk\\ocr-support``；也兼容项目根目录、
    EXE 同目录以及 ``OCR_test`` 旧目录。工作区需同时具备
    ``scripts/pdf_page_m1.py`` 与 ``envs/tools/Scripts/python.exe``。
    """
    def usable(path: Path) -> Path | None:
        if (path / "scripts" / "pdf_page_m1.py").is_file() and (
                path / "envs" / "tools" / "Scripts" / "python.exe").is_file():
            return path
        return None

    candidates: list[Path] = []
    if configured.strip():
        candidates.append(Path(configured).expanduser())
    for name in ("FORMATDESK_OCR_WORKSPACE", "FORMATDESK_OCR_SUPPORT"):
        env = os.environ.get(name, "").strip()
        if env:
            candidates.append(Path(env).expanduser())
    for root in roots if roots is not None else _workspace_roots():
        candidates.append(root / "ocr-support")
        candidates.append(root / "OCR_test")
    for candidate in candidates:
        found = usable(candidate)
        if found:
            return found
    return None


class JobError(RuntimeError):
    def __init__(self, message: str, kind: str = "engine", page: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.page = page


@dataclass(frozen=True)
class ResolvedTools:
    pandoc: Path | None = None
    xelatex: Path | None = None
    edge: Path | None = None
    ocr_model_dir: Path | None = None
    ocr_workspace: Path | None = None


@dataclass(frozen=True)
class JobRequest:
    source: Path
    route: Route
    stage_dir: Path
    toc: bool = False
    page_size: Literal["auto", "a4"] = "auto"
    page_range: tuple[tuple[int, int], ...] | None = None
    ocr_mode: str = "速读"


@dataclass(frozen=True)
class JobResult:
    staged_main: Path
    warnings: tuple[str, ...] = ()


@dataclass(eq=False)
class Row:
    source: Path
    route: str = ""
    status: str = "待选格式"
    message: str = "选择此 EPUB 的输出格式"
    toc: bool = False
    page_size: str = "auto"
    final: Path | None = None
    final_relative: Path | None = None
    percent: int | None = None
    error_kind: str = ""
    error_page: int | None = None
    page_range: str = ""
    page_ranges: tuple[tuple[int, int], ...] | None = None
    ocr_mode: str = "速读"


class Queue:
    def __init__(self):
        self.rows: list[Row] = []

    def _duplicate(self, path: Path, route: str, exclude: Row | None = None) -> bool:
        return any(
            row is not exclude and row.status in UNFINISHED and row.route == route
            and os.path.normcase(row.source) == os.path.normcase(path)
            for row in self.rows
        )

    def add(self, source: Path) -> Row | None:
        suffix = source.suffix.lower()
        if suffix == ".doc":
            raise JobError("旧版 .doc 请先另存为 .docx。", "unsupported")
        if suffix not in AUTO_ROUTES:
            raise JobError("请选择 EPUB、PDF、Markdown、TXT 或 Word 文件。", "unsupported")
        route = AUTO_ROUTES[suffix]
        if self._duplicate(source, route):
            return None
        row = Row(source)
        self.set_route(row, route)
        self.rows.append(row)
        return row

    def set_route(self, row: Row, route: str) -> bool:
        if self._duplicate(row.source, route, exclude=row):
            return False
        row.route = route
        row.status = "待转换" if route else "待选格式"
        row.message = "" if route else "选择此 EPUB 的输出格式"
        row.percent = None
        row.error_kind = ""
        row.error_page = None
        row.page_ranges = None
        return True


def make_stage(output: Path) -> Path:
    """Create an empty work area on the output volume."""
    try:
        stage = Path(mkdtemp(prefix=".formatdesk-", dir=output))
        (stage / "work").mkdir()
        (stage / "result").mkdir()
    except OSError as exc:
        raise JobError(f"无法在输出目录写入。请更换目录。{exc}", "output_directory") from exc
    return stage


def publish_result(output: Path, stage: Path, stem: str, result: JobResult) -> Path:
    candidate = (stage / "result").resolve()
    main = result.staged_main.resolve()
    if main.parent != candidate or not main.is_file() or main.stat().st_size == 0:
        raise JobError("转换进程没有返回有效的产物。", "output")
    is_pdf = main.suffix.lower() == ".pdf"
    if is_pdf:
        import pymupdf

        try:
            with pymupdf.open(main) as doc:
                if not doc.is_pdf or not doc.page_count:
                    raise ValueError("PDF 没有页面")
        except (RuntimeError, ValueError) as exc:
            raise JobError(f"无法打开转换后的 PDF。{exc}", "output") from exc
    else:
        try:
            from markdown_it import MarkdownIt
            from urllib.parse import unquote, urlsplit

            text = main.read_text(encoding="utf-8")
            for block in MarkdownIt().parse(text):
                for token in block.children or ():
                    if token.type != "image":
                        continue
                    reference = unquote(token.attrGet("src"))
                    parts = urlsplit(reference)
                    image = (candidate / parts.path).resolve()
                    if parts.scheme or parts.netloc or not image.is_relative_to(candidate) or not image.is_file():
                        raise JobError(f"产物中的图片引用无效：{reference}", "output")
        except (UnicodeError, OSError) as exc:
            raise JobError("转换后的 Markdown 无法作为 UTF-8 读取。", "output") from exc

    # Windows rename keeps a newly created destination intact on a collision.
    index = 1
    while True:
        name = stem if index == 1 else f"{stem} ({index})"
        target = output / (name + ".pdf" if is_pdf else name)
        if not target.exists():
            try:
                (main if is_pdf else candidate).rename(target)
                return target if is_pdf else target / main.name
            except FileExistsError:
                pass
            except OSError as exc:
                raise JobError(f"无法保存结果。请检查输出目录。{exc}", "output_directory") from exc
        index += 1
