"""任务的输入约定、暂存和最终结果发布。"""

from dataclasses import dataclass
import os
from pathlib import Path
from tempfile import mkdtemp
from typing import Literal


Route = Literal["R1", "R2", "R3", "R4", "R5", "R4T"]
OUTPUT_PDF = {"R2", "R3"}
ROUTE_NAMES = {
    "R1": "EPUB → Markdown",
    "R2": "Markdown → PDF",
    "R3": "EPUB → PDF",
    "R4": "PDF → Markdown",
    "R4T": "公式图片 → LaTeX",
    "R5": "Word → Markdown",
}
AUTO_ROUTES = dict.fromkeys((".md", ".markdown", ".mkd", ".mdown", ".txt"), "R2") | {
    ".pdf": "R4", ".docx": "R5", ".epub": "",
}
UNFINISHED = {"待选格式", "待就绪", "待转换", "排队中", "转换中", "正在取消"}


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
    paddle_python: Path | None = None
    formula_models: Path | None = None


@dataclass(frozen=True)
class JobRequest:
    source: Path
    route: Route
    stage_dir: Path
    toc: bool = False
    page_size: Literal["auto", "a4"] = "auto"
    formula_images: bool = False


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
    formula_images: bool = False


class Queue:
    def __init__(self):
        self.rows: list[Row] = []

    def _duplicate(self, path: Path, route: str, exclude: Row | None = None) -> bool:
        return any(
            row is not exclude and row.status in UNFINISHED and row.route == route
            and os.path.normcase(row.source) == os.path.normcase(path)
            for row in self.rows
        )

    def add(self, source: Path, *, formula_edition=False) -> Row | None:
        suffix = source.suffix.lower()
        if suffix == ".doc":
            raise JobError("旧版 .doc 请先另存为 .docx。", "unsupported")
        if suffix not in AUTO_ROUTES:
            raise JobError("请选择 EPUB、PDF、Markdown、TXT 或 Word 文件。", "unsupported")
        route = "R4T" if formula_edition else AUTO_ROUTES[suffix]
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
