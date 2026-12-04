"""Texo 批量识别适配器（运行在 envs/texo 中）：一次加载处理多张公式裁剪图。

与 ``formula_batch`` 对应，避免逐图起进程重复加载 torch/模型。manifest 同为
``[{"id": "...", "image": "..."}]``；``--opt sr=fsrcnn_x2|...`` 可先做轻量超分
（T0-1 实验用，权重在 ``models/sr/``，缺失时报错）。
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from ocr_hub.adapters._base import run_adapter
from ocr_hub.paths import resolve

_DEFAULT_MODEL_DIR = resolve("models", "texo")
_SR_DIR = resolve("models", "sr")
SR_RE = re.compile(r"^(fsrcnn|espcn)_x([23])$")


def _read_manifest(path: str) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("items") or []
    if not isinstance(data, list):
        raise SystemExit(f"manifest 需要数组或 {{'items': [...]}}，收到: {type(data).__name__}")
    entries = []
    for index, entry in enumerate(data):
        image = entry.get("image") if isinstance(entry, dict) else None
        if not image:
            raise SystemExit(f"manifest 第 {index} 项缺少 image")
        entries.append({"id": str(entry.get("id") or f"item-{index:03d}"), "image": str(image)})
    return entries


class _SuperRes:
    def __init__(self, kind: str, models_dir: Path = _SR_DIR):
        self.kind = (kind or "none").strip().lower()
        self.upsampler = None
        self.cv2 = None
        if self.kind in {"", "none"}:
            self.kind = "none"
            return
        match = SR_RE.match(self.kind)
        if not match:
            raise SystemExit(f"未知超分参数 {kind!r}；支持 none/fsrcnn_x2/fsrcnn_x3/espcn_x2/espcn_x3")
        algo, scale = match.group(1), int(match.group(2))
        model_path = models_dir / f"{algo.upper()}_x{scale}.pb"
        if not model_path.is_file():
            raise SystemExit(
                f"找不到超分权重 {model_path}；先运行 pwsh -NoProfile -File scripts/download_sr_models.ps1"
            )
        import cv2

        self.cv2 = cv2
        self.upsampler = cv2.dnn_superres.DnnSuperResImpl_create()
        self.upsampler.readModel(str(model_path))
        self.upsampler.setModel(algo, scale)

    @property
    def active(self) -> bool:
        return self.upsampler is not None

    def apply(self, image_path: str, out_dir: Path) -> str:
        if not self.active:
            return image_path
        image = self.cv2.imread(str(image_path), self.cv2.IMREAD_UNCHANGED)
        if image is None:
            raise SystemExit(f"读不了图像 {image_path}")
        if image.ndim == 2:
            image = self.cv2.cvtColor(image, self.cv2.COLOR_GRAY2BGR)
        upscaled = self.upsampler.upsample(image)
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"{Path(image_path).stem}__{self.kind}.png"
        self.cv2.imwrite(str(out_path), upscaled)
        return str(out_path)


def _run(args):
    import torch
    from PIL import Image
    from transformers import AutoTokenizer, VisionEncoderDecoderModel

    # 触发 HF AutoConfig/AutoModel 注册（my_hgnetv2），顺序必须在 from_pretrained 之前
    from texo.model.formulanet import FormulaNet  # noqa: F401
    from texo.data.processor import EvalMERImageProcessor

    manifest_path = args.opts.get("manifest")
    if not manifest_path:
        raise SystemExit("texo_batch 需要 --opt manifest=<path>")
    entries = _read_manifest(manifest_path)
    sr = _SuperRes(args.opts.get("sr", "none"))

    model_dir = args.model_dir or str(_DEFAULT_MODEL_DIR)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    load_started = time.perf_counter()
    model = VisionEncoderDecoderModel.from_pretrained(model_dir)
    tokenizer = AutoTokenizer.from_pretrained(model_dir)
    image_processor = EvalMERImageProcessor(image_size={"width": 384, "height": 384})
    model.to(device)
    model.eval()
    load_ms = round((time.perf_counter() - load_started) * 1000.0, 1)

    sr_dir = Path(args.opts.get("sr-dir") or (Path(manifest_path).parent / "sr"))
    items = []
    infer_total = 0.0
    for entry in entries:
        started = time.perf_counter()
        item = {"type": "formula", "id": entry["id"], "image": entry["image"], "sr": sr.kind}
        try:
            image_path = sr.apply(entry["image"], sr_dir)
            image = Image.open(image_path)
            if image.mode != "RGB":
                image = image.convert("RGB")
            pixel_values = image_processor(image).unsqueeze(0).to(device)
            with torch.inference_mode():
                outputs = model.generate(pixel_values=pixel_values, max_length=args.max_length)
            latex = tokenizer.batch_decode(outputs, skip_special_tokens=True)[0]
            item.update({"ok": bool(latex), "latex": latex})
            if not latex:
                item["error"] = "empty formula result"
        except Exception as exc:  # noqa: BLE001 - 单张失败不影响批内其他图
            item.update({"ok": False, "latex": "", "error": f"{type(exc).__name__}: {exc}"})
        elapsed = round((time.perf_counter() - started) * 1000.0, 1)
        item["elapsed_ms"] = elapsed
        infer_total += elapsed
        items.append(item)

    failed = sum(1 for item in items if not item["ok"])
    return {
        "model": "alephpi/FormulaNet (Texo, distilled from PP-FormulaNet-S)",
        "items": items,
        "timings": {"load_ms": load_ms, "total_infer_ms": round(infer_total, 1)},
        "extra": {
            "count": len(items),
            "failed": failed,
            "manifest": str(Path(manifest_path).resolve()),
            "sr": sr.kind,
            "model_dir": model_dir,
        },
        "device": str(device),
    }


if __name__ == "__main__":
    run_adapter(
        _run,
        engine="texo-batch",
        kind="formula",
        versions=("torch", "transformers", "texo"),
    )
