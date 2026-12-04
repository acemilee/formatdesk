"""RapidOCR 文本识别适配器（运行在 envs/rapidocr 中）。

RapidOCR 3.x 的模型（PP-OCRv6 det/rec + cls 的 ONNX）随 wheel 一起安装，
无需额外下载；推理后端为 onnxruntime CPU。
"""

from __future__ import annotations

import time

from ocr_hub.adapters._base import run_adapter


def _label(value) -> str:
    """枚举取 .value（PP-OCRv6 / small），普通值原样转字符串。"""
    return str(getattr(value, "value", value))


def _model_label(engine) -> str:
    """从引擎配置里读默认模型名，读不到就退回通用描述。"""
    try:
        det = engine.cfg.Det
        rec = engine.cfg.Rec
        return (
            f"{_label(det.ocr_version)}_{_label(det.model_type)}_det + "
            f"{_label(rec.ocr_version)}_{_label(rec.model_type)}_rec (ONNX)"
        )
    except Exception:  # pragma: no cover - 配置结构变化时兜底
        return "RapidOCR 内置 PP-OCRv6 ONNX 模型"


def _run(args):
    from rapidocr import RapidOCR  # 延迟导入

    load_started = time.perf_counter()
    engine = RapidOCR(params={"Global.log_level": "warning"})
    load_ms = round((time.perf_counter() - load_started) * 1000.0, 1)

    infer_started = time.perf_counter()
    output = engine(args.image)
    infer_ms = round((time.perf_counter() - infer_started) * 1000.0, 1)

    items = []
    texts = getattr(output, "txts", None) or []
    scores = getattr(output, "scores", None) or []
    boxes = getattr(output, "boxes", None)
    for index, text in enumerate(texts):
        item = {"type": "text", "text": str(text)}
        if index < len(scores):
            item["score"] = round(float(scores[index]), 4)
        if boxes is not None and index < len(boxes):
            item["box"] = [[round(float(v), 1) for v in point] for point in boxes[index]]
        items.append(item)

    elapse = getattr(output, "elapse", None)
    return {
        "model": _model_label(engine),
        "items": items,
        "timings": {"load_ms": load_ms, "infer_ms": infer_ms},
        "extra": {"rapidocr_elapse_s": round(float(elapse), 4) if elapse else None},
    }


if __name__ == "__main__":
    run_adapter(
        _run,
        engine="rapidocr",
        kind="text",
        versions=("rapidocr", "onnxruntime"),
    )
