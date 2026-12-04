"""版面检测适配器：在整页图片上定位公式区域并裁剪（运行在 envs/paddle 中）。

为什么要单独一个适配器：PP-FormulaNet / Texo / pix2tex 都只接受"一张图 = 一个
公式"，无法直接吃整页。为了让四个公式引擎在同一批裁剪上比较，先用 PaddleX 的
``PP-DocLayout_plus-L`` 统一检测 ``formula`` 区域并裁剪，再把同一批裁剪图分别
喂给四个引擎。

输出 ``items`` 每项包含 ``region_id``、``score``、``box``（页图坐标）与
``crop``（裁剪 PNG 绝对路径）；按阅读顺序（先上后下、同一行先左后右）排列。
"""

from __future__ import annotations

import time
from pathlib import Path

from ocr_hub.adapters._base import run_adapter

# 只识别真正的公式区域；formula_number 是"(3-1)"这类编号，不属于公式本体
_FORMULA_LABELS = {"formula"}


def _reading_order(box: dict) -> tuple[float, float]:
    """阅读顺序排序键：按行分组（纵向 20px 容差），再按 x 从左到右。"""
    x1, y1, _x2, _y2 = (float(v) for v in box["coordinate"])
    return (round(y1 / 20.0), x1)


def _load_image(path: str):
    """优先用 Pillow，缺失时退回 OpenCV（Paddle 环境两者至少有一个）。"""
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

    if not args.out_dir:
        raise SystemExit("formula_regions 需要 --out-dir 指定裁剪输出目录")
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    pad = int(args.opts.get("pad", "10"))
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
    boxes = [box for box in layout.get("boxes") or [] if box.get("label") in _FORMULA_LABELS]
    boxes.sort(key=_reading_order)

    image, mode = _load_image(str(args.image))
    width, height = (image.size if mode == "PIL" else (image.shape[1], image.shape[0]))
    stem = Path(args.image).stem

    items = []
    for index, box in enumerate(boxes, 1):
        x1, y1, x2, y2 = (float(v) for v in box["coordinate"])
        crop_box = (
            max(0, int(round(x1)) - pad),
            max(0, int(round(y1)) - pad),
            min(width, int(round(x2)) + pad),
            min(height, int(round(y2)) + pad),
        )
        if crop_box[2] <= crop_box[0] or crop_box[3] <= crop_box[1]:
            continue
        region_id = f"{stem}-f{index:02d}"
        crop_path = out_dir / f"{region_id}.png"
        _save(_crop(image, mode, crop_box), mode, crop_path)
        items.append(
            {
                "type": "region",
                "label": "formula",
                "region_id": region_id,
                "score": round(float(box.get("score") or 0.0), 4),
                "box": [round(v, 1) for v in crop_box],
                "crop": str(crop_path),
            }
        )

    return {
        "model": "PP-DocLayout_plus-L",
        "items": items,
        "timings": {"load_ms": load_ms, "infer_ms": infer_ms},
        "extra": {"page_size": [width, height], "layout_boxes": len(layout.get("boxes") or [])},
        "device": "cpu",
    }


if __name__ == "__main__":
    run_adapter(
        _run,
        engine="formula-regions",
        kind="region",
        versions=("paddleocr", "paddlepaddle", "paddlex"),
    )
