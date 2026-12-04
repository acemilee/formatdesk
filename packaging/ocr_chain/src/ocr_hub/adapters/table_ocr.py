#!/usr/bin/env python
"""表格识别适配器（T1 路线 A：OpenCV 线框法 + PaddleOCR 批量识别单元格）。

输入：整页图 + PP-DocLayout 版面 JSON（含 label=="table" 的块）。
流程：裁表格 -> 二值化 -> 形态学提横/竖线 -> 投影出格线坐标 -> 单元格矩形
     -> 每格内缩裁图 -> 一次 TextRecognition 批量识别 -> 行/列网格 -> markdown/html。

约定：适配器只做表格层；页面渲染、版面检测、涂白与组装由 scripts/pdf_page_m1.py 负责。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import traceback
from pathlib import Path

import numpy as np

from ocr_hub.adapters._base import run_adapter


def _load_gray(path: Path):
    import cv2

    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise RuntimeError(f"无法读取页面图: {path}")
    return image, cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def _binarize(gray):
    import cv2

    blurred = cv2.GaussianBlur(gray, (3, 3), 0)
    # 表格底色可能是黄色/蓝色高亮，用自适应阈值把“深色笔画和格线”变白。
    return cv2.adaptiveThreshold(
        blurred, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 25, 15
    )


def _clusters(indices: list[int], gap: int = 2) -> list[int]:
    """把连续/近邻的下标并成一条线，返回每条线的中心坐标。"""
    if not indices:
        return []
    groups: list[list[int]] = [[indices[0]]]
    for index in indices[1:]:
        if index - groups[-1][-1] <= gap:
            groups[-1].append(index)
        else:
            groups.append([index])
    return [int(round(sum(group) / len(group))) for group in groups]


def _line_positions(mask, axis: int, min_ratio: float) -> list[int]:
    """axis=1：横线（按行投影后的行坐标）；axis=0：竖线（按列投影后的列坐标）。"""
    sums = mask.sum(axis=axis) / 255.0
    length = mask.shape[1] if axis == 1 else mask.shape[0]
    indices = [int(i) for i in np.where(sums >= max(2.0, length * min_ratio))[0]]
    return _clusters(indices)


def detect_grid(binary) -> tuple[list[int], list[int]]:
    """返回 (竖线 x 坐标, 横线 y 坐标)。"""
    import cv2

    height, width = binary.shape[:2]
    horizontal_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(20, width // 12), 1))
    vertical_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(20, height // 12)))
    horizontal = cv2.morphologyEx(binary, cv2.MORPH_OPEN, horizontal_kernel, iterations=1)
    vertical = cv2.morphologyEx(binary, cv2.MORPH_OPEN, vertical_kernel, iterations=1)
    xs = _line_positions(vertical, axis=0, min_ratio=0.5)
    ys = _line_positions(horizontal, axis=1, min_ratio=0.5)
    return xs, ys


def cell_rects(xs: list[int], ys: list[int], width: int, height: int) -> list[dict]:
    """由格线坐标生成单元格矩形；坐标相对表格裁剪图。"""
    rects: list[dict] = []
    for row in range(len(ys) - 1):
        for col in range(len(xs) - 1):
            x1, x2 = xs[col], xs[col + 1]
            y1, y2 = ys[row], ys[row + 1]
            if x2 - x1 < 12 or y2 - y1 < 10:
                continue
            rects.append({"row": row, "col": col, "x1": x1, "y1": y1, "x2": x2, "y2": y2})
    return rects


def _clean_cell_text(text: str) -> str:
    text = text.replace("|", "\\|")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _escape_md(text: str) -> str:
    return text.replace("|", "\\|")


def build_markdown(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    table = [list(row) + [""] * (width - len(row)) for row in rows]
    lines = ["| " + " | ".join(_escape_md(cell) for cell in table[0]) + " |"]
    lines.append("| " + " | ".join("---" for _ in range(width)) + " |")
    for row in table[1:]:
        lines.append("| " + " | ".join(_escape_md(cell) for cell in row) + " |")
    return "\n".join(lines)


def build_html(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    parts = ["<table>"]
    for index, row in enumerate(rows):
        tag = "th" if index == 0 else "td"
        cells = "".join(f"<{tag}>{_escape_md(cell)}</{tag}>" for cell in row)
        parts.append(f"<tr>{cells}</tr>")
    parts.append("</table>")
    return "".join(parts)


_RECOGNIZER = None


def _get_recognizer():
    """整页只加载一次识别模型（加载 ~20 s，逐表重复加载不可接受）。"""
    global _RECOGNIZER
    if _RECOGNIZER is None:
        from paddleocr import TextRecognition

        _RECOGNIZER = TextRecognition(model_name="PP-OCRv6_medium_rec", enable_mkldnn=False)
    return _RECOGNIZER


def _prepare_cell(crop, border: int = 8):
    """单元格预处理：灰度 -> Otsu 二值化（去高亮底色/水印）-> 加白边。

    实测：原图直接识别灰底+水印格子会返回空串（如“海平面”行第三列的 1），
    Otsu 后稳定得到 '1'（score 0.99）。
    """
    import cv2

    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if border:
        binary = cv2.copyMakeBorder(
            binary, border, border, border, border, cv2.BORDER_CONSTANT, value=255
        )
    return cv2.cvtColor(binary, cv2.COLOR_GRAY2BGR)


def _recognize_cells(image, rects: list[dict], table_box: tuple[int, int], pad: int = 6) -> list[str]:
    """把每个单元格裁出来，一次批量识别。"""
    ox, oy = table_box
    crops = []
    for rect in rects:
        x1 = max(0, ox + rect["x1"] + pad)
        x2 = min(image.shape[1], ox + rect["x2"] - pad)
        y1 = max(0, oy + rect["y1"] + pad)
        y2 = min(image.shape[0], oy + rect["y2"] - pad)
        if x2 - x1 < 4 or y2 - y1 < 4:
            crops.append(None)
            continue
        crops.append(_prepare_cell(image[y1:y2, x1:x2].copy()))
    valid = [crop for crop in crops if crop is not None]
    texts: list[str] = [""] * len(crops)
    if not valid:
        return texts
    recognizer = _get_recognizer()
    results = recognizer.predict(valid, batch_size=8)
    cursor = 0
    for index, crop in enumerate(crops):
        if crop is None:
            continue
        result = results[cursor] if cursor < len(results) else None
        cursor += 1
        payload = getattr(result, "json", None) or {}
        res = payload.get("res") or {}
        texts[index] = _clean_cell_text(str(res.get("rec_text") or ""))
    return texts


def recognize_table(page_image, gray, block: dict) -> dict:
    import cv2

    x1, y1, x2, y2 = [int(round(float(v))) for v in block["box"]]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(page_image.shape[1], x2), min(page_image.shape[0], y2)
    if x2 - x1 < 20 or y2 - y1 < 20:
        raise RuntimeError("表格区域过小")
    crop_gray = gray[y1:y2, x1:x2]
    binary = _binarize(crop_gray)
    # 去掉表格外框外的杂线：外框内缩 1px 无必要，直接投影。
    xs, ys = detect_grid(binary)
    rects = cell_rects(xs, ys, binary.shape[1], binary.shape[0])
    if len(xs) < 2 or len(ys) < 2 or not rects:
        raise RuntimeError(f"未检测到表格格线（竖线 {len(xs)} 条，横线 {len(ys)} 条）")
    texts = _recognize_cells(page_image, rects, (x1, y1))
    rows = max(rect["row"] for rect in rects) + 1
    cols = max(rect["col"] for rect in rects) + 1
    grid = [["" for _ in range(cols)] for _ in range(rows)]
    cells = []
    for rect, text in zip(rects, texts):
        grid[rect["row"]][rect["col"]] = text
        cells.append(
            {
                "row": rect["row"],
                "col": rect["col"],
                "text": text,
                "box": [x1 + rect["x1"], y1 + rect["y1"], x1 + rect["x2"], y1 + rect["y2"]],
            }
        )
    md = build_markdown(grid)
    html = build_html(grid)
    return {
        "grid": grid,
        "cells": cells,
        "rows": rows,
        "cols": cols,
        "markdown": md,
        "html": html,
        "grid_lines": {"x": xs, "y": ys},
    }


def run(args) -> dict:
    started = time.perf_counter()
    page_path = Path(args.image)
    page_image, gray = _load_gray(page_path)
    layout_path = Path(args.opts.get("layout") or "")
    if not layout_path.is_file():
        raise RuntimeError(f"缺少版面 JSON: --opt layout=<path>（收到 {layout_path}）")
    layout = json.loads(layout_path.read_text(encoding="utf-8"))
    blocks = [item for item in layout.get("items") or [] if item.get("label") == "table"]

    print(f"[table] 页面 {page_path.name}：{len(blocks)} 个表格区域", flush=True)
    items = []
    for block in blocks:
        region_id = str(block.get("region_id") or "")
        item_started = time.perf_counter()
        try:
            result = recognize_table(page_image, gray, block)
            item = {
                "id": region_id,
                "ok": True,
                "box": block.get("box"),
                "rows": result["rows"],
                "cols": result["cols"],
                "grid": result["grid"],
                "cells": result["cells"],
                "markdown": result["markdown"],
                "html": result["html"],
                "grid_lines": result["grid_lines"],
                "elapsed_ms": round((time.perf_counter() - item_started) * 1000.0, 1),
            }
        except Exception as exc:  # noqa: BLE001 - 单表失败不应中断整页
            item = {
                "id": region_id,
                "ok": False,
                "box": block.get("box"),
                "error": f"{type(exc).__name__}: {exc}",
                "elapsed_ms": round((time.perf_counter() - item_started) * 1000.0, 1),
            }
        items.append(item)
        if item["ok"]:
            print(f"[table]   {region_id}: {item['rows']} 行 x {item['cols']} 列", flush=True)
        else:
            print(f"[table]   {region_id}: 失败 {item['error']}", flush=True)

    return {
        "page": str(page_path),
        "items": items,
        "count": len(items),
        "ok_count": sum(1 for item in items if item.get("ok")),
        "table_ms": round((time.perf_counter() - started) * 1000.0, 1),
    }


def main() -> int:
    return run_adapter(run, engine="table-ocr", kind="table", versions=("paddleocr", "opencv-python-headless"))


if __name__ == "__main__":
    sys.exit(main())
