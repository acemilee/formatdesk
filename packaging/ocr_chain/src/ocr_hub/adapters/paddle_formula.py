"""PP-FormulaNet 公式识别适配器（运行在 envs/paddle 中）。

使用 PaddleOCR 3.x 的 ``FormulaRecognitionPipeline``，通过
``formula_recognition_model_name`` 指定 ``PP-FormulaNet_plus-S`` 或
``PP-FormulaNet_plus-M``。默认按"整图即单个公式"识别；加
``--opt layout_detection=true`` 可先做版面检测再逐个公式识别。
"""

from __future__ import annotations

import time

from ocr_hub.adapters._base import as_bool, run_adapter

_DEFAULT_MODEL = "PP-FormulaNet_plus-S"


def _run(args):
    from paddleocr import FormulaRecognitionPipeline  # 延迟导入，重依赖

    model_name = args.model or _DEFAULT_MODEL
    use_layout = as_bool(args.opts.get("layout_detection"), default=False)
    # 默认关闭文档方向分类/去扭曲预处理：公式截图不需要，且会多加载两个模型
    use_doc_preprocessor = as_bool(args.opts.get("doc_preprocessor"), default=False)

    load_started = time.perf_counter()
    pipeline = FormulaRecognitionPipeline(
        formula_recognition_model_name=model_name,
        use_layout_detection=use_layout,
        use_doc_orientation_classify=use_doc_preprocessor,
        use_doc_unwarping=use_doc_preprocessor,
        enable_mkldnn=False,
    )
    load_ms = round((time.perf_counter() - load_started) * 1000.0, 1)

    infer_started = time.perf_counter()
    results = pipeline.predict(args.image)
    infer_ms = round((time.perf_counter() - infer_started) * 1000.0, 1)

    items = []
    for result in results:
        data = result.json if hasattr(result, "json") else result
        payload = data.get("res", data) if isinstance(data, dict) else {}
        for entry in payload.get("formula_res_list") or []:
            formula = entry.get("rec_formula") if isinstance(entry, dict) else entry
            if not formula:
                continue
            item = {"type": "formula", "latex": str(formula)}
            if isinstance(entry, dict) and entry.get("formula_region_id") is not None:
                item["region_id"] = entry["formula_region_id"]
            items.append(item)
        # 兼容单公式返回结构（rec_formula 直接在 res 下）
        if not items and payload.get("rec_formula"):
            formula = payload["rec_formula"]
            for text in [formula] if isinstance(formula, str) else formula:
                items.append({"type": "formula", "latex": str(text)})

    return {
        "model": model_name,
        "items": items,
        "timings": {"load_ms": load_ms, "infer_ms": infer_ms},
        "extra": {"layout_detection": use_layout, "result_count": len(results)},
    }


if __name__ == "__main__":
    run_adapter(
        _run,
        engine="ppformulanet",
        kind="formula",
        versions=("paddleocr", "paddlepaddle", "paddlex"),
    )
