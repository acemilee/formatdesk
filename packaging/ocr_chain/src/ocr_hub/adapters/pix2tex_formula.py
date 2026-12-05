"""pix2tex / LaTeX-OCR 适配器（运行在 envs/pix2tex 中）。

pix2tex 的 ``LatexOCR`` 通过 ``arguments`` 注入配置：``config``（包内
settings/config.yaml）、``checkpoint``（weights.pth）、``no_cuda``、
``no_resize``。weights 默认位于包目录的 checkpoints/ 下，不存在时会触发
联网下载，这里显式指向仓库 models/pix2tex/weights.pth。

必须传 ``argparse.Namespace`` 而不是 ``Munch``：pix2tex 0.1.4 内部用
``self.args.update(**vars(arguments))`` 合并参数，而 Munch 把键存在 dict
里、``vars()`` 取到的是空的 ``__dict__``，传 Munch 等于所有参数都被丢弃
（checkpoint 回落为包内默认值，于是联网下载并超时）。

注意：pix2tex 0.1.4 与 Texo 的 albumentations 版本互斥，故独占一个环境。
pix2tex 在真实 LaTeX 渲染的公式图上效果好，对 matplotlib mathtext 生成的
合成图（字重/抗锯齿不同）属于分布外输入，输出质量明显下降。
"""

from __future__ import annotations

import time
from pathlib import Path

from ocr_hub.adapters._base import run_adapter
from ocr_hub.paths import resolve

_DEFAULT_WEIGHTS = resolve("models", "pix2tex", "weights.pth")


def _run(args):
    import argparse

    from PIL import Image
    from pix2tex.cli import LatexOCR

    weights = str(Path(args.weights or _DEFAULT_WEIGHTS).resolve())
    model_args = argparse.Namespace(
        config="settings/config.yaml",
        checkpoint=weights,
        no_cuda=True,
        no_resize=False,
    )
    load_started = time.perf_counter()
    model = LatexOCR(model_args)
    load_ms = round((time.perf_counter() - load_started) * 1000.0, 1)

    image = Image.open(args.image)
    if image.mode != "RGB":
        image = image.convert("RGB")

    infer_started = time.perf_counter()
    latex = model(image)
    infer_ms = round((time.perf_counter() - infer_started) * 1000.0, 1)

    return {
        "model": "pix2tex / LaTeX-OCR (weights.pth)",
        "items": [{"type": "formula", "latex": latex}],
        "timings": {"load_ms": load_ms, "infer_ms": infer_ms},
        "extra": {"weights": weights},
    }


if __name__ == "__main__":
    run_adapter(
        _run,
        engine="pix2tex",
        kind="formula",
        versions=("pix2tex", "torch", "transformers"),
    )
