"""引擎清单：部署了哪些模型、各自跑在哪个虚拟环境、用哪个适配器。

新增引擎只需要在这里加一条 :class:`EngineSpec` 并实现对应适配器模块。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

# Paddle 系引擎共享的缓存/下载配置（模型统一落在仓库 models/ 下）
_PADDLE_ENV: Mapping[str, str] = {
    "PADDLE_PDX_CACHE_HOME": "{root}/models/paddlex",
    "PADDLE_PDX_MODEL_SOURCE": "bos",
    "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK": "True",
}


@dataclass(frozen=True)
class EngineSpec:
    """一个可运行 OCR 引擎的静态描述。"""

    engine_id: str
    display_name: str
    kind: str  # "text"（整页/文本行识别）或 "formula"（公式 -> LaTeX）
    venv: str  # envs/ 下的环境名
    adapter: str  # ocr_hub.adapters 下的模块名
    default_sample: str  # 相对仓库根的默认测试图
    adapter_args: tuple[tuple[str, str], ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    notes: str = ""


ENGINES: dict[str, EngineSpec] = {
    "paddleocr": EngineSpec(
        engine_id="paddleocr",
        display_name="PaddleOCR 3.x（PP-OCRv6 文本识别）",
        kind="text",
        venv="paddle",
        adapter="paddle_ocr",
        default_sample="assets/samples/text/zh_en_mixed.png",
        env=_PADDLE_ENV,
        notes="PaddleOCR 3.7.0 / PaddlePaddle 3.3.1 CPU；默认 PP-OCRv6_medium 检测+识别",
    ),
    "ppformulanet-plus-s": EngineSpec(
        engine_id="ppformulanet-plus-s",
        display_name="PP-FormulaNet_plus-S（公式识别）",
        kind="formula",
        venv="paddle",
        adapter="paddle_formula",
        default_sample="assets/samples/formula/formula_quadratic.png",
        adapter_args=(("--model", "PP-FormulaNet_plus-S"),),
        env=_PADDLE_ENV,
        notes="PaddleOCR 公式识别流水线，单图单公式模式",
    ),
    "ppformulanet-plus-m": EngineSpec(
        engine_id="ppformulanet-plus-m",
        display_name="PP-FormulaNet_plus-M（公式识别）",
        kind="formula",
        venv="paddle",
        adapter="paddle_formula",
        default_sample="assets/samples/formula/formula_integral.png",
        adapter_args=(("--model", "PP-FormulaNet_plus-M"),),
        env=_PADDLE_ENV,
        notes="PaddleOCR 公式识别流水线，单图单公式模式",
    ),
    "rapidocr": EngineSpec(
        engine_id="rapidocr",
        display_name="RapidOCR 3.x（PP-OCRv6 ONNX 文本识别）",
        kind="text",
        venv="rapidocr",
        adapter="rapid_ocr",
        default_sample="assets/samples/text/zh_en_mixed.png",
        notes="RapidOCR 3.10.0 + onnxruntime CPU，模型随 wheel 内置",
    ),
    "texo": EngineSpec(
        engine_id="texo",
        display_name="Texo（20M 轻量公式识别）",
        kind="formula",
        venv="texo",
        adapter="texo_formula",
        default_sample="assets/samples/formula/formula_integral.png",
        adapter_args=(("--model-dir", "{root}/models/texo"),),
        env={
            "HF_ENDPOINT": "https://hf-mirror.com",
            "HF_HUB_OFFLINE": "1",
            "TOKENIZERS_PARALLELISM": "false",
        },
        notes="alephpi/Texo 权重（80MB safetensors），torch CPU 推理",
    ),
    "pix2tex": EngineSpec(
        engine_id="pix2tex",
        display_name="pix2tex / LaTeX-OCR",
        kind="formula",
        venv="pix2tex",
        adapter="pix2tex_formula",
        default_sample="assets/samples/formula/upstream/upstream_single_line_1.png",
        adapter_args=(("--weights", "{root}/models/pix2tex/weights.pth"),),
        env={"HF_ENDPOINT": "https://hf-mirror.com"},
        notes="pix2tex 0.1.4，权重 weights.pth（约 102MB）；对真实 LaTeX 渲染图效果好，mathtext 合成图属分布外输入",
    ),
}


def get(engine_id: str) -> EngineSpec:
    """按 id 取引擎描述，未知 id 抛 :class:`KeyError`。"""
    try:
        return ENGINES[engine_id]
    except KeyError as exc:
        known = ", ".join(ENGINES)
        raise KeyError(f"未知引擎 {engine_id!r}，可选：{known}") from exc
