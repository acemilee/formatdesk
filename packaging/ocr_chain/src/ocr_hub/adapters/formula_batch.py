"""公式批量识别适配器：一次进程内加载一个公式模型，处理多张裁剪图。

为什么需要：公式引擎每张图单独起进程要重复加载模型（plus-M 约 5 s 加载 +
1–3 s 推理），整书上千个区域会浪费数小时。本适配器用 manifest 一次传入全部
裁剪图，模型只加载一次。

manifest 是 JSON 数组：``[{"id": "...", "image": "..."}]``。
``--opt sr=fsrcnn_x2|fsrcnn_x3|espcn_x2|espcn_x3`` 可在识别前做轻量超分
（T0-1 实验用；权重在 ``models/sr/``，缺失时报错而不是静默跳过）。
输出 ``items`` 每项：``id``、``image``、``ok``、``latex``、``error``、
``elapsed_ms``、``sr``；顶层 ``model``、``timings.load_ms`` 与 ``total_infer_ms``。
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from ocr_hub.adapters._base import run_adapter

SR_RE = re.compile(r"^(fsrcnn|espcn)_x([23])$")
SR_DIR = Path(__file__).resolve().parents[3] / "models" / "sr"


def _read_manifest(path: str) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("items") or []
    if not isinstance(data, list):
        raise SystemExit(f"manifest 需要数组或 {{'items': [...]}}，收到: {type(data).__name__}")
    out = []
    for index, entry in enumerate(data):
        image = entry.get("image") if isinstance(entry, dict) else None
        if not image:
            raise SystemExit(f"manifest 第 {index} 项缺少 image")
        out.append({"id": str(entry.get("id") or f"item-{index:03d}"), "image": str(image)})
    return out


class _SuperRes:
    """OpenCV dnn_superres 的超分器；none 时 is_active=False。"""

    def __init__(self, kind: str, models_dir: Path = SR_DIR):
        self.kind = (kind or "none").strip().lower()
        self.upsampler = None
        if self.kind in {"", "none"}:
            self.kind = "none"
            return
        match = SR_RE.match(self.kind)
        if not match:
            raise SystemExit(f"未知超分参数 {kind!r}；支持 none/{'|'.join(['fsrcnn_x2', 'fsrcnn_x3', 'espcn_x2', 'espcn_x3'])}")
        algo, scale = match.group(1), int(match.group(2))
        model_path = models_dir / f"{algo.upper()}_x{scale}.pb"
        if not model_path.is_file():
            raise SystemExit(
                f"找不到超分权重 {model_path}；先运行 pwsh -NoProfile -File scripts/download_sr_models.ps1"
            )
        import cv2  # 延迟导入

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
    from paddleocr import FormulaRecognitionPipeline  # 延迟导入，重依赖

    manifest_path = args.opts.get("manifest")
    if not manifest_path:
        raise SystemExit("formula_batch 需要 --opt manifest=<path>")
    entries = _read_manifest(manifest_path)
    sr = _SuperRes(args.opts.get("sr", "none"))

    load_started = time.perf_counter()
    pipeline = FormulaRecognitionPipeline(
        formula_recognition_model_name=args.model or "PP-FormulaNet_plus-M",
        use_layout_detection=False,  # 输入就是一张公式图，不再做版面对其分区
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        enable_mkldnn=False,
    )
    load_ms = round((time.perf_counter() - load_started) * 1000.0, 1)

    sr_dir = Path(args.opts.get("sr-dir") or (Path(manifest_path).parent / "sr"))
    items = []
    infer_total = 0.0
    for entry in entries:
        started = time.perf_counter()
        item = {"type": "formula", "id": entry["id"], "image": entry["image"], "sr": sr.kind}
        try:
            image_path = sr.apply(entry["image"], sr_dir)
            results = pipeline.predict(image_path)
            latex = ""
            for result in results:
                data = result.json if hasattr(result, "json") else result
                payload = data.get("res", data) if isinstance(data, dict) else {}
                blocks = payload.get("formula_res_list") or []
                for block in blocks:
                    value = block.get("rec_formula")
                    if isinstance(value, list):
                        value = "\n".join(str(v) for v in value)
                    if value:
                        latex = str(value)
                        break
                if latex:
                    break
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
        "model": args.model or "PP-FormulaNet_plus-M",
        "items": items,
        "timings": {"load_ms": load_ms, "total_infer_ms": round(infer_total, 1)},
        "extra": {
            "count": len(items),
            "failed": failed,
            "manifest": str(Path(manifest_path).resolve()),
            "sr": sr.kind,
        },
        "device": "cpu",
    }


if __name__ == "__main__":
    run_adapter(
        _run,
        engine="formula-batch",
        kind="formula",
        versions=("paddleocr", "paddlepaddle", "paddlex"),
    )
