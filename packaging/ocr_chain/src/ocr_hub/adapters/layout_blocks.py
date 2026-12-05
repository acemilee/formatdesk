"""整页版面块检测适配器（运行在 envs/paddle 中）。

与 ``formula_regions`` 的区别：那个适配器只保留 ``formula`` 标签并裁剪公式图；
本适配器把 ``PP-DocLayout_plus-L`` 检出的**全部**版面块（正文段落、标题、页眉、
页码、公式、公式编号等）原样输出，供 M1 流水线做阅读顺序、文本分组与公式编号
归属。公式与公式编号块同时裁剪出图片，供后续引擎识别。

输出 ``items`` 每项：``label``、``score``、``box``（原始坐标）、``crop``（仅
formula / formula_number 有裁剪路径）、``region_id``；``extra.layout_boxes``
保留全部原始框，``extra.page_size`` 为页图尺寸。
"""

from __future__ import annotations

import time
from pathlib import Path

from ocr_hub.adapters._base import run_adapter

# 需要落盘裁剪图的标签
_CROP_LABELS = {"formula", "formula_number"}


def _reading_order(box: dict) -> tuple[float, float]:
    x1, y1, _x2, _y2 = (float(v) for v in box["coordinate"])
    return (round(y1 / 20.0), x1)


def _load_image(path: str):
    try:
        from PIL import Image

        return Image.open(path).convert("RGB"), "PIL"
    except ImportError:  # pragma: no cover - 环境差异
        import cv2

        image = cv2.imread(path)
        if image is None:
            raise RuntimeError(f"无法读取图片: {path}")
        return cv2.cvtColor(image, cv2.COLOR_BGR2RGB), "cv2"


def _crop(image, mode: str, box: tuple[int, int, int, int]):
    if mode == "PIL":
        return image.crop(box)
    x1, y1, x2, y2 = box
    return image[y1:y2, x1:x2]


def _save(crop, mode: str, path: Path) -> None:
    if mode == "PIL":
        crop.save(path)
        return
    import cv2

    cv2.imwrite(str(path), cv2.cvtColor(crop, cv2.COLOR_RGB2BGR))


def _run(args):
    from paddleocr import FormulaRecognitionPipeline  # 延迟导入，重依赖

    out_dir = None
    if args.out_dir:
        out_dir = Path(args.out_dir).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)

    pad = int(args.opts.get("pad", "4"))
    load_started = time.perf_counter()
    pipeline = FormulaRecognitionPipeline(
        # 只为触发版面子模型；公式识别结果本适配器不用
        formula_recognition_model_name=args.opts.get("formula_model", "PP-FormulaNet_plus-S"),
        use_layout_detection=True,
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        enable_mkldnn=False,
    )
    load_ms = round((time.perf_counter() - load_started) * 1000.0, 1)

    infer_started = time.perf_counter()
    results = pipeline.predict(str(args.image))
    infer_ms = round((time.perf_counter() - infer_started) * 1000.0, 1)

    payload = {}
    for result in results:
        data = result.json if hasattr(result, "json") else result
        payload = data.get("res", data) if isinstance(data, dict) else {}
        break

    layout = payload.get("layout_det_res") or {}
    raw_boxes = list(layout.get("boxes") or [])
    raw_boxes.sort(key=_reading_order)

    image, mode = _load_image(str(args.image))
    width, height = (image.size if mode == "PIL" else (image.shape[1], image.shape[0]))
    stem = Path(args.image).stem

    items = []
    for index, box in enumerate(raw_boxes, 1):
        label = str(box.get("label") or "unknown")
        x1, y1, x2, y2 = (float(v) for v in box["coordinate"])
        item = {
            "type": "block",
            "label": label,
            "region_id": f"{stem}-b{index:02d}",
            "score": round(float(box.get("score") or 0.0), 4),
            "box": [round(x1, 1), round(y1, 1), round(x2, 1), round(y2, 1)],
        }
        if label in _CROP_LABELS and out_dir is not None:
            crop_box = (
                max(0, int(round(x1)) - pad),
                max(0, int(round(y1)) - pad),
                min(width, int(round(x2)) + pad),
                min(height, int(round(y2)) + pad),
            )
            if crop_box[2] > crop_box[0] and crop_box[3] > crop_box[1]:
                crop_path = out_dir / f"{item['region_id']}.png"
                _save(_crop(image, mode, crop_box), mode, crop_path)
                item["crop"] = str(crop_path)
                item["crop_box"] = [int(v) for v in crop_box]
        items.append(item)

    return {
        "model": "PP-DocLayout_plus-L",
        "items": items,
        "timings": {"load_ms": load_ms, "infer_ms": infer_ms},
        "extra": {
            "page_size": [width, height],
            "layout_boxes": len(raw_boxes),
            "labels": sorted({str(b.get("label") or "unknown") for b in raw_boxes}),
        },
        "device": "cpu",
    }


if __name__ == "__main__":
    run_adapter(
        _run,
        engine="layout-blocks",
        kind="region",
        versions=("paddleocr", "paddlepaddle", "paddlex"),
    )
