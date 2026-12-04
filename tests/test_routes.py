from urllib.parse import unquote
import http.server
import threading
from pathlib import Path
import struct
import zlib
import re
from zipfile import ZipFile

import pytest

from formatdesk.tasks import JobError, JobRequest, ResolvedTools, make_stage, publish_result
from formatdesk.worker import run_job
from _epub_fixture import build_epub


def test_r1_epub_publishes_a_portable_markdown_result(tmp_path):
    source = build_epub(tmp_path / "排版 示例.epub")
    original = source.read_bytes()
    output = tmp_path / "结果"
    output.mkdir()
    stage = make_stage(output)
    result = run_job(JobRequest(source, "R1", stage), ResolvedTools(), lambda *_: None)
    assert not (output / source.stem).exists()
    assert result.warnings
    final = publish_result(output, stage, source.stem, result)
    text = final.read_text(encoding="utf-8")
    assert all(item in text for item in ("第1章", "func main", "脚注内容", "| alpha | 1 |"))
    image = next(final.parent.rglob("pic.png"))
    assert image.read_bytes() == ZipFile(source).read("OEBPS/images/pic.png")
    assert image.relative_to(final.parent).as_posix() in unquote(text)
    moved = tmp_path / "迁移"
    final.parent.rename(moved)
    assert (moved / image.relative_to(final.parent)).is_file()
    assert source.read_bytes() == original


@pytest.mark.parametrize("kind", ["corrupt", "protected"])
def test_r1_rejects_unreadable_books(tmp_path, kind):
    source = tmp_path / "坏书.epub"
    if kind == "protected":
        build_epub(source)
        with ZipFile(source, "a") as archive:
            archive.writestr("META-INF/rights.xml", "<rights/>")
    else:
        source.write_bytes(b"not an EPUB")
    with pytest.raises(JobError, match="DRM|EPUB"):
        run_job(JobRequest(source, "R1", make_stage(tmp_path)), ResolvedTools(), lambda *_: None)
    assert not (tmp_path / source.stem).exists()


def pixel_png(w=11, h=13):
    def block(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    rgb = (b"\x00" + b"\x4c\x75\x80" * w) * h
    return b"\x89PNG\r\n\x1a\n" + block(b"IHDR", ihdr) + block(b"IDAT", zlib.compress(rgb)) + block(b"IEND", b"")


def test_r2_uses_existing_layout_and_only_allowed_markdown_images(tmp_path):
    import pymupdf

    inputs = tmp_path / "稿件"
    inputs.mkdir()
    (inputs / "safe.png").write_bytes(pixel_png())
    (tmp_path / "outside.png").write_bytes(pixel_png(23, 17))
    source = inputs / "中文 A4.md"
    source.write_text(
        "# 样机目录验证\n\nESP32-S3 样机验证\n\n"
        "| 项目 | 数值 |\n|---|---|\n| 模块 | 123 |\n\n"
        '~~~python\nprint("VISIBLE-CODE")\n~~~\n\n'
        "![本地图](safe.png)\n\n![越界](../outside.png)\n\n"
        "![远端图](http://127.0.0.1:1/forbidden.png)\n\n"
        "[普通超链接](https://example.com/reference)\n",
        encoding="utf-8",
    )
    result = run_job(
        JobRequest(source, "R2", make_stage(tmp_path), toc=True),
        ResolvedTools(pandoc=Path(r"F:\conda\Scripts\pandoc.exe"),
                      xelatex=Path(r"D:\texlive\texlive\2024\bin\windows\xelatex.exe")),
        lambda *_: None,
    )
    assert any("outside.png" in warning for warning in result.warnings)
    assert any("forbidden.png" in warning for warning in result.warnings)
    with pymupdf.open(result.staged_main) as pdf:
        text = "".join(pdf[i].get_text().replace(" ", "").replace("\u2010", "-") for i in range(pdf.page_count))
        assert all(x in text for x in ("ESP32-S3", "VISIBLE-CODE", "目录", "样机"))
        assert abs(pdf[0].rect.width - 595.28) < 2
        assert abs(pdf[0].rect.height - 841.89) < 2
        images = [(img['width'], img['height']) for page in pdf for img in page.get_image_info()]
        assert (11, 13) in images and (23, 17) not in images
        assert any(link.get('uri') == "https://example.com/reference" for page in pdf for link in page.get_links())


EDGE = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
FIXTURES = Path(__file__).parent / "fixtures"


def test_r3_short_navigation_points_to_real_headings(tmp_path):
    import pymupdf

    trial = run_job(JobRequest(FIXTURES / "basic.epub", "R3", make_stage(tmp_path)), ResolvedTools(edge=EDGE), lambda *_: None)
    with pymupdf.open(trial.staged_main) as pdf:
        alpha = next((p for _, title, p in pdf.get_toc() if "Alpha" in title), None)
        assert alpha is not None
        assert "Chapter One: Alpha" in pdf[alpha - 1].get_text()
        pages = {int(p) - 1 if isinstance(p, str) and p.isdigit() else p
                 for link in pdf[0].get_links() if (p := link.get("page")) is not None}
        assert alpha - 1 in pages
        assert abs(pdf[0].rect.width - 595.28) < 2


@pytest.mark.parametrize("page_size", ["auto", "a4"])
def test_r3_short_cover_keeps_requested_page_size(tmp_path, page_size):
    import pymupdf

    trial = run_job(JobRequest(FIXTURES / "svgcover.epub", "R3", make_stage(tmp_path), page_size=page_size),
                    ResolvedTools(edge=EDGE), lambda *_: None)
    with pymupdf.open(trial.staged_main) as pdf:
        assert pdf.page_count >= 2
        assert not pdf[0].get_pixmap(dpi=36).is_unicolor
        if page_size == "a4":
            assert abs(pdf[0].rect.width - 595.28) < 2
        else:
            assert abs(pdf[0].rect.width / pdf[0].rect.height - 2 / 3) < .015


def test_r3_long_keeps_the_last_chapter_of_a_real_book(tmp_path):
    import pymupdf

    source = Path(r"E:\pdfconvert\testbook\epub\测试驱动开发入门、实战与进阶.epub")
    from epub2pdf.core.parser import parse

    book = parse(str(source))
    last_title = book.chapters[-1].title
    assert last_title
    trial = run_job(JobRequest(source, "R3", make_stage(tmp_path)), ResolvedTools(edge=EDGE), lambda *_: None)
    with pymupdf.open(trial.staged_main) as pdf:
        assert pdf.page_count > 10
        normalized = lambda text: "".join(text.split())
        assert any(normalized(last_title) in normalized(pdf[i].get_text())
                   for i in range(max(0, pdf.page_count - 16), pdf.page_count)), last_title


def test_r3_short_denies_loaded_urls_and_keeps_plain_anchor(tmp_path):
    import pymupdf

    requests = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.end_headers()
            self.wfile.write(pixel_png(23, 17))

        def log_message(self, *_):
            pass

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            from urllib.request import urlopen

            url = f"http://127.0.0.1:{server.server_port}"
            with urlopen(f"{url}/positive", timeout=5) as response:
                assert response.status == 200
            original = build_epub(tmp_path / "original.epub")
            source = tmp_path / "book.epub"
            with ZipFile(original) as inp, ZipFile(source, "w") as out:
                for name in inp.namelist():
                    data = inp.read(name)
                    if name.endswith("chapter1.xhtml"):
                        extras = (f'<img src="{url}/bitmap.png" /><a href="{url}/ordinary">ordinary</a>'
                                  f'<p style="background-image:url({url}/css.png)">visible</p>')
                        data = data.replace(b"</body>", extras.encode() + b"</body>")
                    out.writestr(name, data)
            result = run_job(JobRequest(source, "R3", make_stage(tmp_path)), ResolvedTools(edge=EDGE), lambda *_: None)
            assert requests == ["/positive"]
            assert any("bitmap.png" in text for text in result.warnings)
            assert any("css.png" in text for text in result.warnings)
            with pymupdf.open(result.staged_main) as d:
                assert any(link.get("uri") == f"{url}/ordinary" for p in d for link in p.get_links())
        finally:
            server.shutdown()
            thread.join()


def test_r5_without_xelatex_publishes_a_portable_document(tmp_path):
    from markdown_it import MarkdownIt

    fixture = FIXTURES / "word-small.docx"
    source = tmp_path / "项目审阅 2026.docx"
    source.write_bytes(fixture.read_bytes())
    result = run_job(JobRequest(source, "R5", make_stage(tmp_path)),
                     ResolvedTools(pandoc=Path(r"F:\conda\Scripts\pandoc.exe")), lambda *_: None)
    final = publish_result(tmp_path, result.staged_main.parent.parent, source.stem, result)
    assert source.read_bytes() == fixture.read_bytes()
    text = final.read_text(encoding="utf-8")
    assert all(x in text for x in ("核对中文正文", "第一章", "第二项", "321"))
    expected = (FIXTURES / "sample.png").read_bytes()
    src = next(token.attrGet("src") for block in MarkdownIt().parse(text)
               for token in block.children or [] if token.type == "image")
    assert "%5C" not in src and "/" in src
    moved = tmp_path / "搬移后的目录"
    final.parent.rename(moved)
    assert (moved / unquote(src)).read_bytes() == expected


def test_r4_small_pdf_preserves_native_content_scan_bytes_and_blank_page(tmp_path):
    source = FIXTURES / "pdf-small.pdf"
    stage = make_stage(tmp_path)
    result = run_job(JobRequest(source, "R4", stage), ResolvedTools(ocr_model_dir=r4_models()), lambda *_: None)
    text = result.staged_main.read_text(encoding="utf-8")
    assert "这是可选取的原生正文" in text
    assert "".join(text.split()).count("已识别扫描正文") == 2
    assert "<!-- page 4 blank -->" in text
    paths = {p.name: p.read_bytes() for p in (result.staged_main.parent / "images").iterdir()}
    # Only the native page's embedded figure is kept; a scanned page's whole-page
    # bitmap is not written to the Markdown.
    assert len(paths) == 1 and next(iter(paths)).startswith("page-1-image-1")
    assert all(f"images/{name}" in text for name in paths)
    assert "第 2 页图" not in text and "第 3 页图" not in text


def test_r4_small_text_needs_no_ocr_and_first_scan_reports_missing_model(tmp_path):
    import pymupdf

    source = FIXTURES / "pdf-small.pdf"
    digital = tmp_path / "只是文字.pdf"
    with pymupdf.open(source) as doc, pymupdf.open() as single:
        single.insert_pdf(doc, from_page=0, to_page=0)
        single.save(digital)
    result = run_job(JobRequest(digital, "R4", make_stage(tmp_path)), ResolvedTools(), lambda *_: None)
    assert "这是可选取的原生正文" in result.staged_main.read_text(encoding="utf-8")
    with pytest.raises(JobError, match="第 2 页.*OCR") as error:
        run_job(JobRequest(source, "R4", make_stage(tmp_path)), ResolvedTools(), lambda *_: None)
    assert error.value.page == 2


def check_321(tmp_path, folder, scan_count):
    source = Path(f"验证/PDF转Markdown/{folder}/mixed_321.pdf").resolve()
    stage = make_stage(tmp_path)
    result = run_job(JobRequest(source, "R4", stage), ResolvedTools(ocr_model_dir=r4_models()), lambda *_: None)
    markdown = result.staged_main.read_text(encoding="utf-8")
    markers = re.findall(r"<!-- page (\d+) (native|ocr) -->", markdown)
    assert [int(index) for index, _ in markers] == list(range(1, 322))
    assert sum(mode == "ocr" for _, mode in markers) == scan_count
    compact = re.sub(r"\s+", "", markdown)
    assert all(f"PROBE{page:03}" in compact for page in (1, 299, 300, 301, 321))
    # Scanned pages no longer carry a whole-page bitmap reference.
    referenced = {int(page) for page in re.findall(r"!\[第 (\d+) 页图", markdown)}
    assert not referenced & {int(index) for index, mode in markers if mode == "ocr"}


def test_r4_mixed321_preserves_order_and_last_page(tmp_path):
    check_321(tmp_path, "run-321-retest", 12)


def test_r4_scans321_preserves_order_and_last_page(tmp_path):
    check_321(tmp_path, "run-321-all-scan", 321)


def test_r4_page_range_converts_only_selected_pages(tmp_path):
    from formatdesk.pdf_markdown import default_model_dir

    models = default_model_dir()
    if models is None or not models.is_dir():
        import rapidocr

        models = Path(rapidocr.__file__).parent / "models"
    source = FIXTURES / "pdf-small.pdf"
    output = tmp_path / "结果"
    output.mkdir()
    stage = make_stage(output)
    result = run_job(JobRequest(source, "R4", stage, page_range=((1, 1),)),
                     ResolvedTools(ocr_model_dir=models), lambda *_: None)
    assert result.staged_main.name == "pdf-small-p1.md"
    text = result.staged_main.read_text(encoding="utf-8")
    assert re.findall(r"<!-- page (\d+) (native|ocr|blank) -->", text) == [("1", "native")]
    assert "这是可选取的原生正文" in text
    final = publish_result(output, stage, source.stem + "-p1", result)
    assert final.relative_to(output) == Path("pdf-small-p1") / "pdf-small-p1.md"

    stage = make_stage(output)
    result = run_job(JobRequest(source, "R4", stage, page_range=((2, 2),)),
                     ResolvedTools(ocr_model_dir=models), lambda *_: None)
    text = result.staged_main.read_text(encoding="utf-8")
    assert re.findall(r"<!-- page (\d+) (native|ocr|blank) -->", text) == [("2", "ocr")]
    assert "已识别扫描正文" in text
    assert not [line for line in text.splitlines() if line.startswith("![")]


def test_r4_page_range_outside_the_document_is_an_input_error(tmp_path):
    with pytest.raises(JobError, match="超出 PDF 页数") as error:
        run_job(JobRequest(FIXTURES / "pdf-small.pdf", "R4", make_stage(tmp_path), page_range=((1, 9),)),
                ResolvedTools(), lambda *_: None)
    assert error.value.kind == "input"


def r4_models():
    from formatdesk.pdf_markdown import default_model_dir

    models = default_model_dir()
    if models is None or not models.is_dir():
        import rapidocr

        models = Path(rapidocr.__file__).parent / "models"
    return models


def test_r4_plain_text_writes_no_formula_manifest(tmp_path):
    from formatdesk.pdf_markdown import pdf_to_markdown

    target = tmp_path / "结果" / "plain.md"
    target.parent.mkdir()
    pdf_to_markdown(FIXTURES / "pdf-small.pdf", target, r4_models(), lambda *_: None)
    assert not (target.parent / "formulas.json").exists()
    assert target.read_text(encoding="utf-8").startswith("<!-- page 1 native -->")
