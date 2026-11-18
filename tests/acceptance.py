"""Build a local GUI acceptance batch and verify published results and resources."""

import argparse
import hashlib
import http.server
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from zipfile import ZipFile

import psutil
import pymupdf
from markdown_it import MarkdownIt
from PIL import Image

from _epub_fixture import build_epub


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


def fingerprint(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def launch(exe, spec, run, name="batch", timeout=880, scaling="1", capture_processes=None, cancel_on=None):
    manifest = run / (name + ".json")
    manifest.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    process = subprocess.Popen(
        [str(exe), "--verify-batch", str(manifest)],
        cwd=run,
        env=os.environ | {
            "FORMATDESK_CONFIG_DIR": str(run / "config"),
            "QT_SCALE_FACTOR": scaling,
            "PATH": r"C:\Windows\System32;C:\Windows",
            "TEMP": str(run),
            "TMP": str(run),
        },
    )
    captured = {}
    limit = time.monotonic() + timeout
    while process.poll() is None and time.monotonic() < limit:
        try:
            for child in psutil.Process(process.pid).children(recursive=True):
                if child.pid not in captured:
                    captured[child.pid] = child
                    if capture_processes is not None or cancel_on:
                        try:
                            child_name = child.name().lower()
                        except psutil.NoSuchProcess:
                            continue
                        if capture_processes is not None:
                            capture_processes.add(child_name)
                        if child_name == cancel_on:
                            manifest.with_suffix(".cancel").touch()
        except psutil.NoSuchProcess:
            break
        time.sleep(.025)
    if process.poll() is None:
        process.terminate()
        process.wait(timeout=5)
        raise TimeoutError(f"Acceptance {name} exceeded {timeout}s")
    remaining = [child.pid for child in captured.values() if child.is_running()]
    assert not remaining, f"Leftover task processes: {remaining}"
    path = manifest.with_suffix(".result.json")
    assert path.is_file(), (name, process.returncode)
    assert process.returncode == 0, path.read_text(encoding="utf-8")
    return json.loads(path.read_text(encoding="utf-8")), sorted(captured)


def make_document_batch(run, endpoint, short):
    sources = run / "中文 来源"
    sources.mkdir()
    output = run / "另存结果"
    output.mkdir()
    (output / "同名 EPUB").mkdir()
    (output / "同名 EPUB" / "旧产物.txt").write_bytes(b"do not overwrite")
    (output / "排版样本.pdf").write_bytes(b"existing PDF sentinel")
    base = build_epub(sources / "同名 EPUB.epub")
    markdown = sources / "排版样本.md"
    Image.new("RGB", (31, 29), (77, 109, 120)).save(sources / "local.png")
    Image.new("RGB", (53, 47), (100, 100, 100)).save(run / "outside.png")
    items = [
        {"source": str(base), "route": "R1"},
        {"source": str(markdown), "toc": True},
        {"source": str(FIXTURES / "svgcover.epub"), "route": "R3"},
        {"source": str(FIXTURES / "word-small.docx")},
        {"source": str(FIXTURES / "pdf-small.pdf")},
    ]
    original_md = Path(r"E:\AI_dev\MD2PDF\采购清单-ESP32-S3模块样机.md")
    text = (
        original_md.read_text(encoding="utf-8-sig") +
        '\n\n## 中文版式\n\nMVP-PDF-321\n\n![本地图](local.png)\n\n'
        '| 项 | 值 |\n|---|---|\n| 测试 | 321 |\n\n'
        '~~~python\nprint("VISIBLE-CODE")\n~~~\n\n'
    )
    if endpoint:
        remote = sources / "禁止资源.epub"
        with ZipFile(base) as old, ZipFile(remote, "w") as new:
            for name in old.namelist():
                content = old.read(name)
                if name.endswith("chapter1.xhtml"):
                    extra = (
                        f'<img src="{endpoint}/epub.png" />'
                        f'<img src="{(run / "outside.png").as_uri()}" />'
                        '<img src="//127.0.0.1/FormatDesk-QA/remote.png" />'
                        f'<p style="background:url({endpoint}/style.png)">正文可读</p>'
                        f'<a href="{endpoint}/ordinary">ordinary</a>'
                    )
                    content = content.replace(b"</body>", extra.encode() + b"</body>")
                new.writestr(name, content)
        external_word = sources / "Word 外链.docx"
        with ZipFile(FIXTURES / "word-small.docx") as old, ZipFile(external_word, "w") as new:
            for name in old.namelist():
                data = old.read(name)
                if name == "word/_rels/document.xml.rels":
                    xml, count = re.subn(r'Target="(?:\.?/)?media/[^"]+"',
                                         f'Target="{endpoint}/word.png" TargetMode="External"', data.decode(), count=1)
                    assert count == 1
                    data = xml.encode()
                new.writestr(name, data)
        text += (f"![远端]({endpoint}/markdown.png)\n\n![越界](../outside.png)\n\n"
                 "![共享路径](//127.0.0.1/FormatDesk-QA/remote.png)\n\n"
                 f"[普通外链]({endpoint}/ordinary)\n")
        items.extend([{"source": str(remote), "route": "R1"}, {"source": str(remote), "route": "R3"},
                      {"source": str(external_word)}])
    if not short:
        items.extend([
            {"source": str(ROOT / "验证/PDF转Markdown/run-321-retest/mixed_321.pdf")},
            {"source": str(ROOT / "验证/PDF转Markdown/run-321-all-scan/mixed_321.pdf")},
            {"source": str(Path(r"E:\pdfconvert\testbook\epub\测试驱动开发入门、实战与进阶.epub")), "route": "R3"},
        ])
    markdown.write_text(text, encoding="utf-8")
    guard = [Path(x["source"]) for x in items] + [output / "同名 EPUB" / "旧产物.txt", output / "排版样本.pdf"]
    before = {p: fingerprint(p) for p in guard}
    spec = {"output": str(output), "files": items, "screenshot": str(run / "application.png")}
    return spec, before


def verify_outputs(rows, before, spec, endpoint, short, run):
    acceptable = {"已完成", "完成，有警告"}
    assert all(row["status"] in acceptable for row in rows), rows
    assert {row["route"] for row in rows} == {"R1", "R2", "R3", "R4", "R5"}
    assert all(fingerprint(path) == digest for path, digest in before.items())
    files = [Path(row["result"]) for row in rows]
    assert not list(Path(spec["output"]).glob(".formatdesk-*"))
    assert files[0].parent.name == "同名 EPUB (2)"
    assert files[1].name == "排版样本 (2).pdf"
    for row, path in zip(rows, files):
        assert path.is_file()
        if path.suffix == ".md":
            text = path.read_text(encoding="utf-8")
            assert text.strip()
            for block in MarkdownIt().parse(text):
                for token in block.children or ():
                    if token.type == "image":
                        from urllib.parse import unquote

                        assert (path.parent / unquote(token.attrGet("src"))).is_file()
        else:
            with pymupdf.open(path) as pdf:
                assert pdf.page_count
                if row["route"] == "R2":
                    text = "".join("".join(p.get_text().split()) for p in pdf).replace("\u2010", "-")
                    assert all(marker in text for marker in ("MVP-PDF-321", "ESP32-S3", "中文", "VISIBLE-CODE", "目录")), text[:300]
                    assert abs(pdf[0].rect.width - 595.28) < 2
                    assert abs(pdf[0].rect.height - 841.89) < 2
                    images = {(image["width"], image["height"]) for p in pdf for image in p.get_image_info()}
                    assert (31, 29) in images and (53, 47) not in images
                    if endpoint:
                        assert any(link.get("uri") == f"{endpoint}/ordinary" for page in pdf for link in page.get_links())
                elif path.name == "svgcover.pdf":
                    assert not pdf[0].get_pixmap(dpi=36).is_unicolor and pdf.get_toc()
                elif path.name.startswith("测试驱动开发"):
                    assert pdf.page_count > 10
                    assert any("封面简介" in "".join(p.get_text().split()) for p in list(pdf)[-16:])
    assert "脚注内容" in files[0].read_text(encoding="utf-8")
    assert "核对中文正文" in files[3].read_text(encoding="utf-8")
    moved = shutil.copytree(files[3].parent, run / "Word 搬移结果")
    from urllib.parse import unquote

    rendered = MarkdownIt().render((moved / files[3].name).read_text(encoding="utf-8"))
    media = re.search(r'<img src="([^"]+)"', rendered)
    assert media and (moved / unquote(media[1])).read_bytes() == (FIXTURES / "sample.png").read_bytes()
    with Image.open(moved / unquote(media[1])) as picture:
        picture.verify()
    small_text = files[4].read_text(encoding="utf-8")
    scans = "".join(small_text.split())
    assert scans.count("已识别扫描正文") == 2
    assert "<!-- page 4 blank -->" in small_text
    with pymupdf.open(FIXTURES / "pdf-small.pdf") as original:
        source_image = original.extract_image(original[1].get_image_info(xrefs=True)[0]["xref"])["image"]
    assert any(path.read_bytes() == source_image for path in (files[4].parent / "images").iterdir())
    if endpoint:
        assert all(rows[i]["status"] == "完成，有警告" for i in (1, 5, 6, 7))
        assert "outside.png" in rows[1]["message"] and "remote.png" in rows[1]["message"]
        assert "/epub.png" in rows[5]["message"] and "/epub.png" in rows[6]["message"]
        assert "/word.png" in rows[7]["message"]
    long_evidence = []
    if not short:
        long_pdf_rows = [i for i, row in enumerate(rows) if Path(row["source"]).name == "mixed_321.pdf"]
        assert len(long_pdf_rows) == 2
        for i in long_pdf_rows:
            text = files[i].read_text(encoding="utf-8")
            order = re.findall(r"<!-- page (\d+) (native|ocr) -->", text)
            assert [int(page) for page, _ in order] == list(range(1, 322))
            expected = 321 if "all-scan" in rows[i]["source"] else 12
            assert sum(mode == "ocr" for _, mode in order) == expected
            assets = list((files[i].parent / "images").glob("*.png"))
            assert len(assets) == expected
            compact = "".join(text.split())
            assert all(f"PROBE{number:03}" in compact for number in (299, 300, 301, 321))
            long_evidence.append({"result": str(files[i]), "pages": len(order), "ocr_pages": expected,
                                  "image_bytes": sum(path.stat().st_size for path in assets)})
    return long_evidence


def prove_path_observation(run):
    deliberately_read = run / "positive-file-read.png"
    deliberately_read.write_bytes((FIXTURES / "sample.png").read_bytes())
    observations = (run / "中文 来源" / "local.png", run / "outside.png", deliberately_read)
    for path in observations:
        os.utime(path, (946684800, path.stat().st_mtime))
    before = {path: path.stat().st_atime_ns for path in observations}
    deliberately_read.read_bytes()
    assert deliberately_read.stat().st_atime_ns > before.pop(deliberately_read), "NTFS positive read control failed"
    return before


def prove_network_disconnected():
    import socket

    for address in ("1.1.1.1", "223.5.5.5", "2606:4700:4700::1111"):
        try:
            with socket.create_connection((address, 443), timeout=2):
                raise AssertionError(f"External TCP still available at {address}")
        except OSError:
            continue
    for protocol, default in (("ipv4", b"0.0.0.0/0"), ("ipv6", b"::/0")):
        routes = subprocess.run(
            ["netsh", "interface", protocol, "show", "route"],
            capture_output=True, timeout=10, check=True,
        ).stdout
        assert default not in routes, f"Windows still has an {protocol} default route"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--short", action="store_true")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    if args.offline and args.short:
        parser.error("--offline requires all F1–F6 fixtures")
    exe, run = args.exe.resolve(strict=True), args.run.resolve()
    assert run.is_relative_to(ROOT / "build" / "qa") and not run.exists()
    run.mkdir(parents=True)
    hits = []
    server = None
    if not args.offline:
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path)
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.end_headers()
                self.wfile.write((FIXTURES / "sample.png").read_bytes())

            def log_message(self, *_):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        endpoint = f"http://127.0.0.1:{server.server_port}"
        from urllib.request import urlopen

        with urlopen(endpoint + "/self-check", timeout=5) as result:
            assert result.status == 200
    else:
        endpoint = None
        prove_network_disconnected()
    try:
        started = time.monotonic()
        spec, before = make_document_batch(run, endpoint, args.short)
        access_before = prove_path_observation(run) if endpoint else {}
        rows, pids = launch(exe, spec, run, timeout=240 if args.short else 880)
        access_evidence = {}
        for path, stamp in access_before.items():
            observed = path.stat().st_atime_ns > stamp
            access_evidence[path.name] = observed
            assert observed == (path.name == "local.png"), access_evidence
        long_evidence = verify_outputs(rows, before, spec, endpoint, args.short, run)
        if args.offline:
            prove_network_disconnected()
        assert hits == (["/self-check"] if server else []), hits
        evidence = {"exe_sha256": fingerprint(exe), "seconds": round(time.monotonic() - started, 2),
                    "source_and_existing_hashes_match": True, "external_requests_seen": hits,
                    "file_reads_observed": access_evidence, "long_pdfs": long_evidence,
                    "physical_network_mode": "offline (TCP and routes checked before and after)" if args.offline else "connected",
                    "tasks": len(rows), "observed_child_pids": pids}
        (run / "acceptance.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(evidence, ensure_ascii=False))
        return 0
    finally:
        if server:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    raise SystemExit(main())
