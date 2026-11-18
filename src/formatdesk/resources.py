"""Document references allowed inside the conversion boundary."""

import ctypes
import base64
import mimetypes
import json
import os
import posixpath
import re
import shutil
import subprocess
from pathlib import Path, PureWindowsPath
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile, ZipFile

from lxml import html

from formatdesk.tasks import JobError


MATH_COMMAND = re.compile(r"\\([A-Za-z]+|.)", re.DOTALL)
SAFE_MATH_COMMANDS = set("""
alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu
nu xi pi varpi rho varrho sigma varsigma tau upsilon phi varphi chi psi omega
Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega
frac dfrac tfrac sqrt binom sum prod coprod int iint iiint oint lim liminf limsup
sin cos tan cot sec csc sinh cosh tanh log ln exp min max inf sup gcd det ker
times cdot div pm mp ast star circ bullet cap cup setminus in notin subset subseteq
supset supseteq emptyset varnothing le leq ge geq ne neq approx equiv sim simeq propto
infty partial nabla forall exists neg land lor to mapsto leftarrow rightarrow leftrightarrow
Rightarrow Leftarrow Leftrightarrow gets uparrow downarrow angle perp parallel
left right middle big Big bigg Bigg bigl bigr Bigl Bigr lvert rvert lVert rVert langle rangle
lfloor rfloor lceil rceil quad qquad hspace mspace ldots cdots vdots ddots dots
overline underline overbrace underbrace hat widehat bar tilde widetilde dot ddot vec
text mbox mathrm mathit mathbf mathcal mathbb mathsf mathtt operatorname boldsymbol
""".split()) | set(",;! :{}|%#_&$\\")


def local_path(path: Path) -> Path:
    """Resolve an input before using it and refuse shares and mapped network drives."""
    anchor = path.absolute().anchor
    if anchor.startswith("\\\\") or os.name == "nt" and ctypes.windll.kernel32.GetDriveTypeW(anchor) == 4:
        raise JobError("请选择本地磁盘上的文件或目录。", "resources")
    try:
        resolved = path.resolve(strict=True)
    except (FileNotFoundError, OSError) as exc:
        raise JobError(f"路径无效或找不到：{path}", "input") from exc
    anchor = resolved.anchor
    if anchor.startswith("\\\\") or os.name == "nt" and ctypes.windll.kernel32.GetDriveTypeW(anchor) == 4:
        raise JobError("请选择本地磁盘上的文件或目录。", "resources")
    return resolved


def resolved_executable(path: Path | None, name: str) -> Path:
    if path is not None:
        try:
            found = local_path(path)
            if found.is_file() and found.suffix.lower() == ".exe":
                return found
        except JobError as exc:
            raise JobError(f"无法使用 {name}。请检查工具设置。{exc}", "dependency") from exc
    raise JobError(f"缺少 {name}。请检查工具设置。", "dependency")


def reference_path(reference: str) -> str | None:
    raw = unquote(reference).strip().replace("\\", "/")
    try:
        parts = urlsplit(raw)
    except ValueError:
        return None
    if not parts.path or parts.scheme or parts.netloc or raw.startswith("/") or PureWindowsPath(raw).drive:
        return None
    if ":" in parts.path or "\x00" in parts.path:
        return None
    return parts.path


def check_epub(source: Path) -> list[str]:
    """Preflight DRM indicators and embedded references. The reader uses the ZIP only."""
    blocked = set()
    try:
        with ZipFile(source) as epub:
            names = epub.namelist()
            if "META-INF/rights.xml" in names or any(n.lower().endswith((".lcp", ".lcpl")) for n in names):
                raise JobError("不支持带 DRM 的 EPUB。请使用可正常读取的原始文档。", "input")
            for name in names:
                if not name.lower().endswith((".html", ".xhtml", ".htm")):
                    continue
                chapter = html.fromstring(epub.read(name), parser=html.HTMLParser(no_network=True))
                for node in chapter.iter("img", "image"):
                    src = node.get("src") or node.get("href") or node.get("xlink:href")
                    if src and not src.lower().startswith("data:"):
                        path = reference_path(src)
                        if path is None or posixpath.normpath(posixpath.join(posixpath.dirname(name), path)).startswith("../"):
                            blocked.add(src)
    except (BadZipFile, RuntimeError) as exc:
        if isinstance(exc, JobError):
            raise
        raise JobError("无法读取 EPUB。请确认文件可以在电子书阅读器中打开。", "input") from exc
    return [f"已跳过 EPUB 外部资源：{ref}" for ref in sorted(blocked)]


def _safe_local_image(root: Path, reference: str) -> Path | None:
    name = reference_path(reference)
    if name is None:
        return None
    candidate = Path(os.path.abspath(root / name))
    if not candidate.is_relative_to(root):
        return None
    try:
        # Check link components before resolving them, which could contact a share.
        member = root
        for part in candidate.relative_to(root).parts:
            member /= part
            if member.is_symlink() or member.is_junction():
                return None
        resolved = candidate.resolve(strict=True)
    except (OSError, ValueError):
        return None
    if not resolved.is_relative_to(root) or not resolved.is_file():
        return None
    # Only raster resources can be copied verbatim into a converter's render directory.
    if resolved.suffix.lower() not in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"):
        return None
    return resolved


def prepare_markdown(source: Path, pandoc: Path, work: Path) -> tuple[Path, list[str]]:
    """Use Pandoc's own parser, then stage only approved images before TeX is launched."""
    try:
        text = source.read_text(encoding="utf-8-sig")
    except UnicodeError as exc:
        raise JobError("Markdown 必须使用 UTF-8 编码。请另存后重试。", "input") from exc
    if not text.strip():
        raise JobError("Markdown 文件没有内容。", "input")

    # Use stdin so this parse does not copy/extract media or run the PDF writer.
    result = subprocess.run(
        [str(pandoc), "-f", "markdown+autolink_bare_uris", "-t", "json"],
        input=text.encode("utf-8"), cwd=work, capture_output=True, timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise JobError("Pandoc 无法读取 Markdown。请检查文档格式。", "input")
    ast = json.loads(result.stdout)
    warnings = set()
    copies = {}

    def visit(value):
        if isinstance(value, list):
            for child in value:
                visit(child)
        elif isinstance(value, dict):
            kind = value.get("t")
            if kind == "Image":
                _, alt, destination = value["c"]
                original = destination[0]
                path = _safe_local_image(source.parent, original)
                if path is None:
                    warnings.add(f"已跳过图片：{original}（不可读取、越界或格式不支持）")
                    value.update(t="Span", c=[["", [], []], alt])
                else:
                    if path not in copies:
                        copies[path] = f"image-{len(copies) + 1}{path.suffix.lower()}"
                        shutil.copyfile(path, work / copies[path])
                    destination[0] = copies[path]
            elif kind in ("RawInline", "RawBlock"):
                warnings.add("已按原样显示文档中的 HTML 或 TeX 源码。")
                replacement = "Code" if kind == "RawInline" else "CodeBlock"
                value.update(t=replacement, c=[["", [], []], value["c"][1]])
            elif kind == "Math":
                math = value["c"][1]
                if "^^" in math or any(m not in SAFE_MATH_COMMANDS for m in MATH_COMMAND.findall(math)):
                    warnings.add("已按原样显示含未支持命令的 TeX 数学表达式。")
                    value.update(t="Code", c=[["", [], []], math])
            for child in value.values():
                visit(child)

    # Keep document metadata used as text. Template variables for files, header
    # injection or external tooling are specified by MD2PDF, not by the input.
    safe_keys = {"title", "author", "date", "subtitle", "abstract", "lang"}
    if set(ast["meta"]) - safe_keys:
        warnings.add("已忽略文档中不受支持的排版元数据。")
        ast["meta"] = {k: v for k, v in ast["meta"].items() if k in safe_keys}
    visit(ast)
    staged = work / "source.formatdesk.json"
    staged.write_text(json.dumps(ast, ensure_ascii=False), encoding="utf-8")
    return staged, sorted(warnings)


def seal_render_html(page: Path) -> list[str]:
    """Keep render-time resources in the staged book, with CSP as an enforcement layer."""
    import tinycss2
    from lxml import etree

    root = page.parent.resolve()
    doc = html.document_fromstring(page.read_bytes(), parser=html.HTMLParser(encoding="utf-8", no_network=True))
    head = doc.find("head")
    if head is None:
        head = etree.Element("head")
        doc.insert(0, head)
    policy = etree.Element("meta", attrib={
        "http-equiv": "Content-Security-Policy",
        "content": "default-src 'none'; img-src data:; font-src data:; style-src 'unsafe-inline'; "
                   "base-uri 'none'; form-action 'none'; object-src 'none'",
    })
    head.insert(0, policy)
    warnings = set()
    inline_cache = {}

    def resource(reference: str) -> str:
        if reference.startswith("#") or reference.lower().startswith("data:"):
            return reference
        if reference in inline_cache:
            return inline_cache[reference]
        try:
            url = urlsplit(reference)
        except ValueError:
            url = urlsplit("")
        if url.scheme == "file" and not url.netloc:
            from urllib.request import url2pathname

            candidate = Path(url2pathname(url.path))
        else:
            relative = reference_path(reference)
            candidate = root / relative if relative else None
        if candidate is not None:
            candidate = Path(os.path.abspath(candidate))
            if candidate.is_relative_to(root) and candidate.is_file():
                mime = mimetypes.guess_type(candidate.name)[0]
                if mime and (mime.startswith(("image/", "font/")) or candidate.suffix in (".ttf", ".otf")):
                    encoded = base64.b64encode(candidate.read_bytes()).decode("ascii")
                    value = f"data:{mime};base64,{encoded}"
                    inline_cache[reference] = value
                    return value
        warnings.add(f"已跳过 EPUB 外部或不可用的资源：{reference}")
        return "data:,"

    def css_tokens(tokens):
        result = []
        for token in tokens:
            if token.type == "at-keyword" and token.lower_value == "import":
                # EPUB styles are already assembled. Imports can initiate a second fetch.
                warnings.add("已忽略 EPUB 样式中的导入指令。")
                return []
            if token.type == "url" or token.type == "function" and token.lower_name == "url":
                if token.type == "url":
                    value = token.value
                else:
                    args = [item for item in token.arguments if item.type not in ("comment", "whitespace")]
                    value = args[0].value if len(args) == 1 and args[0].type == "string" else ""
                replacement = resource(value)
                result.extend(tinycss2.parse_component_value_list(f'url("{replacement}")'))
            elif hasattr(token, "content"):
                token.content = css_tokens(token.content)
                result.append(token)
            elif hasattr(token, "arguments"):
                token.arguments = css_tokens(token.arguments)
                result.append(token)
            elif token.type != "error":
                result.append(token)
        return result

    def css(text: str) -> str:
        # Parse style sheets first so one ignored import cannot discard later rules.
        rules = tinycss2.parse_stylesheet(text)
        if any(rule.type in ("qualified-rule", "at-rule") for rule in rules):
            safe = []
            for rule in rules:
                if rule.type == "at-rule" and rule.lower_at_keyword == "import":
                    warnings.add("已忽略 EPUB 样式中的导入指令。")
                elif rule.type != "error":
                    if hasattr(rule, "prelude"):
                        rule.prelude = css_tokens(rule.prelude)
                    if getattr(rule, "content", None) is not None:
                        rule.content = css_tokens(rule.content)
                    safe.append(rule)
            return tinycss2.serialize(safe)
        return tinycss2.serialize(css_tokens(tinycss2.parse_component_value_list(text)))

    for element in doc.iter():
        if not isinstance(element.tag, str):
            continue
        tag = element.tag.lower()
        if tag in ("script", "iframe", "object", "embed", "base", "link", "video", "audio", "source") or (
            tag == "meta" and element.get("http-equiv", "").lower() == "refresh"
        ):
            if element.get("src") or element.get("href") or element.get("data"):
                warnings.add(f"已跳过 EPUB 外部或不可用的资源：{element.get('src') or element.get('href') or element.get('data')}")
            element.drop_tree()
            continue
        for key, value in list(element.attrib.items()):
            suffix = key.split(":")[-1].lower()
            if suffix == "style":
                element.set(key, tinycss2.serialize(css_tokens(tinycss2.parse_component_value_list(value))))
            elif tag == "img" and suffix == "src" or tag == "image" and suffix in ("src", "href"):
                element.set(key, resource(value))
            elif suffix.startswith("on") or suffix in ("srcset", "src", "poster", "background", "ping", "action", "formaction") or (
                suffix == "href" and tag != "a" or suffix == "href" and value.lstrip().lower().startswith("javascript:")
            ):
                if suffix == "srcset":
                    warnings.add("已忽略 EPUB 的备用图片源。")
                del element.attrib[key]
        if tag == "style" and element.text:
            element.text = css(element.text).replace("</style", r"<\2f style")

    page.write_bytes(html.tostring(doc, method="html", encoding="utf-8", doctype="<!DOCTYPE html>"))
    return sorted(warnings)


def prepare_docx(source: Path, work: Path) -> tuple[Path, list[str]]:
    """Remove external resource relationships before giving a Word file to Pandoc."""
    from lxml import etree

    warnings = set()
    changed = {}
    xml_parser = etree.XMLParser(no_network=True, resolve_entities=False)
    try:
        with ZipFile(source) as archive:
            for name in archive.namelist():
                if not name.endswith(".rels"):
                    continue
                doc = etree.fromstring(archive.read(name), xml_parser)
                if name == "_rels/.rels":
                    package_parent = ""
                else:
                    package_parent, sep, _ = name.rpartition("/_rels/")
                    if not sep:
                        continue
                for rel in list(doc):
                    target = rel.get("Target", "")
                    rel_type = rel.get("Type", "").rsplit("/", 1)[-1]
                    if rel_type == "hyperlink":
                        continue
                    mode = rel.get("TargetMode", "").lower()
                    normal = unquote(target).replace("\\", "/")
                    if normal.startswith("/") and not normal.startswith("//"):
                        normal = normal.lstrip("/")
                        inner = normal
                    else:
                        inner = posixpath.normpath(posixpath.join(package_parent, normal))
                    if mode == "external" or reference_path(normal) is None or inner.startswith("../"):
                        doc.remove(rel)
                        warnings.add(f"已跳过 Word 外部或越界资源：{target}")
                        changed[name] = doc
            if not changed:
                return source, []
            scrubbed = work / "source.docx"
            with ZipFile(scrubbed, "w") as result:
                for item in archive.infolist():
                    data = etree.tostring(changed[item.filename], encoding="utf-8") if item.filename in changed else archive.read(item)
                    result.writestr(item, data)
    except (BadZipFile, etree.XMLSyntaxError) as exc:
        raise JobError("无法读取 Word 文档。请确认文件为有效的 .docx。", "input") from exc
    return scrubbed, sorted(warnings)
