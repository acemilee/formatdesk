#!/usr/bin/env python
"""表格识别适配器（T1 路线 A：OpenCV 线框法 + PaddleOCR 批量识别单元格）。

输入：整页图 + PP-DocLayout 版面 JSON（含 label=="table" 的块）。
流程：裁表格 -> 二值化 -> 形态学提横/竖线 -> 投影出格线坐标 -> 单元格矩形
     -> 每格内缩裁图 -> 一次 TextRecognition 批量识别 -> 行/列网格 -> markdown/html。

math_backfill=True 时，对表头做“底数+下标”连通域回填，把 ``温度系数F``
还原成 ``温度系数$F_{t}$``。下标直接用同一个 PP-OCRv6 识别单字，不调用公式模型。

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


def _line_positions(mask, axis: int, min_ratio: float, band: int = 1) -> list[int]:
    """axis=1：横线（按行投影后的行坐标）；axis=0：竖线（按列投影后的列坐标）。

    band>1 时先取相邻 band 行/列的最大值，容忍扫描线跨 2-3 行的情况。
    """
    sums = mask.sum(axis=axis) / 255.0
    length = mask.shape[1] if axis == 1 else mask.shape[0]
    if band > 1:
        half = band // 2
        padded = np.pad(sums, (half, half), mode="edge")
        sums = np.max([padded[i : i + len(sums)] for i in range(band)], axis=0)
    indices = [int(i) for i in np.where(sums >= max(2.0, length * min_ratio))[0]]
    return _clusters(indices)


def _rotate(image, angle: float, border_value):
    """绕中心旋转；二值图用最近邻，彩色图用双三次。"""
    import cv2

    height, width = image.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2.0, height / 2.0), angle, 1.0)
    flags = cv2.INTER_NEAREST if image.ndim == 2 else cv2.INTER_CUBIC
    return cv2.warpAffine(
        image,
        matrix,
        (width, height),
        flags=flags,
        borderValue=border_value,
    )


def _estimate_skew(binary) -> float:
    """估计表格横线的倾斜角（度）。

    在缩略图上按 0.1 度粗搜，再在最优角附近细化。返回 0 表示不需要旋转。
    """
    import cv2

    height, width = binary.shape[:2]
    if width < 80 or height < 40:
        return 0.0
    scale = min(1.0, 700.0 / width)
    if scale < 1.0:
        small = cv2.resize(
            binary,
            (max(1, int(round(width * scale))), max(1, int(round(height * scale)))),
            interpolation=cv2.INTER_NEAREST,
        )
    else:
        small = binary
    small_h, small_w = small.shape[:2]
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(20, small_w // 12), 1))

    def score(angle: float) -> float:
        rotated = _rotate(small, angle, 0)
        horizontal = cv2.morphologyEx(rotated, cv2.MORPH_OPEN, kernel, iterations=1)
        return float(horizontal.sum(axis=1).max()) / 255.0 / max(1, small_w)

    base_score = score(0.0)
    coarse = [(score(step / 10.0), step / 10.0) for step in range(-15, 16)]
    best_score, best_angle = max(coarse)
    fine = [(score(best_angle + step / 20.0), best_angle + step / 20.0) for step in range(-2, 3)]
    best_score, best_angle = max(fine)
    if abs(best_angle) < 0.15 or best_score < 0.55 or best_score - base_score < 0.05:
        return 0.0
    return round(best_angle, 2)


def detect_grid(binary, min_ratio: float = 0.5, band: int = 1) -> tuple[list[int], list[int]]:
    """返回 (竖线 x 坐标, 横线 y 坐标)。"""
    import cv2

    height, width = binary.shape[:2]
    horizontal_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(20, width // 12), 1))
    vertical_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(20, height // 12)))
    horizontal = cv2.morphologyEx(binary, cv2.MORPH_OPEN, horizontal_kernel, iterations=1)
    vertical = cv2.morphologyEx(binary, cv2.MORPH_OPEN, vertical_kernel, iterations=1)
    xs = _line_positions(vertical, axis=0, min_ratio=min_ratio, band=band)
    ys = _line_positions(horizontal, axis=1, min_ratio=min_ratio, band=band)
    return xs, ys


def detect_grid_bad_verticals(binary) -> list[int]:
    """返回相邻格线之间“缺少竖直格线”的标记（1 缺失，0 存在）。

    用于识别合并表头：带内若不存在竖直格线，则右侧格应并入左格；
    但若左格已被表头数学回填补成 `$...$`，合并会分拆公式，需要跳过。
    """
    import cv2

    height = binary.shape[0]
    vertical_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(20, height // 12)))
    vertical = cv2.morphologyEx(binary, cv2.MORPH_OPEN, vertical_kernel, iterations=1)
    xs = _line_positions(vertical, axis=0, min_ratio=0.5, band=1)
    flags: list[int] = []
    for index in range(len(xs) - 1):
        left, right = min(xs[index], xs[index + 1]), max(xs[index], xs[index + 1])
        if right - left < 24:
            continue
        band = vertical[:, left + 2 : right - 2]
        try:
            ratio = float((band > 0).sum(axis=0).max()) / float(binary.shape[0] or 1)
        except ValueError:
            ratio = 0.0
        flags.append(0 if ratio > 0.30 else 1)
    return flags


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


# 表头公式回填：只处理“中文前缀 + 单个拉丁字母 + 可选括号后缀”的表头。
# 例如“温度系数F” -> “温度系数$F_{t}$”，“高度系数F（平均值）” -> “高度系数$F_{a}$（平均值）”。
_HEADER_MATH_RE = re.compile(
    r"^(?P<prefix>.*?)(?P<base>[A-Za-z])(?P<suffix>\s*[（(][^）)]*[）)])?$"
)
_MATH_UNIT_RE = re.compile(r"(?i)(?:db|mhz|khz|ghz|hz|kv|kw|mw|mm|cm|km|kg|℃|°c|%)")
_MAX_MATH_HEADERS = 12


def _header_math_parts(text: str):
    """拆出表头里的前缀、底数、后缀；不是可回填表头时返回 None。"""
    text = text.strip()
    if not text or "$" in text or "/" in text or _MATH_UNIT_RE.search(text):
        return None
    match = _HEADER_MATH_RE.match(text)
    if not match:
        return None
    prefix = match.group("prefix").strip()
    base = match.group("base")
    suffix = match.group("suffix") or ""
    if not prefix or len(base) != 1:
        return None
    return prefix, base, suffix


def _glyph_components(cell) -> list[dict]:
    """返回单元格内的连通域（已去掉表格外框大矩形）。"""
    import cv2

    gray = cv2.cvtColor(cell, cv2.COLOR_BGR2GRAY)
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    count, _, stats, _ = cv2.connectedComponentsWithStats(binary, 8)
    height, width = gray.shape[:2]
    components: list[dict] = []
    for index in range(1, count):
        x, y, w, h, area = [int(value) for value in stats[index]]
        if area < 5 or h < 6 or w < 2:
            continue
        if w >= width * 0.9 and h >= height * 0.8:
            continue
        components.append({"x": x, "y": y, "w": w, "h": h, "area": area})
    return components


def _math_pair(cell) -> tuple[dict, dict] | None:
    """在表头单元格里找 (底数字母, 右下方下标) 的连通域组合。"""
    components = _glyph_components(cell)
    if not components:
        return None
    width = cell.shape[1]
    subscripts = [
        item
        for item in components
        if 3 <= item["w"] <= 14
        and 6 <= item["h"] <= 12
        and item["area"] >= 5
        and item["x"] > width * 0.25
    ]
    for subscript in sorted(subscripts, key=lambda item: item["x"], reverse=True):
        bases = []
        for item in components:
            if not (11 <= item["w"] <= 24 and 12 <= item["h"] <= 26):
                continue
            if not 0.45 <= item["w"] / max(1, item["h"]) <= 1.6:
                continue
            if item["y"] >= subscript["y"] + 2:
                continue
            if item["y"] + item["h"] < subscript["y"] + subscript["h"] * 0.6:
                continue
            if item["x"] >= subscript["x"] + 1:
                continue
            if item["x"] + item["w"] < subscript["x"] - 4:
                continue
            bases.append(item)
        if bases:
            base = max(bases, key=lambda item: item["x"] + item["w"])
            return base, subscript
    return None


def _glyph_crop(cell, box: dict, pad: int, scale: int):
    """裁一个连通域，放大并加白边，供单字识别。"""
    import cv2

    height, width = cell.shape[:2]
    x1 = max(0, box["x"] - pad)
    y1 = max(0, box["y"] - pad)
    x2 = min(width, box["x"] + box["w"] + pad)
    y2 = min(height, box["y"] + box["h"] + pad)
    crop = cell[y1:y2, x1:x2]
    if crop.size == 0:
        return None
    crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    return cv2.copyMakeBorder(crop, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=(255, 255, 255))


def _prediction(result) -> tuple[str, float]:
    payload = getattr(result, "json", None) or {}
    res = payload.get("res") or {}
    return str(res.get("rec_text") or "").strip(), float(res.get("rec_score") or 0.0)


def _backfill_header_math(page_image, rects: list[dict], texts: list[str], table_box: tuple[int, int]) -> dict:
    """用连通域定位表头下标，再用已加载的 PP-OCRv6 单字识别回填 LaTeX。

    不调用公式模型：第 24 页实测 40px 高表头小字上，公式模型不如单字 OCR 稳。
    """
    ox, oy = table_box
    jobs = []
    for index, (rect, text) in enumerate(zip(rects, texts)):
        if rect["row"] != 0 or not text or len(jobs) >= _MAX_MATH_HEADERS:
            continue
        parts = _header_math_parts(text)
        if parts is None:
            continue
        x1 = max(0, ox + rect["x1"] + 6)
        x2 = min(page_image.shape[1], ox + rect["x2"] - 6)
        y1 = max(0, oy + rect["y1"] + 6)
        y2 = min(page_image.shape[0], oy + rect["y2"] - 6)
        if x2 - x1 < 8 or y2 - y1 < 8:
            continue
        cell = page_image[y1:y2, x1:x2].copy()
        pair = _math_pair(cell)
        if pair is None:
            continue
        base, subscript = pair
        base_crop = _glyph_crop(cell, base, 1, 6)
        variants = [
            _glyph_crop(cell, subscript, pad, scale)
            for pad, scale in ((1, 8), (1, 12), (4, 8), (4, 12))
        ]
        variants = [crop for crop in variants if crop is not None]
        if base_crop is None or not variants:
            continue
        jobs.append(
            {
                "index": index,
                "prefix": parts[0],
                "base": parts[1],
                "suffix": parts[2],
                "base_crop": base_crop,
                "variants": variants,
            }
        )

    stats = {"enabled": True, "candidates": len(jobs), "applied": 0, "rejected": 0}
    if not jobs:
        return stats
    recognizer = _get_recognizer()
    base_results = recognizer.predict([job["base_crop"] for job in jobs], batch_size=8)
    survivors = []
    for job, result in zip(jobs, base_results):
        text, _score = _prediction(result)
        if len(text) == 1 and text.upper() == job["base"].upper():
            survivors.append(job)
        else:
            stats["rejected"] += 1

    sub_crops = []
    owners = []
    for job in survivors:
        for crop in job["variants"]:
            sub_crops.append(crop)
            owners.append(job)
    if not sub_crops:
        return stats
    sub_results = recognizer.predict(sub_crops, batch_size=8)
    best: dict[int, tuple[str, float]] = {}
    for job, result in zip(owners, sub_results):
        text, score = _prediction(result)
        if not re.fullmatch(r"[A-Za-z]", text):
            continue
        index = job["index"]
        if index not in best or score > best[index][1]:
            best[index] = (text, score)

    for job in survivors:
        chosen = best.get(job["index"])
        if chosen is None:
            stats["rejected"] += 1
            continue
        texts[job["index"]] = f"{job['prefix']}${job['base']}_{{{chosen[0]}}}${job['suffix']}"
        stats["applied"] += 1
    return stats


def _escape_md(text: str) -> str:
    return text.replace("|", "\\|")


_TABLE_HEADER_MATH_CELL_RE = re.compile(
    r"^(?P<prefix>.*?)(?P<base>[A-Za-z])[\s·/／、-]*(?P<sub>[A-Za-z]{1,3})(?P<suffix>\s*[（(][^）)]*[）)])?$"
)


def _header_math_cell(cell: str) -> str:
    """表头数学回填：把“温度系数F_t”等还原为 `$F_{t}$`；已有 `$` 或带单位的保持原样。"""
    text = str(cell or "").strip()
    if not text or "$" in text or "/" in text or _MATH_UNIT_RE.search(text):
        return cell
    match = _TABLE_HEADER_MATH_CELL_RE.match(text)
    if not match:
        return cell
    prefix = match.group("prefix").strip()
    sub = match.group("sub")
    suffix = match.group("suffix") or ""
    if not prefix or not sub:
        return cell
    return f"{prefix}${match.group('base')}_{{{sub}}}{suffix}".strip()


def _drop_empty_leading_rows(rows: list[list[str]]) -> list[list[str]]:
    """丢掉表格顶部全空的行。

    扫描页的表格外框常是双线；网格检测会把“外框与表头之间”的窄条识别成
    一行（第25页表 1.4 首行为三个空串）。全空行没有信息，且会让 Markdown
    的表头变成空行，统一在生成前剔除。
    """
    index = 0
    while index < len(rows) and all(not str(cell).strip() for cell in rows[index]):
        index += 1
    return rows[index:]


def _merge_first_column_wrap_rows(rows: list[list[str]]) -> list[list[str]]:
    """表头首列折断时并回上一行。

    跨页续表/合并表头的首列有时被网格拆成两行（如“方向性”+“/dB”），
    Markdown 会把“/dB”当成独立的一行表头。只含首列、且很短的这种行并回
    上一行首列；正文里真正的横向合并说明行通常更长，保持原样。
    """
    merged: list[list[str]] = []
    for row in rows:
        cells = [str(cell) for cell in row]
        non_empty = [index for index, cell in enumerate(cells) if cell.strip()]
        if (
            merged
            and len(non_empty) == 1
            and non_empty[0] == 0
            and len(cells[0].strip()) <= 8
            and str(merged[-1][0]).strip()
        ):
            merged[-1][0] = f"{str(merged[-1][0]).strip()} {cells[0].strip()}".strip()
            continue
        merged.append(cells)
    return merged


def build_markdown(rows: list[list[str]]) -> str:
    rows = _merge_first_column_wrap_rows(_drop_empty_leading_rows(rows))
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    table = [list(row) + [""] * (width - len(row)) for row in rows]
    table[0] = [_header_math_cell(cell) for cell in table[0]]
    lines = ["| " + " | ".join(_escape_md(cell) for cell in table[0]) + " |"]
    lines.append("| " + " | ".join("---" for _ in range(width)) + " |")
    for row in table[1:]:
        lines.append("| " + " | ".join(_escape_md(cell) for cell in row) + " |")
    return "\n".join(lines)


def build_html(rows: list[list[str]]) -> str:
    rows = _merge_first_column_wrap_rows(_drop_empty_leading_rows(rows))
    if not rows:
        return ""
    rows = [list(row) for row in rows]
    rows[0] = [_header_math_cell(cell) for cell in rows[0]]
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


# “25DB”“400B”这类纯数字+大写单位的格子：留白过大时会被压扁误识，
# 用收紧到墨迹的版本复核。
_SUSPECT_CELL_RE = re.compile(r"^\d+[A-Z]{1,3}$")
_UNIT_CELL_RE = re.compile(r"^\d+\s+[A-Za-z][A-Za-z0-9/%.]*$")
# “1 MHz”被识别成“IMHz/IMHZ”：数字 1 在紧邻单位时会被看成大写 I。
_UNIT_LEADING_ONE_RE = re.compile(r"^[Il](?=(?:[MGk])?[Hh][Zz]$)")
# 正负误差范围“+2.4/-3.3”在窄格里可能把 “/” 读丢，粘成 “+2.41-3.3”；
# 只复核这种“两个带符号数字粘在一起”的格子，且只有收紧后得到合法
# “a/b” 范围形式才采用。
_GLUED_RANGE_RE = re.compile(r"^[+\-]?\d+(?:\.\d+)?[+\-]\d+(?:\.\d+)?$")
_RANGE_PAIR_RE = re.compile(r"^[+\-]?\d+(?:\.\d+)?/[+\-]?\d+(?:\.\d+)?$")
# 同一行多数格是“数字+单位”时，字母与数字粘连的格（表头 p81 的“SOdB”
# 实为“50dB”）按行内单位语境再收紧复核一次。
_UNIT_SUFFIXES = (
    "dBm", "dBi", "dB", "GHz", "MHz", "kHz", "Hz",
    "mW", "kW", "W", "mV", "kV", "V", "mA", "kA", "A", "Ω", "%", "℃",
)
_UNIT_DIGIT_CONFUSABLE = str.maketrans(
    {"O": "0", "o": "0", "I": "1", "l": "1", "S": "5", "s": "5",
     "B": "8", "Z": "2", "G": "6", "g": "9", "q": "9", "D": "0", "U": "0"}
)


def _split_numeric_unit(text: str) -> tuple[str, str] | None:
    """把“数字+单位”拆成 (数字体, 单位)；不是这种形式时返回 None。"""
    compact = text.replace(" ", "")
    for unit in _UNIT_SUFFIXES:
        if compact.endswith(unit) and len(compact) > len(unit):
            body = compact[: -len(unit)]
            if body and body.lstrip("+-").replace(".", "", 1).isdigit():
                return body, unit
            return None
    return None




def _normalize_cell_unit(text: str) -> str:
    """把“IMHz/IMHZ”这类单位值的前导 I 还原成 1（不动数学片段）。"""
    if not text or "$" in text:
        return text
    return _UNIT_LEADING_ONE_RE.sub("1", text)


def _tight_cell(crop, border: int = 2):
    """收紧到墨迹包围盒后再二值化，供单位值单元格复核用。"""
    import cv2

    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    ink = np.argwhere(binary < 128)
    if len(ink):
        top, left = ink.min(axis=0)
        bottom, right = ink.max(axis=0)
        binary = binary[max(0, top - 2) : bottom + 3, max(0, left - 2) : right + 3]
    if border:
        binary = cv2.copyMakeBorder(
            binary, border, border, border, border, cv2.BORDER_CONSTANT, value=255
        )
    return cv2.cvtColor(binary, cv2.COLOR_GRAY2BGR)


def _cell_line_crops(cell_image):
    """把单元格按文本行切开；只有一行时返回整格。

    PP-OCRv6_medium_rec 是单行识别器：像表 7.2 中“实际天线 VSWR / VSWR 测量
    范围 / VSWR 测量误差”这种同一大格里的多行文字，整格送入会得到乱码。
    这里用行投影切出每个文本行，逐行识别后再按子行输出。
    """
    import cv2

    if cell_image.ndim == 3:
        gray = cv2.cvtColor(cell_image, cv2.COLOR_BGR2GRAY)
    else:
        gray = cell_image
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    height, width = binary.shape
    if height < 8 or width < 8:
        return [cell_image]
    ink = (binary > 0).sum(axis=1) >= 2
    bands: list[tuple[int, int]] = []
    start = None
    blank = 0
    for y in range(height):
        if ink[y]:
            if start is None:
                start = y
            blank = 0
        elif start is not None:
            blank += 1
            if blank >= 4:  # 4 px 以上的空白才算换行，避免把 i 的点、标点切走
                bands.append((start, y - blank + 1))
                start = None
    if start is not None:
        bands.append((start, height))
    bands = [(top, bottom) for top, bottom in bands if bottom - top >= 6]
    if len(bands) <= 1:
        return [cell_image]
    return [
        cell_image[max(0, top - 3) : min(height, bottom + 3), :] for top, bottom in bands
    ]


def _prediction_text(result) -> str:
    payload = getattr(result, "json", None) or {}
    res = payload.get("res") or {}
    return _clean_cell_text(str(res.get("rec_text") or ""))


def _recognize_cells(
    image,
    rects: list[dict],
    table_box: tuple[int, int],
    pad: int = 6,
    row_spans: dict[tuple[int, int], int] | None = None,
    ys: list[int] | None = None,
) -> list[list[str]]:
    """逐格裁图并按文本行切开，再一次性批量识别；返回每格的行文本列表。

    row_spans 给出竖跨合并的表头格：值 >1 表示该格向下合并了几行，识别时
    裁切到合并后的整高；值 0 表示被上方的合并格覆盖、跳过识别。
    """
    ox, oy = table_box
    cell_line_crops: list[list] = []
    cell_images: list = []
    flat: list = []
    for rect in rects:
        span = (row_spans or {}).get((rect["row"], rect["col"]))
        if span == 0:
            cell_line_crops.append([])
            cell_images.append(None)
            continue
        x1 = max(0, ox + rect["x1"] + pad)
        x2 = min(image.shape[1], ox + rect["x2"] - pad)
        y1 = max(0, oy + rect["y1"] + pad)
        y2 = min(image.shape[0], oy + rect["y2"] - pad)
        if span and span > 1 and ys is not None and rect["row"] + span < len(ys):
            y2 = min(image.shape[0], ys[rect["row"] + span] - pad)
        if x2 - x1 < 4 or y2 - y1 < 4:
            cell_line_crops.append([])
            cell_images.append(None)
            continue
        cell = image[y1:y2, x1:x2].copy()
        cell_images.append(cell)
        crops = [_prepare_cell(part) for part in _cell_line_crops(cell)]
        cell_line_crops.append(crops)
        flat.extend(crops)
    if not flat:
        return [[] for _ in rects]
    recognizer = _get_recognizer()
    results = recognizer.predict(flat, batch_size=8)
    texts = [
        _prediction_text(results[index]) if index < len(results) else ""
        for index in range(len(flat))
    ]
    per_cell: list[list[str]] = []
    cursor = 0
    for crops in cell_line_crops:
        per_cell.append(texts[cursor : cursor + len(crops)])
        cursor += len(crops)

    # 单位值复核：整格留白大时被压扁成 “25DB/400B”，收紧到墨迹再认一次。
    suspects: list[tuple[int, object]] = []
    for index, lines in enumerate(per_cell):
        if (
            len(lines) == 1
            and _SUSPECT_CELL_RE.fullmatch(lines[0])
            and cell_images[index] is not None
        ):
            suspects.append((index, _tight_cell(cell_images[index])))
    if suspects:
        results = recognizer.predict([crop for _, crop in suspects], batch_size=8)
        for (index, _), result in zip(suspects, results):
            text = _prediction_text(result)
            if _UNIT_CELL_RE.fullmatch(text):
                per_cell[index] = [text]
    # 正负误差范围复核：窄格里“+2.4/-3.3”的 “/” 可能被读丢成 “+2.41-3.3”。
    glued: list[tuple[int, list]] = []
    for index, lines in enumerate(per_cell):
        if (
            len(lines) == 1
            and _GLUED_RANGE_RE.fullmatch(lines[0])
            and cell_images[index] is not None
        ):
            cell = cell_images[index]
            candidates = []
            if cell.shape[0] > 8 and cell.shape[1] > 8:
                candidates.append(_prepare_cell(cell[2:-2, 2:-2]))
            candidates.append(_prepare_cell(cell))
            candidates.append(_tight_cell(cell))
            glued.append((index, candidates))
    if glued:
        flat_candidates = [crop for _, crops in glued for crop in crops]
        results = recognizer.predict(flat_candidates, batch_size=8)
        offset = 0
        for index, crops in glued:
            for position in range(len(crops)):
                text = _prediction_text(results[offset + position])
                if _RANGE_PAIR_RE.fullmatch(text):
                    per_cell[index] = [text]
                    break
            offset += len(crops)
    for lines in per_cell:
        for position, line in enumerate(lines):
            lines[position] = _normalize_cell_unit(line)

    # 同行单位语境复核：一行里多数格是“数字+单位”时，把字母/数字粘连的
    # 同单位格（“SOdB”→“50dB”）用收紧裁图再识别一次；只有得到同单位
    # 的合法数值才采用，避免把普通字母格改坏。
    row_cells: dict[int, list[int]] = {}
    for index, rect in enumerate(rects):
        row_cells.setdefault(int(rect["row"]), []).append(index)
    unit_candidates: list[tuple[int, str, list]] = []
    seen: set[int] = set()
    for indexes in row_cells.values():
        unit_counts: dict[str, int] = {}
        for index in indexes:
            lines = per_cell[index]
            if len(lines) == 1:
                split = _split_numeric_unit(lines[0])
                if split:
                    unit_counts[split[1]] = unit_counts.get(split[1], 0) + 1
        if not unit_counts:
            continue
        unit, count = max(unit_counts.items(), key=lambda pair: pair[1])
        if count < 2:
            continue
        for index in indexes:
            lines = per_cell[index]
            if (
                index in seen
                or len(lines) != 1
                or cell_images[index] is None
                or _split_numeric_unit(lines[0])
            ):
                continue
            compact = lines[0].replace(" ", "")
            if not compact.endswith(unit):
                continue
            body = compact[: -len(unit)]
            if not body or not any(ch.isalpha() for ch in body):
                continue
            normalized = body.translate(_UNIT_DIGIT_CONFUSABLE)
            if not normalized.lstrip("+-").replace(".", "", 1).isdigit():
                continue
            cell = cell_images[index]
            crops = []
            if cell.shape[0] > 8 and cell.shape[1] > 8:
                crops.append(_prepare_cell(cell[2:-2, 2:-2]))
            crops.append(_prepare_cell(cell))
            crops.append(_tight_cell(cell))
            unit_candidates.append((index, unit, crops))
            seen.add(index)
    if unit_candidates:
        flat_candidates = [crop for _, _, crops in unit_candidates for crop in crops]
        results = recognizer.predict(flat_candidates, batch_size=8)
        offset = 0
        for index, unit, crops in unit_candidates:
            for position in range(len(crops)):
                split = _split_numeric_unit(_prediction_text(results[offset + position]))
                if split and split[1] == unit:
                    per_cell[index] = [split[0] + unit]
                    break
            offset += len(crops)
    return per_cell


def _vertical_merge_spans(binary, xs: list[int], ys: list[int]) -> dict[tuple[int, int], int]:
    """找出“局部横线”造成的竖跨表头格。

    两级表头里，组表头下方的横线往往只画在部分列带上（如“落入接收频段的
    杂散辐射上限”下面只有接收频段等三列有横线）。这条横线在未画到的列带
    里并不分隔单元格，若按整行切分会把“系统制式/发射频段”这类竖跨格切成
    上下两半、各自识别成残片。这里逐列检查每条内部横线是否真实存在，
    返回竖跨起止信息：{(row, col): span}，被覆盖的行记 0。
    """
    rows = len(ys) - 1
    cols = len(xs) - 1
    spans: dict[tuple[int, int], int] = {}
    if rows < 2 or cols < 1:
        return spans
    height, width = binary.shape
    absent: dict[tuple[int, int], bool] = {}
    for line_index in range(1, rows):
        y = ys[line_index]
        strip = binary[max(0, y - 2) : min(height, y + 3), :]
        if strip.shape[0] < 2:
            continue
        for column in range(cols):
            x1 = max(0, xs[column] + 3)
            x2 = min(width, xs[column + 1] - 3)
            if x2 - x1 < 10:
                continue
            band = strip[:, x1:x2]
            coverage = float((band > 0).any(axis=0).mean()) if band.size else 1.0
            if coverage < 0.45:
                absent[(line_index, column)] = True
    for column in range(cols):
        group_start = 0
        for line_index in range(1, rows):
            if absent.get((line_index, column)):
                continue
            if line_index - 1 > group_start:
                spans[(group_start, column)] = line_index - group_start
                for covered in range(group_start + 1, line_index):
                    spans[(covered, column)] = 0
            group_start = line_index
        if rows - 1 > group_start:
            spans[(group_start, column)] = rows - group_start
            for covered in range(group_start + 1, rows):
                spans[(covered, column)] = 0
    return spans


def _with_header_lines(binary, ys: list[int]) -> list[int]:
    """补检“只画在部分列上”的表头横线。

    两级表头的组表头横线常只画在部分列带上，投影覆盖率不到 detect_grid 的
    阈值而漏检，整段表头被当成一个高行。若表头行明显高于常规行（≥1.6 倍），
    在其行带里找一条长横线（最长连续着墨段占表宽 ≥30%）补作行边界。
    """
    height, width = binary.shape
    rows = len(ys) - 1
    if rows < 2 or width < 40:
        return ys
    heights = [ys[i + 1] - ys[i] for i in range(rows)]
    others = sorted(heights[1:])
    baseline = others[len(others) // 2] if others else heights[0]
    if baseline <= 0:
        return ys
    extra: list[int] = []
    for row in range(min(rows, 3)):
        if heights[row] < baseline * 1.6:
            continue
        start = ys[row] + max(2, heights[row] // 4)
        stop = ys[row] + heights[row] * 3 // 4
        best_y, best_run = 0, 0
        for y in range(max(1, start), min(height - 1, stop)):
            if min(abs(y - value) for value in ys + extra) < 6:
                continue
            band = binary[y - 1 : y + 2, :] > 0
            ink = band.any(axis=0)
            first = None
            last = None
            gap = 0
            longest = 0
            for x, painted in enumerate(ink):
                if painted:
                    if first is None:
                        first = x
                    last = x
                    gap = 0
                    longest = max(longest, last - first + 1)
                else:
                    gap += 1
                    if gap > 2 and first is not None:
                        first = None
                        last = None
                        gap = 0
            if first is not None:
                longest = max(longest, last - first + 1)
            if longest > best_run:
                best_y, best_run = y, longest
        if best_y and best_run >= width * 0.30:
            extra.append(best_y)
    if not extra:
        return ys
    return sorted(set(ys + extra))


def _band_has_vertical_line(
    binary, xs: list[int], ys: list[int], column: int, row: int, ratio: float = 0.85
) -> bool:
    """检查某一行的竖直格线 x=xs[column] 在该行带内是否真实存在（合并表头判断）。

    去倾斜后的线可能有 1–4 px 的横向漂移，所以在 ±4 px 内取“整列着墨比例”的最大值；
    真实格线接近 1.0，合并表头处只有文字笔画（<0.5）。
    """
    if column <= 0 or column >= len(xs) - 1:
        return True
    top, bottom = ys[row], ys[row + 1]
    x = xs[column]
    if bottom - top < 6:
        return True
    band = binary[top + 2 : bottom - 2, :]
    if band.shape[0] < 4:
        return True
    best = 0.0
    for offset in range(-4, 5):
        xx = x + offset
        if 0 <= xx < band.shape[1]:
            best = max(best, float((band[:, xx] > 0).mean()))
    return best >= ratio


def _complete_edges(positions: list[int], extent: int, margin_ratio: float = 0.05) -> tuple[list[int], bool]:
    """补齐漏检的表格外边界线：首/尾线离裁剪边缘过远时补 0 与 extent-1。"""
    if not positions or extent <= 0:
        return positions, False
    margin = max(2.0, extent * margin_ratio)
    padded = [int(value) for value in positions]
    changed = False
    if padded[0] > margin:
        padded.insert(0, 0)
        changed = True
    if padded[-1] < extent - margin:
        padded.append(extent - 1)
        changed = True
    return sorted(set(padded)), changed


def recognize_table(page_image, gray, block: dict, math_backfill: bool = False) -> dict:
    import cv2

    x1, y1, x2, y2 = [int(round(float(v))) for v in block["box"]]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(page_image.shape[1], x2), min(page_image.shape[0], y2)
    if x2 - x1 < 20 or y2 - y1 < 20:
        raise RuntimeError("表格区域过小")
    crop_gray = gray[y1:y2, x1:x2]
    binary = _binarize(crop_gray)
    crop_image = page_image[y1:y2, x1:x2]
    skew = _estimate_skew(binary)
    if skew:
        binary = _rotate(binary, skew, 0)
        crop_image = _rotate(crop_image, skew, (255, 255, 255))
    # 去掉表格外框外的杂线：外框内缩 1px 无必要，直接投影。
    xs, ys = detect_grid(binary)
    if len(xs) < 2 or len(ys) < 2:
        # 极少数残差倾斜：放宽单行阈值并容忍 3 行跨线。
        xs, ys = detect_grid(binary, min_ratio=0.35, band=3)
    # 表格外边界常因残余倾斜/透视漏检（右侧整列丢失）：跨度不足时用多带低阈值再试，
    # 再补齐首尾边界线，保证右侧列不会落在网格之外。
    grid_width, grid_height = binary.shape[1], binary.shape[0]
    if len(xs) >= 2 and (xs[-1] - xs[0]) < grid_width * 0.80:
        xs_wide, ys_wide = detect_grid(binary, min_ratio=0.30, band=5)
        if len(xs_wide) > len(xs):
            xs, ys = xs_wide, ys_wide
    xs, xs_padded = _complete_edges(xs, grid_width)
    ys, ys_padded = _complete_edges(ys, grid_height)
    grid_padded = xs_padded or ys_padded
    ys = _with_header_lines(binary, ys)
    rects = cell_rects(xs, ys, binary.shape[1], binary.shape[0])
    if len(xs) < 2 or len(ys) < 2 or not rects:
        raise RuntimeError(f"未检测到表格格线（竖线 {len(xs)} 条，横线 {len(ys)} 条）")
    row_spans = _vertical_merge_spans(binary, xs, ys)
    line_texts = _recognize_cells(
        crop_image, rects, (0, 0), row_spans=row_spans, ys=ys
    )
    texts = ["".join(lines) for lines in line_texts]
    math_stats = {"enabled": False, "candidates": 0, "applied": 0, "rejected": 0}
    if math_backfill:
        math_stats = _backfill_header_math(crop_image, rects, texts, (0, 0))
    rows = len(ys) - 1
    cols = len(xs) - 1
    index_of = {(rect["row"], rect["col"]): index for index, rect in enumerate(rects)}

    # 合并表头：某行带内竖线不存在时，右格并入左格（如“指”+“标”→“指标”）。
    cell_lines: dict[tuple[int, int], list[str]] = {
        key: list(line_texts[index]) for key, index in index_of.items()
    }
    # 表头数学回填（如“温度系数F”→“$F_{t}$”）只改了 texts，这里以回填结果为准。
    for key, index in index_of.items():
        if texts[index] and texts[index] != "".join(line_texts[index]):
            cell_lines[key] = [texts[index]]
    bad_verticals = detect_grid_bad_verticals(binary)
    merged_cells: set[tuple[int, int]] = set()
    merged_header = False
    merge_runs: list[tuple[int, int, int]] = []
    for row in range(rows):
        run_start = None
        run_end = None
        for column in range(1, cols):
            if _band_has_vertical_line(binary, xs, ys, column, row):
                if run_start is not None:
                    merge_runs.append((row, run_start, run_end))
                    run_start = run_end = None
            else:
                if run_start is None:
                    run_start = column - 1
                run_end = column
        if run_start is not None:
            merge_runs.append((row, run_start, run_end))
    union_runs: list[tuple[int, int, int]] = []
    for row, start, end in merge_runs:
        if end <= start:
            continue
        parts = [cell_lines.get((row, column), []) for column in range(start, end + 1)]
        joined = "".join("".join(part) for part in parts)
        if not joined:
            continue
        # 表头带里数学回填过的合并格保持原样，避免拼坏 `$F_{t}$`。
        if (
            row == 0
            and any("$" in "".join(part) for part in parts)
            and any(
                0 <= column - 1 < len(bad_verticals) and bad_verticals[column - 1] == 1
                for column in range(start + 1, end + 1)
            )
        ):
            merged_header = True
            continue
        if row == 0:
            merged_header = True
        cell_lines[(row, start)] = [joined]
        for column in range(start + 1, end + 1):
            cell_lines.pop((row, column), None)
            merged_cells.add((row, column))
        union_runs.append((row, start, end))

    # 合并区的文字常常在格线处被截断（如“上限”被切成“上降”落到相邻格），
    # 用合并后整块区域重新识别一次，结果非空才替换拼接文本。
    # 合并区可能含多行（如表 6.3 组表头“当…变化 /（假设…）”），单行识别器
    # 直接吃整块会串成乱码，所以仍按文本行切开分别识别。
    if union_runs:
        union_lines: list[list[str]] = []
        for row, start, end in union_runs:
            top = ys[row] + 3
            bottom = ys[row + 1] - 3
            left = xs[start] + 3
            right = xs[end + 1] - 3
            if bottom - top < 6 or right - left < 6:
                union_lines.append([])
                continue
            rect = {"row": 0, "col": 0, "x1": left, "y1": top, "x2": right, "y2": bottom}
            got = _recognize_cells(crop_image, [rect], (0, 0))
            union_lines.append([line for line in (got[0] if got else []) if line])
        for (row, start, end), lines in zip(union_runs, union_lines):
            if lines:
                cell_lines[(row, start)] = lines

    # 多行单元格展开成多个子行（数据块内多行文字），回填过公式的行保持单行。
    output_grid: list[list[str]] = []
    row_map: list[int] = []
    expanded = False
    for row in range(rows):
        columns_lines: list[list[str]] = []
        backfilled: dict[int, str] = {}
        for column in range(cols):
            if (row, column) in merged_cells:
                columns_lines.append([])
                continue
            lines = cell_lines.get((row, column), [])
            columns_lines.append(lines)
            index = index_of.get((row, column))
            if index is not None and texts[index].startswith("$"):
                backfilled[column] = texts[index]
        max_lines = max((len(lines) for lines in columns_lines), default=0)
        row_map.append(len(output_grid))
        # 多行单元格默认展开成子行（行跨度数据块，如表 11.5 的
        # “500MHz~12.75GHz … 频偏”大格）。但表头里多列同时出现的多行往往
        # 是同一格内的换行（如表 11.6 表头“GSM900接收频段 / (880~915 MHz)”），
        # 这时展开会造出假数据行；若所有续行都以括号开头，保持一行用 <br> 连接。
        continuation = [
            line
            for lines in columns_lines
            for line in lines[1:]
            if line.strip()
        ]
        continuation_format = bool(continuation) and all(
            line.strip().startswith(("(", "（")) for line in continuation
        )
        if max_lines > 1 and not backfilled and not continuation_format:
            expanded = True
            for line_index in range(max_lines):
                output_grid.append(
                    [
                        lines[line_index] if line_index < len(lines) else ""
                        for lines in columns_lines
                    ]
                )
        else:
            output_grid.append(
                [
                    backfilled.get(
                        column,
                        "<br>".join(lines) if len(lines) > 1 else (lines[0] if lines else ""),
                    )
                    for column, lines in enumerate(columns_lines)
                ]
            )

    rows = len(output_grid)
    grid = output_grid
    origin_x = 0 if skew else x1
    origin_y = 0 if skew else y1
    cells = []
    for rect, text in zip(rects, texts):
        if (rect["row"], rect["col"]) in merged_cells:
            text = ""
        cells.append(
            {
                "row": rect["row"],
                "col": rect["col"],
                "text": text,
                "box": [
                    origin_x + rect["x1"],
                    origin_y + rect["y1"],
                    origin_x + rect["x2"],
                    origin_y + rect["y2"],
                ],
            }
        )
    md = build_markdown(grid)
    html = build_html(grid)
    return {
        "grid": grid,
        "cells": cells,
        "rows": rows,
        "cols": cols,
        "row_map": row_map,
        "expanded": expanded,
        "markdown": md,
        "html": html,
        "grid_lines": {"x": xs, "y": ys},
        "grid_padded": grid_padded,
        "merged_header": merged_header,
        "skew_angle": skew,
        "math_backfill": math_stats,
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
    math_backfill = str(args.opts.get("math_backfill") or "0").lower() in {"1", "true", "yes", "on"}

    print(f"[table] 页面 {page_path.name}：{len(blocks)} 个表格区域", flush=True)
    items = []
    for block in blocks:
        region_id = str(block.get("region_id") or "")
        item_started = time.perf_counter()
        try:
            result = recognize_table(page_image, gray, block, math_backfill=math_backfill)
            item = {
                "id": region_id,
                "ok": True,
                "box": block.get("box"),
                "rows": result["rows"],
                "cols": result["cols"],
                "grid": result["grid"],
                "cells": result["cells"],
                "row_map": result.get("row_map"),
                "expanded": bool(result.get("expanded")),
                "markdown": result["markdown"],
                "html": result["html"],
                "grid_lines": result["grid_lines"],
                "grid_padded": result.get("grid_padded"),
                "merged_header": bool(result.get("merged_header")),
                "skew_angle": result.get("skew_angle", 0.0),
                "math_backfill": result["math_backfill"],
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
