"""把版面检测出的指定块涂白，供文本 OCR 使用（运行在 envs/tools 中）。

为什么先涂白：行间公式与公式编号如果留给文本引擎，会被识别成 ``lg D d``、
``(1.5)`` 这类残渣混进正文。M1 在像素层先把公式区去掉，文本引擎只读正文；
公式本身另走公式引擎（M1 只回填行间公式，行内公式留到 M2）。

同时可选生成调试叠图：把每个版面块按标签着色画在原图上，便于人工核对。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw

# 叠图配色（RGB）
_COLORS = {
    "formula": (220, 30, 30),
    "formula_number": (230, 120, 20),
    "text": (30, 120, 220),
    "paragraph_title": (30, 160, 90),
    "header": (150, 60, 200),
    "footer": (150, 60, 200),
    "number": (150, 60, 200),
    "figure": (120, 120, 120),
    "table": (120, 120, 120),
}


def _parse_labels(value: str) -> set[str]:
    return {part.strip() for part in value.split(",") if part.strip()}


def _background_color(image: Image.Image, box: tuple[int, int, int, int]) -> tuple[int, int, int]:
    """取公式框内/周围亮色背景的中位色。

    白色填充会在公式和正文之间留下一个纯白缺口，RapidOCR 有时会把缺口
    读成 ``M`` 之类的幻觉字符；按纸张底色填充能让 OCR 直接跳过该区域，
    同时不会把下划线或相邻文字一起吃掉。
    """
    x1, y1, x2, y2 = box
    samples: list[tuple[int, int, int]] = []
    step = 2
    # 先取框内亮色像素：公式框通常刚好套住字形，框内的底色比框外一圈更可靠
    # （本页高亮条只覆盖正文行，框外上下其实是白纸）。
    for y in range(max(0, y1 + 1), min(image.height, y2), step):
        for x in range(max(0, x1 + 1), min(image.width, x2), step):
            r, g, b = image.getpixel((x, y))
            if 0.299 * r + 0.587 * g + 0.114 * b >= 180:
                samples.append((r, g, b))
    if not samples:
        # 极紧的公式框可能全是笔画，退回框外一圈。
        pad = 6
        for y in range(max(0, y1 - pad), min(image.height, y2 + pad), step):
            for x in range(max(0, x1 - pad), min(image.width, x2 + pad), step):
                if x1 <= x <= x2 and y1 <= y <= y2:
                    continue
                r, g, b = image.getpixel((x, y))
                if 0.299 * r + 0.587 * g + 0.114 * b >= 180:
                    samples.append((r, g, b))
    if not samples:
        return (255, 255, 255)
    channels = []
    for index in range(3):
        values = sorted(sample[index] for sample in samples)
        channels.append(values[len(values) // 2])
    return tuple(channels)  # type: ignore[return-value]


def main() -> int:
    parser = argparse.ArgumentParser(description="mask layout blocks")
    parser.add_argument("--page", required=True)
    parser.add_argument("--layout", required=True, help="layout_blocks 的结果 JSON")
    parser.add_argument("--out", required=True, help="涂白后的整页图片")
    parser.add_argument(
        "--labels",
        default="formula,formula_number,header,number,footer",
        help="要涂白的标签（逗号分隔）",
    )
    parser.add_argument("--expand", type=int, default=4, help="外扩像素，盖住细笔画/下标")
    parser.add_argument(
        "--fill",
        choices=("auto", "white"),
        default="auto",
        help="填充色：auto 取公式框周围亮色背景，white 固定纯白",
    )
    parser.add_argument(
        "--keep",
        default="",
        help="不涂白的区域 id（逗号分隔），用于保留行内公式让文本引擎当普通字符读",
    )
    parser.add_argument("--debug-out", default="", help="调试叠图输出路径（可选）")
    args = parser.parse_args()

    masked_labels = _parse_labels(args.labels)
    kept_regions = _parse_labels(args.keep)
    payload = json.loads(Path(args.layout).read_text(encoding="utf-8"))
    items = payload.get("items") or []
    width, height = (payload.get("extra") or {}).get("page_size") or (0, 0)

    image = Image.open(args.page).convert("RGB")
    draw = ImageDraw.Draw(image)

    masked = 0
    for item in items:
        label = item.get("label")
        box = item.get("box")
        if label not in masked_labels or not box:
            continue
        if item.get("region_id") in kept_regions:
            continue
        x1, y1, x2, y2 = (int(round(float(v))) for v in box)
        x1 = max(0, x1 - args.expand)
        y1 = max(0, y1 - args.expand)
        x2 = min(image.width, x2 + args.expand)
        y2 = min(image.height, y2 + args.expand)
        fill = _background_color(image, (x1, y1, x2, y2)) if args.fill == "auto" else (255, 255, 255)
        draw.rectangle([x1, y1, x2, y2], fill=fill)
        masked += 1

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(out_path)

    debug_path = ""
    if args.debug_out:
        original = Image.open(args.page).convert("RGB")
        overlay = ImageDraw.Draw(original)
        for item in items:
            box = item.get("box")
            if not box:
                continue
            label = item.get("label") or "unknown"
            color = _COLORS.get(label, (90, 90, 90))
            x1, y1, x2, y2 = (int(round(float(v))) for v in box)
            overlay.rectangle([x1, y1, x2, y2], outline=color, width=2)
            overlay.text((x1 + 2, max(0, y1 - 14)), f"{item.get('region_id')} {label}", fill=color)
        debug_path = str(Path(args.debug_out))
        Path(debug_path).parent.mkdir(parents=True, exist_ok=True)
        original.save(debug_path)

    print(
        json.dumps(
            {
                "ok": True,
                "page": args.page,
                "out": str(out_path),
                "masked": masked,
                "labels": sorted(masked_labels),
                "page_size": [image.width, image.height] if not width else [width, height],
                "debug": debug_path,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
