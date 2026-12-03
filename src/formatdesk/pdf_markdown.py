"""PDF text and scan extraction based on the local streaming OCR probe."""

from importlib.util import find_spec
from contextlib import ExitStack
import json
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


def pdf_to_markdown(source: Path, target: Path, models: Path | None, emit, formula_tools=None):
    import pymupdf

    try:
        document = pymupdf.open(source)
    except (RuntimeError, ValueError) as exc:
        raise JobError("无法打开 PDF。请检查文件是否完整。", "input") from exc

    engine = None
    images_dir = target.parent / "images"
    saved = {}
    layout_engine = None
    items = []
    with ExitStack() as stack, document, target.open("w", encoding="utf-8", newline="\n") as stream:
        if not document.is_pdf or document.needs_pass or document.page_count == 0:
            raise JobError("PDF 没有可读页面或需要密码。请先在阅读器中检查。", "input")
        for number, page in enumerate(document, 1):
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
                        emit(f"已处理第 {number} / {document.page_count} 页", number * 100 // document.page_count)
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
                    emit(f"识别第 {number} / {document.page_count} 页", (number - 1) * 100 // document.page_count)
                    png = page.get_pixmap(dpi=150, alpha=False).tobytes("png")
                    if formula_tools:
                        from formatdesk import formulas
                        if layout_engine is None:
                            layout_engine = stack.enter_context(formulas.Inference(
                                formula_tools, "PP-DocLayout-S", target.parent.parent))
                        page_items, masked = formulas.locate(layout_engine, page, png, target.parent, number)
                        text = formulas.merge_lines(engine(masked), page_items).strip()
                        items.extend(page_items)
                    else:
                        recognized = engine(png)
                        text = "\n".join(recognized.txts or ()).strip()
                    if not text:
                        if page.get_pixmap(dpi=48, colorspace=pymupdf.csGRAY, alpha=False).is_unicolor:
                            stream.write(f"<!-- page {number} blank -->\n\n")
                            emit(f"已处理第 {number} / {document.page_count} 页", number * 100 // document.page_count)
                            continue
                        raise JobError(f"第 {number} 页未识别出文字。请检查原页清晰度。", "ocr", number)
                    if scan_overlay and not any(c.isalpha() for c in text):
                        raise JobError(f"第 {number} 页只识别到页码或数字，无法确认正文。请检查扫描质量。", "ocr", number)
                    method = "ocr"
                    links = scan_images(pymupdf, document, page, visible_images, png, images_dir, number, saved)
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
                emit(f"已处理第 {number} / {document.page_count} 页", number * 100 // document.page_count)
            except JobError:
                raise
            except (OSError, ValueError, RuntimeError) as exc:
                raise JobError(f"第 {number} 页无法完成转换。{exc}", "pdf_page", number) from exc
    if formula_tools:
        from formatdesk import formulas
        manifest = dict(version=1, source_sha256=formulas.fingerprint(source), md=target.name,
                        md_sha256=formulas.fingerprint(target), items=items, coordinates="rotated page points",
                        layout=layout_engine.identity if layout_engine else None)
        (target.parent / formulas.MANIFEST).write_text(json.dumps(manifest, indent=2), "utf8")
    return ()


def write_original(directory, saved, xref, data, stem):
    if xref not in saved:
        directory.mkdir(exist_ok=True)
        name = f"{stem}.{data['ext']}"
        (directory / name).write_bytes(data["image"])
        saved[xref] = name
    return saved[xref]


def scan_images(pymupdf, document, page, images, png, directory, number, saved):
    # An embedded bitmap alone cannot reproduce a visible page number, annotation or drawing.
    visible_ops = [kind for kind, _ in page.get_bboxlog() if kind != "ignore-text"]
    if len(images) == 1 and page.rotation == 0 and visible_ops == ["fill-image"] and not page.first_annot:
        img = images[0]
        width, skew_y, skew_x, height, _, _ = img["transform"]
        cover = page.rect & pymupdf.Rect(img["bbox"])
        matching_canvas = abs(page.rect.get_area() - cover.get_area()) <= .01 * page.rect.get_area()
        aspect = img["width"] / img["height"]
        if img["xref"] and matching_canvas and width > 0 and height > 0 and abs(skew_x) + abs(skew_y) < .01 and abs(width / height - aspect) < .015:
            data = document.extract_image(img["xref"])
            if data and data["ext"] in IMAGE_TYPES and not data.get("smask"):
                return [write_original(directory, saved, img["xref"], data, f"page-{number}")]
    directory.mkdir(exist_ok=True)
    name = f"page-{number}.png"
    (directory / name).write_bytes(png)
    return [name]
