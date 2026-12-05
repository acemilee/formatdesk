"""PaddleOCR 文本识别适配器（运行在 envs/paddle 中）。

使用 PaddleOCR 3.x 的 ``predict`` 接口，默认 PP-OCRv6 检测+识别模型。
CPU 上显式关闭 MKLDNN：PaddlePaddle 3.3.1 的 oneDNN 推理路径在 PP-OCRv6
检测模型上会抛 ``ConvertPirAttribute2RuntimeAttribute not support``，
关闭后走普通 Paddle 推理正常。
"""

from __future__ import annotations

import time

from ocr_hub.adapters._base import as_bool, run_adapter


def _run(args):
    from paddleocr import PaddleOCR  # 延迟导入，避免参数解析阶段加载重依赖

    load_started = time.perf_counter()
    engine = PaddleOCR(
        lang=args.lang or "ch",
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        enable_mkldnn=as_bool(args.opts.get("mkldnn"), default=False),
    )
    load_ms = round((time.perf_counter() - load_started) * 1000.0, 1)

    infer_started = time.perf_counter()
    results = engine.predict(args.image)
    infer_ms = round((time.perf_counter() - infer_started) * 1000.0, 1)

    items = []
    model_name = ""
    for result in results:
        data = result.json if hasattr(result, "json") else result
        payload = data.get("res", data) if isinstance(data, dict) else {}
        model_name = model_name or str(payload.get("model_settings", {}).get("text_det_model_name", ""))
        texts = payload.get("rec_texts") or []
        scores = payload.get("rec_scores") or []
        polys = payload.get("rec_polys")
        if polys is None:
            polys = payload.get("rec_boxes")
        for index, text in enumerate(texts):
            item = {"type": "text", "text": str(text)}
            if index < len(scores):
                item["score"] = round(float(scores[index]), 4)
            if polys is not None and index < len(polys):
                item["box"] = [[round(float(v), 1) for v in point] for point in polys[index]]
            items.append(item)
        # 一张图只取第一页的识别结果
        break

    return {
        "model": model_name or "PaddleOCR 默认 PP-OCRv6_medium 检测+识别",
        "items": items,
        "timings": {"load_ms": load_ms, "infer_ms": infer_ms},
        "extra": {"result_count": len(results), "mkldnn": False},
    }


if __name__ == "__main__":
    run_adapter(
        _run,
        engine="paddleocr",
        kind="text",
        versions=("paddleocr", "paddlepaddle", "paddlex"),
    )
