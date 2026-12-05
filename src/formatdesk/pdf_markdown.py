"""PDF text and scan extraction based on the local streaming OCR probe."""

from importlib.util import find_spec
from pathlib import Path
from urllib.parse import quote

from formatdesk.tasks import JobError


OCR_FILES = {
    "Det.model_path": "PP-OCRv6_det_small.onnx",
    "Cls.model_path": "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
    "Rec.model_path": "PP-OCRv6_rec_small.onnx",
}
IMAGE_TYPES = {"png", "jpg", "jpeg", "gif", "bmp", "webp"}


def default_model_dir() -> Path | None:
    import sys

    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "rapidocr" / "models"
    spec = find_spec("rapidocr")
    return Path(spec.origin).parent / "models" if spec and spec.origin else None


def pdf_to_markdown(source: Path, target: Path, models: Path | None, emit, page_range=None):
    import pymupdf

    from formatdesk.tasks import page_numbers, resolve_page_ranges

    warnings: list[str] = []
    try:
        document = pymupdf.open(source)
    except (RuntimeError, ValueError) as exc:
        raise JobError("无法打开 PDF。请检查文件是否完整。", "input") from exc

    engine = None
    images_dir = target.parent / "images"
    saved = {}
    with document, target.open("w", encoding="utf-8", newline="\n") as stream:
        if not document.is_pdf or document.needs_pass or document.page_count == 0:
            raise JobError("PDF 没有可读页面或需要密码。请先在阅读器中检查。", "input")
        try:
            resolved = resolve_page_ranges(page_range, document.page_count) if page_range else None
        except ValueError as exc:
            raise JobError(str(exc), "input") from exc
        selected = page_numbers(resolved, document.page_count)
        total = len(selected)
        for done, number in enumerate(selected, 1):
            page = document[number - 1]
            try:
                text = page.get_text(sort=True).strip()
                visible_images = page.get_image_info(xrefs=True)
                # Number-only text is common on scanned books with a page-number overlay.
                significant = "".join(c for c in text if c.isalnum() and not c.isdigit())
                scan_overlay = any(
                    (page.rect & pymupdf.Rect(img["bbox"])).get_area() >= .75 * page.rect.get_area()
                    for img in visible_images
                ) and len(significant) < 12
                if not text or scan_overlay:
                    if not visible_images and page.get_pixmap(dpi=24, colorspace=pymupdf.csGRAY, alpha=False).is_unicolor:
                        stream.write(f"<!-- page {number} blank -->\n\n")
                        emit(f"已处理第 {number} / {document.page_count} 页", done * 100 // total)
                        continue
                    if engine is None:
                        from formatdesk.resources import local_path

                        try:
                            base = local_path(models) if models else None
                            files = {k: local_path(base / v) for k, v in OCR_FILES.items()} if base else {}
                        except JobError:
                            files = {}
                        if not files or not all(p.is_file() for p in files.values()):
                            raise JobError(f"第 {number} 页需要 OCR，未找到全部模型。请在工具设置中指定模型目录。", "dependency", number)
                        emit(f"为第 {number} 页加载 OCR 模型", None)
                        from rapidocr import RapidOCR

                        engine = RapidOCR(params={k: str(v) for k, v in files.items()} | {
                            "Global.log_level": "error",
                            "EngineConfig.onnxruntime.intra_op_num_threads": 4,
                            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                            "EngineConfig.onnxruntime.use_cuda": False,
                        })
                    emit(f"识别第 {number} / {document.page_count} 页", (done - 1) * 100 // total)
                    png = page.get_pixmap(dpi=150, alpha=False).tobytes("png")
                    recognized = engine(png)
                    text = "\n".join(recognized.txts or ()).strip()
                    if not text:
                        if page.get_pixmap(dpi=48, colorspace=pymupdf.csGRAY, alpha=False).is_unicolor:
                            stream.write(f"<!-- page {number} blank -->\n\n")
                            emit(f"已处理第 {number} / {document.page_count} 页", done * 100 // total)
                            continue
                        raise JobError(f"第 {number} 页未识别出文字。请检查原页清晰度。", "ocr", number)
                    if scan_overlay and not any(c.isalpha() for c in text):
                        raise JobError(f"第 {number} 页只识别到页码或数字，无法确认正文。请检查扫描质量。", "ocr", number)
                    method = "ocr"
                    # A scanned page's whole bitmap is not document content: the
                    # Markdown keeps the recognized text only.
                    links = []
                else:
                    method = "native"
                    links = []
                    for idx, image in enumerate(visible_images, 1):
                        xref = image["xref"]
                        data = document.extract_image(xref) if xref else None
                        if data and data["ext"] in IMAGE_TYPES:
                            links.append(write_original(images_dir, saved, xref, data, f"page-{number}-image-{idx}"))
                        else:
                            bounds = page.rect & pymupdf.Rect(image["bbox"])
                            if bounds.is_empty:
                                continue
                            name = f"page-{number}-image-{idx}.png"
                            images_dir.mkdir(exist_ok=True)
                            page.get_pixmap(dpi=150, clip=bounds, alpha=False).save(images_dir / name)
                            links.append(name)
                stream.write(f"<!-- page {number} {method} -->\n\n{text}\n\n")
                for idx, name in enumerate(links, 1):
                    stream.write(f"![第 {number} 页图 {idx}](images/{quote(name)})\n\n")
                emit(f"已处理第 {number} / {document.page_count} 页", done * 100 // total)
            except JobError:
                raise
            except (OSError, ValueError, RuntimeError) as exc:
                raise JobError(f"第 {number} 页无法完成转换。{exc}", "pdf_page", number) from exc
    return tuple(warnings)


def write_original(directory, saved, xref, data, stem):
    if xref not in saved:
        directory.mkdir(exist_ok=True)
        name = f"{stem}.{data['ext']}"
        (directory / name).write_bytes(data["image"])
        saved[xref] = name
    return saved[xref]
