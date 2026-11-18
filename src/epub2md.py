"""epub2md：离线 EPUB → Markdown 转换核心。

只依赖本地库：EbookLib（解析 EPUB 结构）、beautifulsoup4（解析 XHTML）。
不访问网络。

用法（命令行）：
    python epub2md.py 某本书.epub
    python epub2md.py 某本书.epub -o 输出.md
"""

from __future__ import annotations

import argparse
import logging
import posixpath
import re
import shutil
import sys
import urllib.parse
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from bs4 import BeautifulSoup, NavigableString, Tag
from ebooklib import ITEM_DOCUMENT, epub

logging.getLogger("ebooklib").setLevel(logging.ERROR)

# 进度回调：progress(已完成章节数, 总章节数, 当前章节标题)
ProgressCallback = Callable[[int, int, str], None]

_WS_RE = re.compile(r"\s+")
_ESCAPE_RE = re.compile(r"([\\`*_\[\]<>])")
_CHAPTER_TITLE_RE = re.compile(
    r"^(第[0-9一二三四五六七八九十百零〇]+章|第[0-9一二三四五六七八九十百零〇]+部分"
    r"|附录\s*[A-Za-z0-9]+|Appendix\s+\w+)$"
)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_IMAGE_ONLY_RE = re.compile(r"^!\[[^\]]*\]\(([^)]+)\)$")
_SECTION_NUMBER_RE = re.compile(r"^(?:\d+(?:[.．]\d+)*[.．、\s]|[A-Za-z][.．]\d)")
_BLOCK_TAGS = {
    "address", "article", "aside", "blockquote", "body", "center", "dd", "div",
    "dl", "dt", "figcaption", "figure", "footer", "h1", "h2", "h3", "h4", "h5",
    "h6", "header", "hr", "li", "main", "nav", "ol", "p", "pre", "section",
    "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
}
_INLINE_TAGS = {
    "a", "abbr", "b", "br", "cite", "code", "em", "font", "i", "img", "kbd",
    "mark", "q", "s", "samp", "small", "span", "strike", "strong", "sub", "sup",
    "svg", "tt", "u", "var",
}
_SKIP_TAGS = {"head", "meta", "link", "script", "style", "title"}


@dataclass
class ConvertResult:
    """一次转换的结果摘要。"""

    markdown_path: Path
    image_dir: Path | None
    image_count: int
    chapter_count: int
    footnote_count: int
    title: str
    warnings: list[str] = field(default_factory=list)


@dataclass
class _Token:
    """行内文本片段：合并相同格式后再生成 Markdown。"""

    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False
    href: str | None = None
    raw: bool = False


def _normalize_text(text: str) -> str:
    text = text.replace("\u00a0", " ").replace("\u200b", "").replace("\ufeff", "")
    return _WS_RE.sub(" ", text)


_UNSAFE_PATH_CHARS = set(' ()<>#%"\\')


def _escape(text: str) -> str:
    return _ESCAPE_RE.sub(r"\\\1", text)


def _md_path(path: str) -> str:
    """Markdown 链接里的图片路径：只转义会破坏链接语法的字符，保留中文可读。"""
    return "".join(
        urllib.parse.quote(char) if char in _UNSAFE_PATH_CHARS else char for char in path
    )


def _max_backtick_run(text: str) -> int:
    runs = re.findall(r"`+", text)
    return max((len(r) for r in runs), default=0)


def _merge_tokens(tokens: list[_Token]) -> list[_Token]:
    """把相邻且格式相同的片段合并（calibre 常把一句话拆成逐字 <i>/<b>）。"""
    merged: list[_Token] = []
    for tok in tokens:
        if (
            merged
            and not tok.raw
            and not merged[-1].raw
            and (merged[-1].bold, merged[-1].italic, merged[-1].code, merged[-1].href)
            == (tok.bold, tok.italic, tok.code, tok.href)
        ):
            merged[-1].text += tok.text
        else:
            merged.append(
                _Token(tok.text, tok.bold, tok.italic, tok.code, tok.href, tok.raw)
            )
    return merged


def _render_tokens(tokens: list[_Token], *, styles: bool = True) -> str:
    """把行内片段渲染为 Markdown 文本。"""
    parts: list[str] = []
    for tok in _merge_tokens(tokens):
        text = tok.text
        if tok.raw:
            parts.append(text)
            continue
        lead = text[: len(text) - len(text.lstrip(" "))]
        trail = text[len(text.rstrip(" ")) :]
        core = text.strip(" ")
        if not core:
            parts.append(lead + trail)
            continue
        if tok.code and styles:
            fence = "`" * (_max_backtick_run(core) + 1)
            body = core
            if body.startswith("`") or body.endswith("`"):
                body = " " + body + " "
            out = f"{fence}{body}{fence}"
        else:
            body = _escape(core)
            if styles and tok.bold and tok.italic:
                body = f"***{body}***"
            elif styles and tok.bold:
                body = f"**{body}**"
            elif styles and tok.italic:
                body = f"*{body}*"
            out = body
            if tok.href:
                url = tok.href.replace(" ", "%20").replace("(", "%28").replace(")", "%29")
                out = f"[{out}]({url})"
        parts.append(lead + out + trail)
    return "".join(parts)


def _merge_chapter_headings(blocks: list[str]) -> list[str]:
    """合并“第N章/第N部分/附录X”与紧随其后的标题。

    不少 EPUB 会把“第1章”和“我们要解决的问题”拆成两个独立标题，
    合并后 Markdown 目录结构更清晰（如 “### 第1章 我们要解决的问题”）。
    """
    merged: list[str] = []
    index = 0
    while index < len(blocks):
        current = blocks[index]
        match = _HEADING_RE.match(current)
        if match and _CHAPTER_TITLE_RE.match(match.group(2).strip()):
            level, title = match.group(1), match.group(2).strip()
            look = index + 1
            if look < len(blocks):
                following = _HEADING_RE.match(blocks[look])
                if following and not _SECTION_NUMBER_RE.match(following.group(2).strip()):
                    title = f"{title} {following.group(2).strip()}"
                    look += 1
            merged.append(f"{level} {title}")
            index = look
            continue
        merged.append(current)
        index += 1
    return merged


def _normalize_heading_levels(blocks: list[str], base: int = 2) -> list[str]:
    """统一每章的标题层级：章标题落在 base 级，小节据此相对下移。"""
    levels = []
    for block in blocks:
        match = _HEADING_RE.match(block)
        if match:
            levels.append(len(match.group(1)))
    if not levels:
        return blocks
    delta = base - levels[0]
    if delta == 0:
        return blocks
    normalized: list[str] = []
    for block in blocks:
        match = _HEADING_RE.match(block)
        if match:
            level = min(6, max(1, len(match.group(1)) + delta))
            block = f"{'#' * level} {match.group(2)}"
        normalized.append(block)
    return normalized


class _MediaExtractor:
    """把 EPUB 内部图片释放到 Markdown 同目录的 <文件名>_images/ 中。"""

    def __init__(self, epub_path: Path, out_path: Path, image_dir: Path):
        self._zip = zipfile.ZipFile(epub_path)
        self._out_path = out_path
        self.image_dir = image_dir
        self._rel_dir = image_dir.name
        self._saved: dict[str, str] = {}
        self._used_names: set[str] = set()
        self._names = set(self._zip.namelist())
        self._opf_dir = _read_opf_dir(self._zip)
        self.count = 0
        self.warnings: list[str] = []

    def _resolve(self, chapter_href: str, src: str) -> str | None:
        """把章节内的相对图片地址解析为 EPUB 压缩包内路径。

        EbookLib 返回的章节名已经去掉了 OPF 所在目录，需要补回该前缀。
        """
        src = urllib.parse.unquote(src)
        base = posixpath.join(self._opf_dir, posixpath.dirname(chapter_href))
        candidates = [
            posixpath.normpath(posixpath.join(base, src)),
            posixpath.normpath(posixpath.join(self._opf_dir, src)),
            posixpath.normpath(src),
        ]
        for candidate in candidates:
            candidate = candidate.lstrip("/")
            if candidate in self._names:
                return candidate
        # 兜底：按路径后缀唯一匹配（部分 EPUB 的 href 与实际打包路径大小写/层级不一致）
        normalized = posixpath.normpath(src).lstrip("/")
        matches = [n for n in self._names if n.lower().endswith("/" + normalized.lower())]
        if len(matches) == 1:
            return matches[0]
        return None

    def extract(self, chapter_href: str, src: str) -> str | None:
        if not src:
            return None
        if src.startswith(("data:", "http:", "https:")):
            return None
        target = self._resolve(chapter_href, src)
        if target is None:
            self.warnings.append(f"图片缺失：{src}（来自 {chapter_href}）")
            return None
        if target in self._saved:
            return self._saved[target]
        try:
            data = self._zip.read(target)
        except KeyError:
            self.warnings.append(f"图片缺失：{target}（来自 {chapter_href}）")
            return None
        name = posixpath.basename(target)
        name = re.sub(r'[<>:"/\\|?*]', "_", name) or "image"
        stem, ext = posixpath.splitext(name)
        candidate = name
        n = 2
        while candidate.lower() in self._used_names:
            candidate = f"{stem}_{n}{ext}"
            n += 1
        self._used_names.add(candidate.lower())
        self.image_dir.mkdir(parents=True, exist_ok=True)
        dest = self.image_dir / candidate
        try:
            dest.write_bytes(data)
        except OSError as exc:
            self.warnings.append(f"图片写入失败：{dest}（{exc}）")
            return None
        self.count += 1
        url = _md_path(f"{self._rel_dir}/{candidate}")
        self._saved[target] = url
        return url

    def close(self) -> None:
        self._zip.close()


class _ChapterRenderer:
    """把一个 XHTML 文档渲染成 Markdown。"""

    def __init__(
        self,
        html: str,
        chapter_href: str,
        extractor: _MediaExtractor,
        heading_offset: int = 1,
        footnote_counter: list[int] | None = None,
    ):
        self._extractor = extractor
        self._href = chapter_href
        self._heading_offset = heading_offset
        self._footnote_counter = footnote_counter if footnote_counter is not None else [0]
        self.soup = BeautifulSoup(html, "html.parser")
        self._asides: dict[str, str] = {}
        for aside in self.soup.find_all("aside"):
            text = _normalize_text(aside.get_text(" ", strip=True)).strip()
            if text:
                self._asides[aside.get("id") or f"aside-{len(self._asides)}"] = text
        self._footnote_numbers: dict[str, int] = {}
        self._footnote_defs: list[tuple[int, str]] = []
        self.first_heading = ""

    # ---------- 图片 / 脚注 ----------

    def _image_md(self, img: Tag) -> str | None:
        classes = img.get("class") or []
        if "epub-footnote" in classes or self._is_noteref(img):
            number = self._footnote_number(img)
            return f"[^{number}]"
        src = img.get("src") or ""
        url = self._extractor.extract(self._href, str(src))
        if not url:
            return None
        alt = _normalize_text(str(img.get("alt") or "")).strip().replace("]", "\\]")
        return f"![{alt}]({url})"

    def _is_noteref(self, img: Tag) -> bool:
        anchor = img.find_parent("a")
        href = str(anchor.get("href") or "") if anchor else ""
        return href.startswith("#") or bool(img.get("zy-footnote"))

    def _footnote_number(self, img: Tag) -> int:
        anchor = img.find_parent("a")
        key = str(anchor.get("href") or "").lstrip("#") if anchor else ""
        if key and key in self._footnote_numbers:
            return self._footnote_numbers[key]
        text = (
            self._asides.get(key)
            or str(img.get("zy-footnote") or "")
            or str(img.get("alt") or "")
        )
        text = _normalize_text(text).strip()
        self._footnote_counter[0] += 1
        number = self._footnote_counter[0]
        if key:
            self._footnote_numbers[key] = number
        self._footnote_defs.append((number, text))
        return number

    @property
    def footnote_count(self) -> int:
        return len(self._footnote_defs)

    # ---------- 行内渲染 ----------

    def _inline(self, node: Tag, *, strip_styles: bool = False) -> list[_Token]:
        tokens: list[_Token] = []
        self._collect_nodes(node.children, tokens, False, False, False, None, strip_styles)
        return tokens

    def _inline_tag(self, node: Tag) -> list[_Token]:
        """处理一个行内标签本身（img/br/a/b 等，不是它的子节点）。"""
        tokens: list[_Token] = []
        self._collect_nodes([node], tokens, False, False, False, None, False)
        return tokens

    def _collect_nodes(
        self,
        nodes,
        tokens: list[_Token],
        bold: bool,
        italic: bool,
        code: bool,
        href: str | None,
        strip_styles: bool,
    ) -> None:
        for child in nodes:
            if isinstance(child, NavigableString):
                text = _normalize_text(str(child))
                if text:
                    tokens.append(
                        _Token(
                            text,
                            bold and not strip_styles,
                            italic and not strip_styles,
                            code,
                            href,
                        )
                    )
                continue
            if not isinstance(child, Tag) or child.name in _SKIP_TAGS:
                continue
            name = child.name
            if name in ("b", "strong"):
                self._collect_nodes(child.children, tokens, True, italic, code, href, strip_styles)
            elif name in ("i", "em", "cite", "var"):
                self._collect_nodes(child.children, tokens, bold, True, code, href, strip_styles)
            elif name in ("code", "tt", "kbd", "samp"):
                self._collect_nodes(child.children, tokens, bold, italic, True, href, strip_styles)
            elif name == "a":
                link = str(child.get("href") or "").strip()
                if link.startswith(("#", "javascript:", "mailto:", "tel:")):
                    link = ""
                elif not link.startswith(("http://", "https://", "/", "www.")):
                    link = ""
                self._collect_nodes(
                    child.children, tokens, bold, italic, code, link or None, strip_styles
                )
            elif name == "br":
                tokens.append(_Token("  \n", raw=True))
            elif name == "img":
                md = self._image_md(child)
                if md:
                    tokens.append(_Token(md, raw=True))
            elif name == "svg":
                md = self._svg_md(child)
                if md:
                    tokens.append(_Token(md, raw=True))
            elif name in ("sup", "sub", "small", "span", "font", "u", "s", "strike",
                          "mark", "abbr", "q"):
                self._collect_nodes(child.children, tokens, bold, italic, code, href, strip_styles)
            else:
                # 未知行内标签：透明处理
                self._collect_nodes(child.children, tokens, bold, italic, code, href, strip_styles)

    def _svg_md(self, svg: Tag) -> str | None:
        image = svg.find("image")
        if image is None:
            return None
        src = image.get("xlink:href") or image.get("href") or ""
        url = self._extractor.extract(self._href, str(src))
        return f"![]({url})" if url else None

    # ---------- 块级渲染 ----------

    def render(self) -> str:
        body = self.soup.body or self.soup
        blocks = self._blocks(body)
        blocks = _merge_chapter_headings(blocks)
        blocks = _normalize_heading_levels(blocks)
        markdown = "\n\n".join(blocks).strip()
        if self._footnote_defs:
            defs = [
                f"[^{number}]: {_escape(text) if text else ''}"
                for number, text in self._footnote_defs
            ]
            markdown = markdown + "\n\n" + "\n".join(defs)
        return markdown

    def _blocks(self, node: Tag) -> list[str]:
        blocks: list[str] = []
        buffer: list[_Token] = []

        def flush() -> None:
            if not buffer:
                return
            md = _render_tokens(buffer).strip()
            buffer.clear()
            if md:
                blocks.append(md)

        for child in node.children:
            if isinstance(child, NavigableString):
                text = _normalize_text(str(child))
                if text.strip():
                    buffer.append(_Token(text))
                continue
            if not isinstance(child, Tag) or child.name in _SKIP_TAGS:
                continue
            name = child.name
            if name in _INLINE_TAGS:
                buffer.extend(self._inline_tag(child))
                continue
            flush()
            if re.fullmatch(r"h[1-6]", name):
                md = self._heading(child, int(name[1]))
                if md:
                    blocks.append(md)
            elif name == "p":
                md = _render_tokens(self._inline(child)).strip()
                if md:
                    blocks.append(md)
            elif name in ("ul", "ol"):
                md = self._list(child)
                if md:
                    blocks.append(md)
            elif name == "pre":
                blocks.append(self._pre(child))
            elif name == "blockquote":
                inner = self._blocks(child)
                if inner:
                    quoted = "\n".join(
                        "> " + line if line.strip() else ">" for line in "\n\n".join(inner).splitlines()
                    )
                    blocks.append(quoted)
            elif name == "aside":
                continue  # 脚注内容已由 _asides 收集
            elif name == "hr":
                blocks.append("---")
            elif name == "table":
                md = self._table(child)
                if md:
                    blocks.append(md)
            elif name == "figcaption":
                md = _render_tokens(self._inline(child)).strip()
                if md:
                    blocks.append(f"*{md}*")
            elif name == "figure":
                blocks.extend(self._blocks(child))
            elif name == "img":
                md = self._image_md(child)
                if md:
                    blocks.append(md)
            elif name == "svg":
                md = self._svg_md(child)
                if md:
                    blocks.append(md)
            else:
                if any(
                    isinstance(c, Tag) and c.name in _BLOCK_TAGS for c in child.children
                ):
                    blocks.extend(self._blocks(child))
                else:
                    buffer.extend(self._inline(child))
        flush()
        return blocks

    def _heading(self, node: Tag, level: int) -> str:
        text = _render_tokens(self._inline(node, strip_styles=True)).strip()
        if not text or re.fullmatch(r"\d{1,4}", text):  # 过滤原书里被误标成标题的页码
            return ""
        text = _WS_RE.sub(" ", text)
        if not self.first_heading and level <= 2:
            self.first_heading = text
        return f"{'#' * min(6, level + self._heading_offset)} {text}"

    def _list(self, node: Tag, depth: int = 0) -> str:
        ordered = node.name == "ol"
        lines: list[str] = []
        index = 1
        for item in node.find_all("li", recursive=False):
            tokens: list[_Token] = []
            nested_lists: list[Tag] = []
            extra_blocks: list[str] = []
            for child in item.children:
                if isinstance(child, NavigableString):
                    text = _normalize_text(str(child))
                    if text.strip():
                        tokens.append(_Token(text))
                elif isinstance(child, Tag):
                    if child.name in ("ul", "ol"):
                        nested_lists.append(child)
                    elif child.name == "p":
                        tokens.extend(self._inline(child))
                    elif child.name in _INLINE_TAGS:
                        tokens.extend(self._inline_tag(child))
                    elif child.name in _BLOCK_TAGS:
                        extra_blocks.extend(self._blocks(child))
                    else:
                        tokens.extend(self._inline(child))
            text = _render_tokens(tokens).strip()
            marker = f"{index}. " if ordered else "- "
            lines.append(f"{'    ' * depth}{marker}{text}".rstrip())
            index += 1
            for sub in nested_lists:
                lines.append(self._list(sub, depth + 1))
            for block in extra_blocks:
                lines.extend(f"{'    ' * (depth + 1)}{line}" for line in block.splitlines())
        return "\n".join(lines)

    def _pre(self, node: Tag) -> str:
        code_el = node.find("code")
        classes = " ".join((node.get("class") or []))
        if code_el is not None:
            classes += " " + " ".join(code_el.get("class") or [])
        match = re.search(r"(?:language|lang)-([\w+#.-]+)", classes)
        lang = match.group(1) if match else ""
        text = (code_el or node).get_text().strip("\n")
        fence = "`" * max(3, _max_backtick_run(text) + 1)
        return f"{fence}{lang}\n{text}\n{fence}"

    def _table(self, node: Tag) -> str:
        rows: list[list[str]] = []
        for tr in node.find_all("tr"):
            cells = tr.find_all(["th", "td"], recursive=False)
            if not cells:
                continue
            rows.append(
                [
                    _render_tokens(self._inline(cell)).replace("|", "\\|").replace("\n", " ").strip()
                    for cell in cells
                ]
            )
        if not rows:
            return ""
        width = max(len(row) for row in rows)
        rows = [row + [""] * (width - len(row)) for row in rows]
        header, body = rows[0], rows[1:]
        lines = [
            "| " + " | ".join(header) + " |",
            "| " + " | ".join(["---"] * width) + " |",
        ]
        lines += ["| " + " | ".join(row) + " |" for row in body]
        return "\n".join(lines)


def _first_meta(book: epub.EpubBook, name: str) -> str:
    values = book.get_metadata("DC", name)
    if not values:
        return ""
    value = values[0][0]
    return _normalize_text(str(value)).strip()


def _read_opf_dir(zf: zipfile.ZipFile) -> str:
    """从 META-INF/container.xml 读取 OPF 文件所在目录。"""
    try:
        data = zf.read("META-INF/container.xml").decode("utf-8", errors="replace")
    except KeyError:
        return ""
    match = re.search(r"""full-path\s*=\s*(["'])(.*?)\1""", data)
    if not match:
        return ""
    return posixpath.dirname(match.group(2))


def _cleanup_old_images(image_dir: Path, out_dir: Path) -> None:
    """删除上一次转换生成的图片目录（仅限本目录下、命名符合约定的目录）。"""
    try:
        if (
            image_dir.exists()
            and image_dir.is_dir()
            and image_dir.resolve().parent == out_dir.resolve()
            and image_dir.name.endswith("_images")
        ):
            shutil.rmtree(image_dir)
    except OSError:
        pass  # 清理失败不影响转换（旧图片会被同名覆盖）


def convert(
    epub_path: str | Path,
    out_path: str | Path | None = None,
    progress: ProgressCallback | None = None,
) -> ConvertResult:
    """把 EPUB 转换为 Markdown；默认输出到 EPUB 同目录的同名 .md 文件。"""
    epub_path = Path(epub_path)
    if not epub_path.is_file():
        raise FileNotFoundError(f"找不到文件：{epub_path}")
    if epub_path.suffix.lower() != ".epub":
        raise ValueError(f"不是 .epub 文件：{epub_path.name}")

    out_path = Path(out_path) if out_path is not None else epub_path.with_suffix(".md")
    out_dir = out_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    try:
        book = epub.read_epub(str(epub_path))
    except Exception as exc:  # noqa: BLE001 - 统一转成用户可读的错误
        raise ValueError(f"无法解析 EPUB 文件：{exc}") from exc

    title = _first_meta(book, "title") or epub_path.stem
    creator = _first_meta(book, "creator")
    publisher = _first_meta(book, "publisher")

    documents = []
    for idref, _linear in book.spine:
        item = book.get_item_with_id(idref)
        if item is not None and item.get_type() == ITEM_DOCUMENT:
            documents.append(item)
    if not documents:
        documents = list(book.get_items_of_type(ITEM_DOCUMENT))
    if not documents:
        raise ValueError("EPUB 中没有找到可转换的正文内容")

    image_dir = out_dir / f"{out_path.stem}_images"
    _cleanup_old_images(image_dir, out_dir)
    extractor = _MediaExtractor(epub_path, out_path, image_dir)
    warnings: list[str] = []
    footnote_counter = [0]  # 脚注编号在整篇文档内连续，避免各章都从 [^1] 重新开始
    chapter_count = 0
    parts: list[str] = []
    emitted_cover_images: set[str] = set()

    front = [f"# {title}"]
    meta_lines = []
    if creator:
        meta_lines.append(f"> 作者：{creator}  ")
    if publisher:
        meta_lines.append(f"> 出版社：{publisher}  ")
    meta_lines.append(f"> 源文件：{epub_path.name}  ")
    parts.append("\n\n".join(front + ["\n".join(meta_lines)]))

    try:
        for index, item in enumerate(documents):
            try:
                html = item.get_content().decode("utf-8", errors="replace")
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"章节读取失败：{item.get_name()}（{exc}）")
                continue
            renderer = _ChapterRenderer(
                html,
                item.get_name(),
                extractor,
                footnote_counter=footnote_counter,
            )
            try:
                markdown = renderer.render()
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"章节转换失败：{item.get_name()}（{exc}）")
                continue
            if progress:
                progress(index + 1, len(documents), renderer.first_heading or item.get_name())
            if markdown.strip():
                if parts and markdown == parts[-1]:
                    continue  # 封面页等完全重复的章节只保留一份
                image_only = _IMAGE_ONLY_RE.match(markdown.strip())
                if image_only:
                    # 只有一张封面图的章节（titlepage / cover.xhtml）只保留第一次
                    url = image_only.group(1)
                    if url in emitted_cover_images:
                        continue
                    emitted_cover_images.add(url)
                parts.append(markdown)
                chapter_count += 1
    finally:
        extractor.close()

    warnings.extend(extractor.warnings)
    text = "\n\n".join(parts).rstrip() + "\n"
    out_path.write_text(text, encoding="utf-8")

    return ConvertResult(
        markdown_path=out_path,
        image_dir=image_dir if extractor.count else None,
        image_count=extractor.count,
        chapter_count=chapter_count,
        footnote_count=footnote_counter[0],
        title=title,
        warnings=warnings,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把 EPUB 离线转换为 Markdown")
    parser.add_argument("epub", help="输入的 .epub 文件")
    parser.add_argument("-o", "--output", help="输出的 .md 路径（默认与 EPUB 同目录同名）")
    args = parser.parse_args(argv)

    def on_progress(done: int, total: int, title: str) -> None:
        print(f"\r[{done}/{total}] {title[:60]}", end="", flush=True)

    result = convert(args.epub, args.output, progress=on_progress)
    print()
    print(f"完成：{result.markdown_path}")
    print(
        f"章节 {result.chapter_count} 个，图片 {result.image_count} 张，"
        f"脚注 {result.footnote_count} 条"
    )
    for warning in result.warnings:
        print(f"警告：{warning}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
