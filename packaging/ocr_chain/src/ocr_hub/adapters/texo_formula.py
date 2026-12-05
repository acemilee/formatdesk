"""Texo（alephpi/Texo，20M 公式识别模型）适配器（运行在 envs/texo 中）。

Texo 是 PP-FormulaNet-S 的蒸馏版，权重来自 HuggingFace ``alephpi/FormulaNet``。
推理遵循上游 demo.ipynb：``VisionEncoderDecoderModel.from_pretrained`` +
``EvalMERImageProcessor``（内部已完成去白边、缩放到 384x384 并居中补边、
灰度归一化）+ ``generate`` + ``batch_decode``。

注意：``config.json`` 里 encoder 的 model_type 是 ``my_hgnetv2``，必须先
import ``texo.model.formulanet``（其依赖链会执行 ``AutoConfig.register``），
否则 ``from_pretrained`` 无法解析编码器配置。
"""

from __future__ import annotations

import time

from ocr_hub.adapters._base import run_adapter
from ocr_hub.paths import resolve

_DEFAULT_MODEL_DIR = resolve("models", "texo")


def _run(args):
    import torch
    from PIL import Image
    from transformers import AutoTokenizer, VisionEncoderDecoderModel

    # 触发 HF AutoConfig/AutoModel 注册（my_hgnetv2），顺序必须在 from_pretrained 之前
    from texo.model.formulanet import FormulaNet  # noqa: F401
    from texo.data.processor import EvalMERImageProcessor

    model_dir = args.model_dir or str(_DEFAULT_MODEL_DIR)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    load_started = time.perf_counter()
    model = VisionEncoderDecoderModel.from_pretrained(model_dir)
    tokenizer = AutoTokenizer.from_pretrained(model_dir)
    image_processor = EvalMERImageProcessor(image_size={"width": 384, "height": 384})
    model.to(device)
    model.eval()
    load_ms = round((time.perf_counter() - load_started) * 1000.0, 1)

    image = Image.open(args.image)
    if image.mode != "RGB":
        image = image.convert("RGB")
    pixel_values = image_processor(image).unsqueeze(0).to(device)

    infer_started = time.perf_counter()
    with torch.inference_mode():
        outputs = model.generate(pixel_values=pixel_values, max_length=args.max_length)
    latex = tokenizer.batch_decode(outputs, skip_special_tokens=True)[0]
    infer_ms = round((time.perf_counter() - infer_started) * 1000.0, 1)

    return {
        "model": "alephpi/FormulaNet (Texo, distilled from PP-FormulaNet-S)",
        "device": str(device),
        "items": [{"type": "formula", "latex": latex}],
        "timings": {"load_ms": load_ms, "infer_ms": infer_ms},
        "extra": {"model_dir": model_dir, "image_size": [384, 384]},
    }


if __name__ == "__main__":
    run_adapter(
        _run,
        engine="texo",
        kind="formula",
        versions=("torch", "transformers", "texo"),
    )
