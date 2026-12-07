"""图表区域精确切割（只做区域框 + 裁图 + 位置信息，不做单元格/内容识别）。

输入：页面 PNG（envs/rapidocr 渲染）、plus-L 版面 JSON（含 table/figure 等块）。
输出：每个表格/图区域一张裁图 + 一份 JSON（区域框、图像相对路径、精修方式）。

表格区域优先用现有 OCR 表格链路里的线框检测（cv2 形态学 + 投影）精修，
拿不到稳定线框时退回 plus-L 版面框；图区域用版面框 + 非白像素内缩。

不引入新模型，不调用任何 OCR，纯 CPU 图像处理（envs/rapidocr 自带 cv2/numpy）。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

CHART_LABELS = {"table", "figure", "image", "chart"}
CAPTION_LABELS = {"figure_title", "table_title", "chart_title"}


def _clip(box: list[float], width: int, height: int) -> tuple[int, int, int, int]:
    x1, y1, x2, y2 = (int(round(float(v))) for v in box)
    x1, x2 = sorted((max(0, min(x1, width - 1)), max(0, min(x2, width - 1))))
    y1, y2 = sorted((max(0, min(y1, height - 1)), max(0, min(y2, height - 1))))
    return x1, y1, x2, y2


def _runs(mask: np.ndarray, minimum: int = 1) -> list[int]:
    """把一维 bool 投影里的连续段合成位置列表（段中心）。"""
    indices = np.nonzero(mask)[0]
    if indices.size == 0:
        return []
    groups: list[list[int]] = []
    current = [int(indices[0])]
    for value in indices[1:]:
        value = int(value)
        if value - current[-1] <= 2:
            current.append(value)
        else:
            groups.append(current)
            current = [value]
    groups.append(current)
    return [int(round(sum(group) / len(group))) for group in groups if len(group) >= minimum]


def _ink_bbox(gray: np.ndarray, threshold: int = 245, margin: int = 6) -> tuple[int, int, int, int] | None:
    """非白像素的外接框（去掉零星噪点）。"""
    mask = (gray < threshold).astype(np.uint8) * 255
    kernel = np.ones((5, 5), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    num, _labels, stats, _centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if num <= 1:
        return None
    areas = stats[1:, cv2.CC_STAT_AREA]
    keep = np.nonzero(areas >= max(12, int(mask.size * 0.00002)))[0] + 1
    if keep.size == 0:
        return None
    xs = stats[keep, cv2.CC_STAT_LEFT]
    ys = stats[keep, cv2.CC_STAT_TOP]
    xe = xs + stats[keep, cv2.CC_STAT_WIDTH]
    ye = ys + stats[keep, cv2.CC_STAT_HEIGHT]
    return int(xs.min()), int(ys.min()), int(xe.max()), int(ye.max())


def refine_table(page: np.ndarray, box: list[float], pad: int = 12) -> dict:
    """用线框检测精修表格区域；失败则用墨迹内缩，再失败退回版面框。"""
    height, width = page.shape[:2]
    x1, y1, x2, y2 = _clip([box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad], width, height)
    crop = page[y1:y2, x1:x2]
    if crop.size == 0:
        return {"box": [x1, y1, x2, y2], "refined": "layout"}
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    _ok, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    crop_h, crop_w = binary.shape[:2]
    h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(15, crop_w // 10), 1))
    v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(15, crop_h // 10)))
    h_lines = cv2.morphologyEx(binary, cv2.MORPH_OPEN, h_kernel)
    v_lines = cv2.morphologyEx(binary, cv2.MORPH_OPEN, v_kernel)
    rows = _runs((h_lines > 0).sum(axis=1) > crop_w * 0.30)
    cols = _runs((v_lines > 0).sum(axis=0) > crop_h * 0.30)
    if len(rows) >= 2 and len(cols) >= 2:
        left, right = cols[0], cols[-1]
        top, bottom = rows[0], rows[-1]
        return {
            "box": [
                max(0, x1 + left - 4),
                max(0, y1 + top - 4),
                min(width, x1 + right + 4),
                min(height, y1 + bottom + 4),
            ],
            "refined": "grid",
            "lines": {"rows": len(rows), "cols": len(cols)},
        }
    ink = _ink_bbox(gray)
    if ink is not None:
        left, top, right, bottom = ink
        return {
            "box": [x1 + left, y1 + top, x1 + right, y1 + bottom],
            "refined": "ink",
        }
    return {"box": [x1, y1, x2, y2], "refined": "layout"}


def refine_figure(page: np.ndarray, box: list[float], pad: int = 6) -> dict:
    height, width = page.shape[:2]
    x1, y1, x2, y2 = _clip([box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad], width, height)
    crop = page[y1:y2, x1:x2]
    if crop.size == 0:
        return {"box": [x1, y1, x2, y2], "refined": "layout"}
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    ink = _ink_bbox(gray)
    if ink is not None:
        left, top, right, bottom = ink
        # 只接受明显收紧（避免把整块白边/相邻文字包进来）
        if right - left >= 24 and bottom - top >= 24:
            return {
                "box": [x1 + left, y1 + top, x1 + right, y1 + bottom],
                "refined": "ink",
            }
    return {"box": [x1, y1, x2, y2], "refined": "layout"}


def main() -> int:
    parser = argparse.ArgumentParser(description="图表区域精确切割（只检测区域与裁图）")
    parser.add_argument("--page", required=True, help="页面 PNG")
    parser.add_argument("--layout", required=True, help="plus-L 版面 JSON")
    parser.add_argument("--out", required=True, help="输出 JSON")
    parser.add_argument("--figures-dir", required=True, help="裁图输出目录")
    parser.add_argument("--dpi", type=int, default=180)
    parser.add_argument("--page-number", type=int, default=0, help="PDF 页码（用于裁图命名）")
    args = parser.parse_args()

    page_path = Path(args.page)
    layout = json.loads(Path(args.layout).read_text(encoding="utf-8"))
    page = cv2.imread(str(page_path), cv2.IMREAD_COLOR)
    if page is None:
        raise SystemExit(f"无法读取页面图：{page_path}")
    height, width = page.shape[:2]
    figures_dir = Path(args.figures_dir)
    figures_dir.mkdir(parents=True, exist_ok=True)

    items = layout.get("items") or []
    captions = [item for item in items if item.get("label") in CAPTION_LABELS and item.get("box")]
    counters = {"table": 0, "figure": 0}
    results: list[dict] = []
    for item in items:
        label = str(item.get("label") or "")
        if label not in CHART_LABELS or not item.get("box"):
            continue
        kind = "table" if label == "table" else "figure"
        if kind == "table":
            refined = refine_table(page, item["box"])
        else:
            refined = refine_figure(page, item["box"])
        x1, y1, x2, y2 = _clip(refined["box"], width, height)
        if x2 - x1 < 24 or y2 - y1 < 24:
            continue
        counters[kind] += 1
        page_number = args.page_number or int(item.get("page") or 0)
        name = f"p{page_number:04d}-{kind}-{counters[kind]}.png"
        cv2.imwrite(str(figures_dir / name), page[y1:y2, x1:x2])
        caption = None
        center_x, center_y = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        best = None
        for candidate in captions:
            cx = (float(candidate["box"][0]) + float(candidate["box"][2])) / 2.0
            if abs(cx - center_x) > (x2 - x1) * 0.8:
                continue
            cy = (float(candidate["box"][1]) + float(candidate["box"][3])) / 2.0
            distance = cy - y2 if cy > y2 else y1 - cy
            if distance < 0:
                continue
            if best is None or distance < best[0]:
                best = (distance, candidate)
        if best is not None and best[0] <= 160:
            caption = {"region_id": str(best[1].get("region_id") or ""), "box": best[1]["box"]}
        results.append(
            {
                "id": str(item.get("region_id") or f"{kind}-{counters[kind]}"),
                "kind": kind,
                "label": label,
                "source_box": item["box"],
                "box": [x1, y1, x2, y2],
                "refined": refined["refined"],
                "lines": refined.get("lines"),
                "crop": f"figures/{name}",
                "width": x2 - x1,
                "height": y2 - y1,
                "caption": caption,
            }
        )

    payload = {
        "page": Path(args.page).stem,
        "dpi": args.dpi,
        "page_size": [width, height],
        "items": results,
        "counts": {
            "table": sum(1 for row in results if row["kind"] == "table"),
            "figure": sum(1 for row in results if row["kind"] == "figure"),
        },
    }
    Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
