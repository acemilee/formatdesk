"""One task per child process, with file-based progress and a terminal receipt."""

import json
import io
import os
import re
import subprocess
import sys
import tempfile
import time
from contextlib import redirect_stderr
from pathlib import Path
from typing import Callable

from formatdesk.resources import check_epub, local_path, prepare_docx, prepare_markdown, resolved_executable
from formatdesk.tasks import JobError, JobRequest, JobResult, ResolvedTools, page_range_suffix


Progress = Callable[[str, int | None], None]


def run_job(request: JobRequest, tools: ResolvedTools, emit: Progress,
            log: Callable[[str], None] = lambda _: None) -> JobResult:
    source = local_path(request.source)
    if request.route == "R1":
        import epub2md

        warnings = check_epub(source)
        target = request.stage_dir / "result" / (request.source.stem + ".md")

        def chapter(done, total, title):
            emit(f"提取章节 · {title}", int(100 * done / total) if total else None)

        emit("读取电子书", None)
        try:
            result = epub2md.convert(source, target, chapter)
        except (ValueError, OSError) as exc:
            raise JobError(str(exc), "input") from exc
        return JobResult(result.markdown_path, tuple(warnings + result.warnings))
    if request.route == "R2":
        from md2pdf import core

        pandoc = resolved_executable(tools.pandoc, "Pandoc")
        xelatex = resolved_executable(tools.xelatex, "XeLaTeX")
        emit("检查 Markdown 资源", None)
        work = request.stage_dir / "work"
        try:
            sanitized, warnings = prepare_markdown(source, pandoc, work)
            result = core.convert(
                sanitized,
                request.stage_dir / "result" / (request.source.stem + ".pdf"),
                options=core.ConvertOptions(toc=request.toc),
                toolchain=core.Toolchain(pandoc=pandoc, xelatex=xelatex),
                progress=lambda message: emit(message, None),
            )
        except (core.ToolchainError, core.ConversionError) as exc:
            raise JobError(str(exc), "engine") from exc
        return JobResult(result.output, tuple(warnings) + result.warnings)
    if request.route == "R3":
        from epub2pdf import cli

        edge = resolved_executable(tools.edge, "Microsoft Edge")
        warnings = check_epub(source)
        report = io.StringIO()
        target = request.stage_dir / "result" / (request.source.stem + ".pdf")
        stages = {"parsing": "读取 EPUB", "normalizing": "准备文档版式",
                  "rendering": "生成页面与目录", "done": "检查 PDF 产物"}
        previous = os.environ.get("FORMATDESK_EDGE")
        os.environ["FORMATDESK_EDGE"] = str(edge)
        try:
            with redirect_stderr(report):
                actual = cli.convert(
                    str(source), str(target), temp_dir=str(request.stage_dir / "work"),
                    quiet=True, page_size="A4" if request.page_size == "a4" else "auto",
                    progress_cb=lambda phase, _: emit(stages.get(phase, phase), None),
                )
        except (RuntimeError, OSError) as exc:
            raise JobError(f"无法生成 EPUB 的 PDF。请检查电子书和 Edge。{exc}") from exc
        finally:
            if previous is None:
                os.environ.pop("FORMATDESK_EDGE", None)
            else:
                os.environ["FORMATDESK_EDGE"] = previous
        warnings.extend(report.getvalue().splitlines())
        return JobResult(Path(actual), tuple(dict.fromkeys(warnings)))
    if request.route == "R5":
        pandoc = resolved_executable(tools.pandoc, "Pandoc")
        emit("读取 Word 文档", None)
        source, warnings = prepare_docx(source, request.stage_dir / "work")
        destination = request.stage_dir / "result"
        target = destination / (request.source.stem + ".md")
        try:
            proc = subprocess.run(
                [str(pandoc), "--from=docx", "--to=markdown",
                 "--extract-media=images", "-o", str(target), str(source)],
                cwd=destination, capture_output=True, timeout=120,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as exc:
            raise JobError("Pandoc 转换超时。请检查 Word 文档后重试。", "timeout") from exc
        if proc.returncode:
            raise JobError("Pandoc 无法转换此 Word 文档。请尝试在 Word 中重新另存为 .docx。\n"
                           + proc.stderr.decode("utf-8", errors="replace").strip(), "input")
        text = target.read_text(encoding="utf-8")
        formatted = re.sub(
            r"(?m)(!\[[^\n]*?\]\(<?)(images\\[^)\n>]+)",
            lambda match: match[1] + match[2].replace("\\", "/").replace(" ", "%20"), text,
        )
        if formatted != text:
            target.write_text(formatted, encoding="utf-8")
        warnings.extend(line for line in proc.stderr.decode("utf-8", errors="replace").splitlines() if line.strip())
        return JobResult(target, tuple(warnings))
    if request.route == "R4" and request.ocr_mode == "精修":
        from formatdesk.refine import convert as refine_convert

        target = request.stage_dir / "result" / (
            request.source.stem + page_range_suffix(request.page_range) + ".md")
        from formatdesk.tasks import find_ocr_workspace

        workspace = tools.ocr_workspace or find_ocr_workspace()
        warnings = refine_convert(source, target, workspace, emit, request.page_range, log)
        return JobResult(target, warnings)
    if request.route == "R4":
        from formatdesk.pdf_markdown import pdf_to_markdown

        target = request.stage_dir / "result" / (request.source.stem + page_range_suffix(request.page_range) + ".md")
        return JobResult(target, pdf_to_markdown(source, target, tools.ocr_model_dir, emit,
                                                 page_range=request.page_range))
    raise JobError("当前转换路线尚未接入。", "unsupported")


def _request_from_raw(raw: dict, stage: Path) -> JobRequest:
    page_range = raw.get("page_range")
    if page_range:
        page_range = tuple(tuple(pair) for pair in page_range)
    return JobRequest(Path(raw["source"]), raw["route"], stage, raw["toc"], raw["page_size"],
                      page_range, raw.get("ocr_mode", "速读"))


def worker_main(stage: Path) -> int:
    stage = stage.resolve(strict=True)
    receipt = stage / "receipt.json"
    events = stage / "events.jsonl"
    temp = stage / "work"
    os.chdir(temp)
    os.environ.update({"TEMP": str(temp), "TMP": str(temp)})
    tempfile.tempdir = str(temp)

    def emit(label, progress):
        with events.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"label": label, "progress": progress}, ensure_ascii=False) + "\n")

    def log(text):
        with events.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"kind": "log", "text": text}, ensure_ascii=False) + "\n")

    try:
        # The parent opens this gate only after the worker is attached to its job object.
        deadline = time.monotonic() + 15
        while not (stage / "start").is_file():
            if time.monotonic() >= deadline:
                raise JobError("转换进程未能进入受控状态。", "process")
            time.sleep(.025)

        if getattr(sys, "frozen", False):
            import ctypes

            if not ctypes.windll.kernel32.SetDllDirectoryW(None):
                raise JobError("无法恢复外部工具的 DLL 搜索路径。", "process")
            bundle = Path(sys._MEIPASS)
            os.environ["PATH"] = os.pathsep.join(
                entry for entry in os.environ.get("PATH", "").split(os.pathsep)
                if entry and not Path(entry).is_relative_to(bundle)
            )
        raw = json.loads((stage / "request.json").read_text(encoding="utf-8"))
        request = _request_from_raw(raw, stage)
        tools = ResolvedTools(**{k: Path(v) if v else None for k, v in raw["tools"].items()})
        result = run_job(request, tools, emit, log)
        payload = {"main": str(result.staged_main), "warnings": list(result.warnings)}
        status = 0
    except JobError as exc:
        payload = {"error": str(exc), "kind": exc.kind, "page": exc.page}
        status = 1
    except Exception as exc:
        # The windowed worker has no terminal. Preserve the traceback in its task log.
        import traceback

        (stage / "diagnostic.log").write_text(traceback.format_exc(), encoding="utf-8")
        payload = {"error": f"转换失败。请检查输入文件和工具配置。{exc}", "kind": "engine"}
        status = 1
    receipt.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return status
