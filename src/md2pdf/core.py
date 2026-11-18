"""Markdown -> PDF 转换核心。

只负责三件事：检测外部工具链（pandoc / XeLaTeX）、拼装 pandoc 命令行、
调用子进程并给出可读的错误信息。不依赖任何第三方 Python 包。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "MD2PDF"
__version__ = "1.1.0"

#: 中文文档默认使用 ctexart（自带中文排版设置与页眉），
#: 若本机 TeX 发行版缺少 ctex 宏包，用户可在“高级参数”里改为 article。
DOCUMENT_CLASS = "ctexart"
PDF_ENGINE = "xelatex"
DEFAULT_TIMEOUT = 180

PAPER_SIZES = {
    "A4": "a4paper",
    "A3": "a3paper",
    "B5": "b5paper",
    "Letter": "letterpaper",
}
DEFAULT_PAPER = "A4"
DEFAULT_MARGIN_MM = 20

#: 随程序分发的 pandoc 辅助资源（探测结论见 probe/PIPELINE_NOTES.md）：
#: - table-widths.lua：按内容重算 pipe table 列宽，避免窄列/右溢；
#: - url-cjk.lua：把含中文的自动链接还原为纯文本，避免 \url 内 CJK 缺字形；
#: - code-break.tex：让代码块超长行折行（fvextra）。
RESOURCE_FILES = {
    "table_widths": "table-widths.lua",
    "url_cjk": "url-cjk.lua",
    "code_break": "code-break.tex",
}


def resource_root() -> Path:
    """资源目录：源码运行用包内目录，PyInstaller 打包后用解包目录。"""
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        return Path(bundle) / "resources"
    return Path(__file__).resolve().parent / "resources"


def resource_path(name: str) -> Path | None:
    """返回资源文件的绝对路径；缺失时返回 None（降级为默认排版）。"""
    path = resource_root() / RESOURCE_FILES[name]
    return path if path.is_file() else None

#: (界面显示名, XeLaTeX 字体名)
CJK_FONTS = [
    ("微软雅黑", "Microsoft YaHei"),
    ("宋体", "SimSun"),
    ("黑体", "SimHei"),
    ("等线", "DengXian"),
    ("楷体", "KaiTi"),
    ("仿宋", "FangSong"),
]
LATIN_FONTS = ["Times New Roman", "Arial", "Calibri", "Cambria", "Georgia"]
FONT_SIZES = [10, 11, 12]

MARKDOWN_PATTERNS = ("*.md", "*.markdown", "*.mkd", "*.mdown", "*.txt")

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


class ToolchainError(Exception):
    """外部工具缺失或不可用。"""


class ConversionError(Exception):
    """转换失败（pandoc/LaTeX 报错、超时、编码问题等）。"""


@dataclass(frozen=True)
class ConvertOptions:
    """一次转换的可调参数。"""

    paper: str = DEFAULT_PAPER
    margin_mm: int = DEFAULT_MARGIN_MM
    cjk_font: str = "Microsoft YaHei"
    latin_font: str = "Times New Roman"
    font_size: int = 11
    toc: bool = False
    toc_depth: int = 2
    numbering: bool = False
    extra_args: tuple[str, ...] = ()

    def geometry(self) -> str:
        paper = PAPER_SIZES.get(self.paper, PAPER_SIZES[DEFAULT_PAPER])
        return f"{paper},margin={self.margin_mm}mm"


@dataclass
class Toolchain:
    pandoc: Path | None = None
    xelatex: Path | None = None
    pandoc_version: str = ""
    xelatex_version: str = ""

    @property
    def ready(self) -> bool:
        return self.pandoc is not None and self.xelatex is not None

    def describe(self) -> str:
        if self.ready:
            return (
                f"pandoc {self.pandoc_version or '?'} · "
                f"XeLaTeX {self.xelatex_version or '?'}"
            )
        missing = []
        if self.pandoc is None:
            missing.append("pandoc")
        if self.xelatex is None:
            missing.append("XeLaTeX (xelatex)")
        return "未检测到 " + "、".join(missing)

    def missing_hint(self) -> str:
        lines = []
        if self.pandoc is None:
            lines.append("• 未找到 pandoc：请安装 pandoc 并确保 pandoc.exe 在 PATH 中。")
        if self.xelatex is None:
            lines.append(
                "• 未找到 xelatex：请安装 TeX Live（含 ctex 宏包）或 MiKTeX，"
                "并确保 xelatex.exe 在 PATH 中。"
            )
        lines.append("")
        lines.append("安装后可在“工具 → 设置”里手动指定 pandoc.exe / xelatex.exe 的路径。")
        return "\n".join(lines)


@dataclass
class ConversionResult:
    source: Path
    output: Path
    elapsed: float
    stderr: str = ""
    stdout: str = ""
    warnings: tuple[str, ...] = ()

    @property
    def pages_hint(self) -> str:
        return f"{self.elapsed:.1f}s"


# ---------------------------------------------------------------------------
# 工具链检测
# ---------------------------------------------------------------------------

def _which(name: str) -> Path | None:
    found = shutil.which(name)
    return Path(found) if found else None


def _program_files_roots() -> list[Path]:
    roots: list[Path] = []
    for env_name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        value = os.environ.get(env_name)
        if value:
            roots.append(Path(value))
    return roots


def _pandoc_candidates() -> list[Path]:
    candidates: list[Path] = []
    for root in _program_files_roots():
        candidates.append(root / "Pandoc" / "pandoc.exe")
        candidates.append(root / "Programs" / "Pandoc" / "pandoc.exe")
    candidates.append(Path.home() / "AppData" / "Local" / "Pandoc" / "pandoc.exe")
    return candidates


def _xelatex_candidates() -> list[Path]:
    candidates: list[Path] = []
    for root in _program_files_roots():
        candidates.append(root / "MiKTeX" / "miktex" / "bin" / "x64" / "xelatex.exe")
        candidates.append(root / "Programs" / "MiKTeX" / "miktex" / "bin" / "x64" / "xelatex.exe")
    for drive in ("C:", "D:", "E:", "F:"):
        for base in (Path(f"{drive}\\texlive"), Path(f"{drive}\\TeXLive")):
            try:
                for version_dir in base.glob("*"):
                    candidates.append(version_dir / "bin" / "windows" / "xelatex.exe")
            except OSError:
                continue
    return candidates


def _find_program(name: str, override: str | None, candidates: list[Path]) -> Path | None:
    if override:
        path = Path(override).expanduser()
        if path.is_file():
            return path
    found = _which(name)
    if found:
        return found
    for path in candidates:
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    return None


def _version_line(program: Path, args: tuple[str, ...] = ("--version",)) -> str:
    try:
        proc = subprocess.run(
            [str(program), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=_NO_WINDOW,
        )
        for line in (proc.stdout or "").splitlines():
            line = line.strip()
            if line:
                return line
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def _pandoc_version(program: Path) -> str:
    line = _version_line(program)
    match = re.search(r"(\d+\.\d+(?:\.\d+)?)", line)
    return match.group(1) if match else line


def _xelatex_version(program: Path) -> str:
    line = _version_line(program)
    match = re.search(r"\(TeX Live (\d{4})\)", line)
    return f"TeX Live {match.group(1)}" if match else line


def detect_toolchain(
    pandoc_path: str | None = None,
    xelatex_path: str | None = None,
) -> Toolchain:
    """检测 pandoc 与 xelatex；显式路径优先，其次 PATH，最后常见安装目录。"""
    pandoc = _find_program("pandoc", pandoc_path, _pandoc_candidates())
    xelatex = _find_program("xelatex", xelatex_path, _xelatex_candidates())
    return Toolchain(
        pandoc=pandoc,
        xelatex=xelatex,
        pandoc_version=_pandoc_version(pandoc) if pandoc else "",
        xelatex_version=_xelatex_version(xelatex) if xelatex else "",
    )


# ---------------------------------------------------------------------------
# 命令行构建与转换
# ---------------------------------------------------------------------------

def build_command(
    source: Path,
    output: Path,
    options: ConvertOptions,
    pandoc: str = "pandoc",
) -> list[str]:
    """拼装 pandoc 命令行（不含环境变量）。"""
    cmd: list[str] = [
        pandoc,
        str(source),
        "-o", str(output),
        f"--pdf-engine={PDF_ENGINE}",
        "--standalone",
        # 裸 URL 自动链接后 XeLaTeX 才能在任意位置断行（pandoc 模板已自带 xurl）
        "-f", "json" if source.name.endswith(".formatdesk.json") else "markdown+autolink_bare_uris",
        f"--resource-path={source.parent}",
        "-V", f"documentclass={DOCUMENT_CLASS}",
        "-V", f"geometry:{options.geometry()}",
        "-V", f"CJKmainfont={options.cjk_font}",
        "-V", f"mainfont={options.latin_font}",
        "-V", "monofont=Consolas",
        "-V", f"fontsize={options.font_size}pt",
        "-V", "colorlinks=true",
    ]
    table_widths = resource_path("table_widths")
    if table_widths:
        cmd.append(f"--lua-filter={table_widths}")
    url_cjk = resource_path("url_cjk")
    if url_cjk:
        cmd.append(f"--lua-filter={url_cjk}")
    code_break = resource_path("code_break")
    if code_break:
        cmd += ["-H", str(code_break)]
    if options.toc:
        cmd += ["--toc", f"--toc-depth={options.toc_depth}", "-V", "toc-title=目录"]
    if options.numbering:
        cmd.append("-N")
    extra = [str(arg) for arg in options.extra_args if str(arg).strip()]
    if extra:
        cmd += extra
    return cmd


def _build_env(toolchain: Toolchain) -> dict[str, str]:
    env = os.environ.copy()
    prepend: list[str] = []
    for program in (toolchain.pandoc, toolchain.xelatex):
        if program is not None:
            prepend.append(str(program.parent))
    if prepend:
        env["PATH"] = os.pathsep.join(prepend + [env.get("PATH", "")])
    # 避免中文路径/编码问题：让 pandoc 使用 UTF-8 输出
    env.setdefault("PYTHONUTF8", "1")
    return env


def _decode(raw: bytes | None) -> str:
    if not raw:
        return ""
    for encoding in ("utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _tail(text: str, limit: int = 4000) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return "…（前略）\n" + text[-limit:]


def _friendly_failure(stderr: str, source: Path, returncode: int = 0) -> str:
    """把 LaTeX/pandoc 的原始错误翻译成用户能看懂的话。"""
    plain = stderr or ""
    if returncode == 92 or "UTF-8 decoding error" in plain or "must be a UTF-8 encoded text" in plain:
        return (
            "Markdown 文件不是 UTF-8 编码，pandoc 无法读取。\n"
            "请用编辑器（记事本/VS Code）另存为 UTF-8 后重试。"
        )
    match = re.search(r'The font "([^"]+)" cannot be found', plain)
    if match:
        return (
            f"字体 “{match.group(1)}” 未安装或字体名不正确。\n"
            "请在界面中改用“微软雅黑 / 宋体”等本机已安装的字体，"
            "或安装对应字体后重试。"
        )
    if re.search(r"File\s+.[cC]texart\.cls.\s+not found", plain):
        return (
            "LaTeX 宏包 ctex 未安装，无法使用 ctexart 文档类。\n"
            "请安装 TeX Live 的 ctex 宏包（TeX Live 默认已包含），"
            "或在“高级参数”里追加 -V documentclass=article 重试。"
        )
    if "permission denied" in plain.lower():
        return "无法写入 PDF：目标文件正被其他程序（如 PDF 阅读器）打开，请关闭后重试。"
    if "does not exist" in plain.lower():
        return "路径不存在：请检查输入文件与输出目录是否有效。"
    if "! Package inputenc Error" in plain or "Unicode character" in plain:
        return "文档中含有 LaTeX 无法处理的字符。请检查是否混入了无法识别的特殊符号。"
    if plain.strip().endswith("Error producing PDF.") and len(plain.strip()) < 300:
        return "转换失败：文件内容为空或包含无法排版的内容；详情见日志。"
    if "driver return code" in plain.lower():
        return "XeLaTeX 的 PDF 输出失败。请检查图片能否正常打开，以及输出目录是否可写。"
    if "Running xelatex failed" in plain or "xelatex" in plain.lower() and "error" in plain.lower():
        return "LaTeX 排版失败，请查看下方日志中的最后几行错误信息。"
    return "pandoc 转换失败，请查看下方日志中的错误信息。"


_WARNING_RE = re.compile(r"\[WARNING\]\s*(.+)")


def _friendly_warn(text: str) -> str:
    """把 pandoc 的英文警告转成简短中文提示。"""
    match = re.search(r"Could not fetch resource '([^']+)'", text)
    if match:
        return f"图片未找到：{match.group(1)}（已用占位文字代替），请检查图片路径。"
    match = re.search(r"Missing character: There is no (.+?) \(U\+([0-9A-Fa-f]+)\) in font ([^\s]+)", text)
    if match:
        return (
            f"字体缺少字符 “{match.group(1)}”（U+{match.group(2)}），PDF 中会显示为方框；"
            "建议更换字体或删除该字符。"
        )
    return text


def extract_warnings(stderr: str) -> list[str]:
    """从 pandoc stderr 提取去重后的警告（缺图、缺字形等）。"""
    seen: set[str] = set()
    out: list[str] = []
    for line in (stderr or "").splitlines():
        match = _WARNING_RE.search(line)
        if not match:
            continue
        text = _friendly_warn(match.group(1).strip())
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def read_text_checked(source: Path) -> str:
    """读取并检查 Markdown 是否为 UTF-8 文本。"""
    if not source.is_file():
        raise ConversionError(f"文件不存在：{source}")
    try:
        raw = source.read_bytes()
    except OSError as exc:
        raise ConversionError(f"无法读取文件：{exc}") from exc
    if not raw:
        return ""
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ConversionError(
            f"文件不是 UTF-8 编码（{source.name}），请先另存为 UTF-8 后重试。"
        ) from exc


def default_output(source: Path, output_dir: Path | None = None) -> Path:
    directory = output_dir if output_dir is not None else source.parent
    return directory / (source.stem + ".pdf")


def convert(
    source: str | Path,
    output: str | Path | None = None,
    options: ConvertOptions | None = None,
    toolchain: Toolchain | None = None,
    timeout: int = DEFAULT_TIMEOUT,
    progress=None,
) -> ConversionResult:
    """把单个 Markdown 文件转换成 PDF。

    ``output`` 为空时输出到源文件同目录同名 .pdf；``progress`` 是可选的
    ``callable(str)``，用于向调用方报告阶段信息。
    """
    source = Path(source)
    options = options or ConvertOptions()
    toolchain = toolchain or detect_toolchain()
    if toolchain.pandoc is None or toolchain.xelatex is None:
        raise ToolchainError(toolchain.missing_hint())

    text = read_text_checked(source)
    if not text.strip():
        raise ConversionError(f"文件内容为空：{source.name}")

    output = Path(output) if output is not None else default_output(source)
    if output.suffix.lower() != ".pdf":
        output = output.with_suffix(".pdf")
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ConversionError(f"无法创建输出目录：{exc}") from exc

    cmd = build_command(source, output, options, pandoc=str(toolchain.pandoc))
    env = _build_env(toolchain)
    if callable(progress):
        progress(f"调用 pandoc：{source.name} → {output.name}")

    started = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
            env=env,
            creationflags=_NO_WINDOW,
        )
    except FileNotFoundError as exc:
        raise ToolchainError("无法运行 pandoc，请检查程序路径是否有效。") from exc
    except subprocess.TimeoutExpired as exc:
        raise ConversionError(
            f"转换超时（超过 {timeout} 秒）。文档可能过大或 LaTeX 卡住，"
            "可尝试减小字号/边距或拆分文档。"
        ) from exc
    elapsed = time.perf_counter() - started

    stdout = _decode(proc.stdout)
    stderr = _decode(proc.stderr)
    if proc.returncode != 0:
        friendly = _friendly_failure(stderr, source, proc.returncode)
        raise ConversionError(f"{friendly}\n\n{_tail(stderr)}")
    warnings = tuple(extract_warnings(stderr))
    if not output.is_file() or output.stat().st_size == 0:
        raise ConversionError(
            "pandoc 返回成功，但没有生成 PDF 文件。\n\n" + _tail(stderr or stdout)
        )
    if callable(progress):
        progress(f"已生成：{output.name}（{elapsed:.1f}s，{output.stat().st_size / 1024:.0f} KB）")
    return ConversionResult(
        source=source,
        output=output,
        elapsed=elapsed,
        stderr=stderr,
        stdout=stdout,
        warnings=warnings,
    )
