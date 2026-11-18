import http.server
import json
import os
import subprocess
import threading
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

import pytest
import pymupdf
from PIL import Image

from acceptance import FIXTURES, ROOT, launch, fingerprint, prove_path_observation
from _epub_fixture import build_epub


EXE = os.environ.get("FORMATDESK_QA_EXE")
pytestmark = pytest.mark.skipif(not EXE, reason="set FORMATDESK_QA_EXE for packaged-product tests")


def test_packaged_layout_files_and_loadable_components():
    app = Path(EXE)
    root = app.parent / "_internal"
    names = {p.name.lower() for p in root.rglob("*") if p.is_file()}
    assert {"qwindows.dll", "url-cjk.lua", "table-widths.lua", "code-break.tex",
            "pp-ocrv6_det_small.onnx", "pp-ocrv6_rec_small.onnx",
            "ch_ppocr_mobile_v2.0_cls_mobile.onnx", "onnxruntime.dll"} <= names
    assert not any("webengine" in n or n in ("icuuc.dll", "xelatex.exe", "msedge.exe")
                   or n.startswith("opencv_videoio_ffmpeg") for n in names)


def test_packaged_batch_continues_and_word_does_not_need_xelatex(tmp_path):
    book = build_epub(tmp_path / "留下的书.epub")
    bad = tmp_path / "损坏.epub"
    bad.write_bytes(b"failure marker")
    text = tmp_path / "排版.md"
    text.write_text("# Title", encoding="utf-8")
    output = tmp_path / "out"
    output.mkdir()
    spec = {
        "output": str(output),
        "tools": {"xelatex_path": str(tmp_path / "missing.exe")},
        "files": [{"source": str(text)}, {"source": str(bad), "route": "R1"},
                  {"source": str(FIXTURES / "word-small.docx")},
                  {"source": str(book), "route": "R1"}],
        "screenshot": str(tmp_path / "scale150.png"),
    }
    rows, pids = launch(Path(EXE), spec, tmp_path, name="depends", timeout=35, scaling="1.5")
    assert [row["status"] for row in rows] == ["待就绪", "失败", "已完成", "完成，有警告"]
    assert "XeLaTeX" in rows[0]["message"]
    assert "核对中文正文" in Path(rows[2]["result"]).read_text(encoding="utf-8")
    assert pids and not list(output.glob(".formatdesk-*"))


def test_packaged_shows_missing_tools_and_keeps_native_pdf_available(tmp_path):
    source = FIXTURES / "pdf-small.pdf"
    native = tmp_path / "可选文字.PDF"
    with pymupdf.open(source) as pdf, pymupdf.open() as part:
        part.insert_pdf(pdf, from_page=0, to_page=0)
        part.save(native)
    text = tmp_path / "说明.TXT"
    text.write_text("## 中文内容", encoding="utf-8")
    output = tmp_path / "out"
    output.mkdir()
    spec = {
        "output": str(output),
        "tools": {
            "pandoc_path": str(tmp_path / "missing-pandoc.exe"),
            "edge_path": str(tmp_path / "missing-edge.exe"),
            "ocr_model_dir": str(tmp_path / "missing-models"),
        },
        "files": [
            {"source": str(text)},
            {"source": str(FIXTURES / "word-small.docx")},
            {"source": str(FIXTURES / "basic.epub"), "route": "R3"},
            {"source": str(source)},
            {"source": str(native)},
            {"source": str(FIXTURES / "basic.epub"), "route": "R1"},
        ],
    }
    rows, _ = launch(Path(EXE), spec, tmp_path, timeout=35)
    assert [row["status"] for row in rows[:3]] == ["待就绪"] * 3
    assert "Pandoc" in rows[0]["message"] and "Pandoc" in rows[1]["message"]
    assert "Microsoft Edge" in rows[2]["message"]
    assert rows[3]["status"] == "失败" and "第 2 页" in rows[3]["message"] and "OCR" in rows[3]["message"]
    assert all(row["result"] is None for row in rows[:4])
    assert rows[4]["status"] == "已完成" and rows[5]["status"] in ("已完成", "完成，有警告")
    assert {"可选文字", "basic"} == {entry.name for entry in output.iterdir()}


def test_packaged_pdf_layout_options_and_clear_bad_input(tmp_path):
    output = tmp_path / "out"
    output.mkdir()
    chinese = tmp_path / "排版无目录.TXT"
    chinese.write_text("# 分节\n\n中文正文", encoding="utf-8")
    blank = tmp_path / "空白.md"
    blank.touch()
    invalid = tmp_path / "错误编码.md"
    invalid.write_bytes(b"\xff\xfe\xff")
    spec = {"output": str(output), "files": [
        {"source": str(chinese)}, {"source": str(blank)}, {"source": str(invalid)},
        {"source": str(FIXTURES / "basic.epub"), "route": "R3"},
        {"source": str(FIXTURES / "longchapter.epub"), "route": "R3"},
        {"source": str(FIXTURES / "svgcover.epub"), "route": "R3", "page_size": "a4"},
    ]}
    rows, _ = launch(Path(EXE), spec, tmp_path, timeout=120)
    assert rows[1]["status"] == "失败" and "没有内容" in rows[1]["message"] and rows[1]["result"] is None
    assert rows[2]["status"] == "失败" and "UTF-8" in rows[2]["message"] and rows[2]["result"] is None
    with pymupdf.open(rows[0]["result"]) as document:
        assert "中文正文" in "".join(document[0].get_text().split())
        assert "目录" not in document[0].get_text()
    with pymupdf.open(rows[3]["result"]) as document:
        alpha = next(page for _, title, page in document.get_toc() if "Alpha" in title)
        assert "Chapter One: Alpha" in document[alpha - 1].get_text()
        links = {int(index) - 1 if isinstance(index, str) and index.isdigit() else index
                 for link in document[0].get_links() if (index := link.get("page")) is not None}
        assert alpha - 1 in links
        assert abs(document[0].rect.width - 595.28) < 2
        for index, page in enumerate(document):
            bottoms = [word[4] for word in page.get_text("words")
                       if word[1] > page.rect.height * .9 and word[4].isdigit()]
            assert bottoms == [str(index + 1)]
    with pymupdf.open(rows[4]["result"]) as document:
        headers = [" ".join(w[4] for w in page.get_text("words") if w[1] < 40 and "EPBPFANCHOR" not in w[4])
                   for page in document]
        assert document.page_count >= 4 and headers[0] == ""
        for index in range(3, len(headers)):
            assert ("Long Chapter Fixture" if (index + 1) % 2 == 0 else "Chapter One") in headers[index]
    with pymupdf.open(rows[5]["result"]) as document:
        assert abs(document[0].rect.width - 595.28) < 2
        assert not document[0].get_pixmap(dpi=36).is_unicolor


def test_packaged_rejects_legacy_word_with_next_step(tmp_path):
    legacy = tmp_path / "旧 Word.doc"
    legacy.write_bytes(b"legacy type placeholder")
    output = tmp_path / "out"
    output.mkdir()
    with pytest.raises(AssertionError, match=r"旧版 \.doc 请先另存为 \.docx"):
        launch(Path(EXE), {"output": str(output), "files": [{"source": str(legacy)}]}, tmp_path, timeout=20)
    assert not list(output.iterdir())


def test_packaged_fallback_print_keeps_resource_boundary(tmp_path):
    invocations = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            invocations.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write((FIXTURES / "sample.png").read_bytes())

        def log_message(self, *_):
            pass

    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    launcher = tmp_path / "edge-cli-probe.exe"
    subprocess.run(
        [str(compiler), "/nologo", "/target:exe", f"/out:{launcher}", str(FIXTURES / "edge-cli-probe.cs")],
        check=True, capture_output=True, timeout=20, cwd=tmp_path,
        env=os.environ | {"TEMP": str(tmp_path), "TMP": str(tmp_path)},
    )
    sources = tmp_path / "中文 来源"
    sources.mkdir()
    outside = tmp_path / "outside.png"
    Image.new("RGB", (53, 47), "white").save(outside)
    (sources / "local.png").write_bytes((FIXTURES / "sample.png").read_bytes())
    access_before = prove_path_observation(tmp_path)
    output = tmp_path / "out"
    output.mkdir()
    original = build_epub(sources / "original.epub")
    source = sources / "Edge 备用打印.epub"
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            endpoint = f"http://127.0.0.1:{server.server_port}"
            with urlopen(f"{endpoint}/positive", timeout=5) as response:
                assert response.status == 200
            with ZipFile(original) as base, ZipFile(source, "w") as book:
                for name in base.namelist():
                    data = base.read(name)
                    if name.endswith("chapter1.xhtml"):
                        additions = (f'<img src="{endpoint}/image" />'
                                     f'<p style="background-image:url({endpoint}/style)">测试正文</p>'
                                     f'<img src="{outside.as_uri()}" />'
                                     f'<a href="{endpoint}/ordinary">普通链接</a>')
                        data = data.replace(b"</body>", additions.encode() + b"</body>")
                    book.writestr(name, data)
            spec = {"output": str(output), "tools": {"edge_path": str(launcher)},
                    "files": [{"source": str(source), "route": "R3"}]}
            seen = set()
            rows, _ = launch(Path(EXE), spec, tmp_path, timeout=120, capture_processes=seen)
            assert len(rows) == 1 and rows[0]["status"] == "完成，有警告", rows
            assert "msedge.exe" in seen
            assert invocations == ["/positive"]
            assert outside.stat().st_atime_ns == access_before[outside]
            log = (tmp_path / "edge-invocations.txt").read_text()
            assert "CDP unavailable" in log and "Edge printing" in log
            assert "/image" in rows[0]["message"] and "/style" in rows[0]["message"] and "outside.png" in rows[0]["message"]
            with pymupdf.open(rows[0]["result"]) as document:
                assert any(link.get("uri") == f"{endpoint}/ordinary" for p in document for link in p.get_links())
                assert any("测试正文" in "".join(p.get_text().split()) for p in document)
            assert not list(output.glob(".formatdesk-*"))
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize("engine", ["edge", "pandoc", "ocr"])
def test_packaged_job_cancels_real_conversion_without_leaking_processes(tmp_path, engine):
    observer = subprocess.Popen([r"F:\python313\python.exe", "-B", "-c", "import time;time.sleep(60)"],
                                creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        if engine == "edge":
            source = Path(r"E:\pdfconvert\testbook\epub\测试驱动开发入门、实战与进阶.epub")
            job = {"source": str(source), "route": "R3"}
            expected_process = "msedge.exe"
        elif engine == "pandoc":
            source = tmp_path / "长 Markdown.md"
            source.write_text("# 中文测试\n\n" + "长页文本测试。\n\n" * 6000, encoding="utf-8")
            job = {"source": str(source), "toc": True}
            expected_process = "xelatex.exe"
        else:
            source = ROOT / "验证/PDF转Markdown/run-321-all-scan/mixed_321.pdf"
            job = {"source": str(source)}
            expected_process = "formatdesk.exe"

        keep = build_epub(tmp_path / "随后仍可转换.epub")
        output = tmp_path / "out"
        output.mkdir()
        original = fingerprint(source)
        exit_mode = engine == "ocr"
        spec = {
            "output": str(output), "action": "exit" if exit_mode else "cancel",
            "action_delay_ms": 500 if exit_mode else 50, "wait_for_process": True,
            "wait_for_stage": "识别第 " if exit_mode else "",
            "files": [job, {"source": str(keep), "route": "R1"}, {"source": str(FIXTURES / "word-small.docx")},
                      {"source": str(FIXTURES / "basic.epub")}],
        }
        seen = set()
        rows, pids = launch(Path(EXE), spec, tmp_path, timeout=45, capture_processes=seen, cancel_on=expected_process)
        assert pids and expected_process in seen, seen
        assert rows[0]["status"] == "已取消" and rows[0]["result"] is None
        assert fingerprint(source) == original and observer.poll() is None
        assert not list(output.glob(".formatdesk-*"))
        if exit_mode:
            assert rows[1]["status"] == "排队中" and rows[1]["result"] is None
        else:
            assert rows[1]["status"] == "完成，有警告" and Path(rows[1]["result"]).is_file()
            assert rows[2]["status"] == "已完成" and Path(rows[2]["result"]).is_file()
        assert rows[3]["status"] == "待选格式" and rows[3]["result"] is None
    finally:
        observer.terminate()
        observer.wait(timeout=4)



def test_packaged_cancel_batch_keeps_published_output_and_never_starts_next(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    source = Path(r"E:\pdfconvert\testbook\epub\测试驱动开发入门、实战与进阶.epub")
    original = fingerprint(source)
    rows, _ = launch(Path(EXE), {
        "output": str(out), "action": "cancel_batch", "action_delay_ms": 50, "wait_for_process": True,
        "files": [{"source": str(FIXTURES / "word-small.docx")}, {"source": str(source), "route": "R3"},
                  {"source": str(FIXTURES / "pdf-small.pdf")}, {"source": str(FIXTURES / "basic.epub")}],
    }, tmp_path, timeout=45, cancel_on="msedge.exe")
    assert [row["status"] for row in rows] == ["已完成", "已取消", "已取消", "待选格式"]
    assert all(row["result"] is None for row in rows[1:]) and fingerprint(source) == original
    assert Path(rows[0]["result"]).is_file() and [item.name for item in out.iterdir()] == ["word-small"]


def test_packaged_batch_progress_uses_pdf_pages_and_epub_stages(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    rows, _ = launch(Path(EXE), {
        "output": str(out), "observe_progress": True,
        "files": [{"source": str(FIXTURES / "pdf-small.pdf")}, {"source": str(FIXTURES / "basic.epub"), "route": "R3"}],
    }, tmp_path, timeout=240)
    assert all(Path(row["result"]).is_file() for row in rows)
    progress = json.loads((tmp_path / "batch.progress.json").read_text(encoding="utf-8"))
    assert any("第 1/2 项 · pdf-small.pdf" in event["title"] and event["selected"] == "basic.epub"
               and "第 4 / 4 页" in event["stage"] and event["has_percent"] for event in progress)
    assert any("第 2/2 项 · basic.epub" in event["title"] and event["stage"] == "生成页面与目录"
               and not event["has_percent"] for event in progress)
