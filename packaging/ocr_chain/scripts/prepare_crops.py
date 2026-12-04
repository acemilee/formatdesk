"""小图预处理：加白边 + 放大，供文本引擎识别（运行在 envs/tools 中）。

为什么需要：版面模型给出的公式编号裁剪图（如 ``(1.5)``）常常只有 90x40 像素，
且括号紧贴边缘，RapidOCR 的检测模型会直接返回空结果。加白边再放大 2 倍后可以
稳定识别（实测 ``(1.5)`` 置信度 0.999）。

manifest：``[{"id": "...", "image": "输入", "out": "输出"}]``；输出 JSON 列出
每个条目的实际输出路径与尺寸。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageOps


def main() -> int:
    parser = argparse.ArgumentParser(description="pad + upscale small crop images")
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--border", type=int, default=24, help="四周加的白边像素")
    parser.add_argument("--scale", type=float, default=2.0, help="放大倍数")
    args = parser.parse_args()

    entries = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    results = []
    for entry in entries:
        source = Path(entry["image"])
        target = Path(entry["out"])
        target.parent.mkdir(parents=True, exist_ok=True)
        image = Image.open(source).convert("RGB")
        image = ImageOps.expand(image, border=args.border, fill=(255, 255, 255))
        new_size = (max(1, int(round(image.width * args.scale))), max(1, int(round(image.height * args.scale))))
        image = image.resize(new_size, Image.LANCZOS)
        image.save(target)
        results.append(
            {
                "id": entry.get("id") or source.stem,
                "source": str(source),
                "out": str(target),
                "size": [image.width, image.height],
            }
        )
    print(json.dumps({"ok": True, "count": len(results), "items": results}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
