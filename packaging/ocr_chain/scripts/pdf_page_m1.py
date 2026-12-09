"""M1：把 PDF 单页转成「结构 + 正文 + 行间公式」的 markdown。

流水线（每一步都在自己的环境里跑）：

1. 渲染页面（envs/tools，pypdfium2）；
2. 版面检测（envs/paddle，PP-DocLayout_plus-L，输出全部版面块）；
3. 涂白公式/编号/页眉/页码（envs/tools，Pillow）——文本 OCR 不接触公式像素；
4. 正文识别（envs/rapidocr，对涂白后的整页做行识别）；
5. 公式编号识别（envs/rapidocr，对每个编号裁剪图）；
6. 行间公式识别（envs/paddle 的 PP-FormulaNet_plus-M 或 envs/texo 的 Texo，批量一次加载；
   ``--sr`` 可在识别前做轻量超分，用于 T0-1 结论的复验）；
7. 组装：按阅读顺序输出 markdown、blocks.jsonl 与调试叠图。

M2（阶段 A）：版面检出的行内公式在视觉行内回填 $latex$；
M3（阶段 A.5）：补一道 Pix2Text MFD-1.5 行内公式检测，把 plus-L 没标出的行内符号
（如 ε_r、P_r、P_i）送同一批 plus-M 识别并回填；未检出/识别失败的保持原文。
"""

from __future__ import annotations

import argparse
import difflib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ocr_hub.registry import get as get_engine  # noqa: E402
from ocr_hub.runner import run_adapter_command, run_engine  # noqa: E402

PDF_DEFAULT = ROOT / "实用射频测试和测量.pdf"
TOOLS_PY = ROOT / "envs" / "tools" / "Scripts" / "python.exe"
PADDLE_ENV = {
    "PADDLE_PDX_CACHE_HOME": str(ROOT / "models" / "paddlex"),
    "PADDLE_PDX_MODEL_SOURCE": "bos",
    "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK": "True",
}
TEXT_LABELS = {
    "text",
    "doc_title",  # 章封面大标题（PP-DocLayout 对整页大标题的标注）
    "paragraph_title",
    "figure_title",
    "reference",
    "footnote",
    "aside_text",
    "abstract",
    "table_caption",
    "figure_caption",
}
FIGURE_LABELS = {"image", "chart", "figure", "diagram", "flowchart"}
MASKED_LABELS = "formula,formula_number,header,number,footer,table,chart,figure,diagram,flowchart"
TABLE_CACHE_SCHEMA = 3
TABLE_MATH_BACKFILL = True
FORMULA_ENGINES = {
    "ppformulanet-plus-m": {
        "adapter": "formula_batch",
        "venv": "paddle",
        "label": "PP-FormulaNet_plus-M",
        "env": PADDLE_ENV,
        "args": ["--model", "PP-FormulaNet_plus-M"],
    },
    "texo": {
        "adapter": "texo_batch",
        "venv": "texo",
        "label": "Texo",
        "env": {},
        "args": ["--model-dir", str(ROOT / "models" / "texo")],
    },
}
SR_CHOICES = ["none", "fsrcnn_x2", "fsrcnn_x3", "espcn_x2", "espcn_x3"]
RAPIDOCR_PY = ROOT / "envs" / "rapidocr" / "Scripts" / "python.exe"
INLINE_DETECT_SCRIPT = ROOT / "scripts" / "inline_detect.py"
MFD_MODEL = ROOT / "models" / "pix2text-mfd-1.5" / "pix2text-mfd-1.5.onnx"
INLINE_MAX = 16
INLINE_MIN_WIDTH = 28.0  # 150dpi 像素
INLINE_MIN_HEIGHT = 18.0
# 正文行内的小数学符号（如“D为方向性”里的 D、C）宽度不到 28 px；只要它落在
# 文本行内、且尺寸与行高相符，也允许进入行内公式链，否则会退化成正文文字。
INLINE_TEXT_MIN_WIDTH = 12.0  # 150dpi 像素
INLINE_TEXT_MIN_HEIGHT_RATIO = 0.45  # 相对行高
INLINE_TEXT_MAX_HEIGHT_RATIO = 1.15
INLINE_TEXT_MAX_WIDTH_RATIO = 1.25
INLINE_OVERLAP_SKIP = 0.2
INLINE_MIN_SCORE = 0.35
INLINE_PAD = 4
# 单符号行内公式的希腊字母兜底：小裁图识别常把 Γ 读成 T.、α 读成 a 等。
# 未涂白 OCR 行文本仍保留原始字符，可按 x 位置就近回填。
GREEK_LETTER_LATEX = {
    "Γ": r"\Gamma", "Δ": r"\Delta", "Θ": r"\Theta", "Λ": r"\Lambda",
    "Ξ": r"\Xi", "Π": r"\Pi", "Σ": r"\Sigma", "Φ": r"\Phi",
    "Ψ": r"\Psi", "Ω": r"\Omega", "α": r"\alpha", "β": r"\beta",
    "γ": r"\gamma", "δ": r"\delta", "ε": r"\varepsilon", "ζ": r"\zeta",
    "η": r"\eta", "θ": r"\theta", "ι": r"\iota", "κ": r"\kappa",
    "λ": r"\lambda", "μ": r"\mu", "ν": r"\nu", "ξ": r"\xi",
    "π": r"\pi", "ρ": r"\rho", "σ": r"\sigma", "τ": r"\tau",
    "υ": r"\upsilon", "φ": r"\varphi", "χ": r"\chi", "ψ": r"\psi",
    "ω": r"\omega",
}


def _no_window_kwargs() -> dict:
    """GUI 后端（pythonw）调用 tools 环境 python.exe 时不弹控制台窗口。"""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


# ---------------------------------------------------------------- 基础工具


def _run_tools(args: list[str], timeout_s: float = 600.0) -> dict:
    """在 envs/tools 里跑一个脚本，取它最后一行 JSON。"""
    proc = subprocess.run(
        [str(TOOLS_PY), *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
        **_no_window_kwargs(),
    )
    if proc.returncode != 0:
        raise RuntimeError(f"tools 脚本失败: {args}\n{proc.stderr[-2000:]}")
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    for line in reversed(lines):
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            continue
    raise RuntimeError(f"tools 脚本没有输出 JSON: {args}\n{proc.stdout[-2000:]}")


def _box_of(item: dict) -> tuple[float, float, float, float]:
    x1, y1, x2, y2 = item["box"]
    return float(x1), float(y1), float(x2), float(y2)


def _center(box: tuple[float, float, float, float]) -> tuple[float, float]:
    x1, y1, x2, y2 = box
    return (x1 + x2) / 2.0, (y1 + y2) / 2.0


def _line_box(item: dict) -> tuple[float, float, float, float] | None:
    """把引擎返回的框统一成 (x1, y1, x2, y2)：兼容四点多边形与平铺 4 值。"""
    box = item.get("box")
    if not box:
        return None
    try:
        if box and isinstance(box[0], (list, tuple)):
            xs = [float(point[0]) for point in box]
            ys = [float(point[1]) for point in box]
            return min(xs), min(ys), max(xs), max(ys)
        if len(box) == 4:
            x1, y1, x2, y2 = (float(v) for v in box)
            return x1, y1, x2, y2
    except (TypeError, ValueError, IndexError):
        return None
    return None


def _inside(point: tuple[float, float], box: tuple[float, float, float, float], expand: float = 0.0) -> bool:
    x, y = point
    x1, y1, x2, y2 = box
    return x1 - expand <= x <= x2 + expand and y1 - expand <= y <= y2 + expand


def _cjk(ch: str) -> bool:
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF
        or 0x3400 <= code <= 0x4DBF
        or 0x3000 <= code <= 0x303F
        or 0xFF00 <= code <= 0xFFEF
    )


def _join_lines(texts: list[str]) -> str:
    """中文行之间直接拼接，西文行之间补空格。"""
    out = ""
    for text in texts:
        text = text.strip()
        if not text:
            continue
        if not out:
            out = text
            continue
        prev, nxt = out[-1], text[0]
        # 版面把标题拆成“第4章”+“章 滤波器”时，连接处会出现重复字（章章），去掉一个。
        if prev == nxt and _cjk(prev) and len(text) > 1:
            text = text[1:]
        if not text:
            continue
        if _cjk(prev) or _cjk(nxt) or prev in "-/":
            out += text
        else:
            out += " " + text
    return out


def _order_segments(segments: list[dict]) -> list[dict]:
    """把 OCR 行/片段按视觉行聚类，再按 x 排序。

    只按 y1 排序会把同一行里字形高度不同的片段（括号、小数点）打乱顺序，也会把
    被涂白公式切断的同一行拆成前后错位的片段。这里用"中心 y 聚类 + 行内按 x"
    还原阅读顺序。
    """
    if not segments:
        return []
    rows = sorted(segments, key=lambda row: ((row["box"][1] + row["box"][3]) / 2.0, row["box"][0]))
    heights = [row["box"][3] - row["box"][1] for row in rows]
    median_h = sorted(heights)[len(heights) // 2] if heights else 20.0
    tolerance = max(6.0, median_h * 0.6)

    ordered: list[dict] = []
    current: list[dict] = []
    for row in rows:
        cy = (row["box"][1] + row["box"][3]) / 2.0
        if current:
            current_cy = sum((item["box"][1] + item["box"][3]) / 2.0 for item in current) / len(current)
            if abs(cy - current_cy) > tolerance:
                ordered.extend(sorted(current, key=lambda item: item["box"][0]))
                current = []
        current.append(row)
    if current:
        ordered.extend(sorted(current, key=lambda item: item["box"][0]))
    return ordered


def _map_formula_numbers(items: list[dict]) -> tuple[list[dict], dict[str, dict]]:
    """把公式编号框配给最近的公式：编号在公式右侧、纵向中心落在公式带内。"""
    formulas = [item for item in items if item.get("label") == "formula"]
    numbers = [item for item in items if item.get("label") == "formula_number"]
    number_of: dict[str, dict] = {}
    for formula in formulas:
        fbox = _box_of(formula)
        fcy = _center(fbox)[1]
        best = None
        best_dy = None
        for number in numbers:
            nbox = _box_of(number)
            ncy = _center(nbox)[1]
            if not (fbox[1] - 25 <= ncy <= fbox[3] + 25):
                continue
            if nbox[0] < fbox[2] - 30:  # 编号必须在公式右侧
                continue
            dy = abs(ncy - fcy)
            if best_dy is None or dy < best_dy:
                best, best_dy = number, dy
        if best is not None:
            number_of[formula["region_id"]] = best
    return formulas, number_of


def _normalize_number(text: str) -> str:
    text = re.sub(r"\s+", "", text or "")
    text = text.replace("（", "(").replace("）", ")").replace("【", "(").replace("】", ")")
    match = re.search(r"\(?\s*([0-9]+(?:\.[0-9]+)?)\s*\)?", text)
    return match.group(1) if match else ""


def _sanity_check_latex(latex: str) -> tuple[bool, str]:
    """轻量 LaTeX 健全性检查：非空、花括号配平、没有明显残片。"""
    if not latex or not latex.strip():
        return False, "empty"
    depth = 0
    index = 0
    while index < len(latex):
        ch = latex[index]
        if ch == "\\":
            index += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False, "unbalanced_braces"
        index += 1
    if depth != 0:
        return False, "unbalanced_braces"
    if re.search(r"\\frac\s*\{\s*\}\s*\{", latex):
        return False, "empty_frac"
    return True, ""


# ---------------------------------------------------------------- 各阶段


def ensure_page(pdf: Path, page: int, dpi: int, pages_dir: Path) -> Path:
    target = pages_dir / f"page-{page:04d}.png"
    if target.is_file():
        return target
    print(f"[m1] 渲染第 {page} 页 -> {target}", flush=True)
    _run_tools(
        [
            str(ROOT / "scripts" / "render_pdf_pages.py"),
            "--pdf",
            str(pdf),
            "--pages",
            str(page),
            "--dpi",
            str(dpi),
            "--out",
            str(pages_dir),
        ],
        timeout_s=1800.0,
    )
    if not target.is_file():
        raise RuntimeError(f"渲染后没有找到页面图片: {target}")
    return target


def detect_layout(page_png: Path, work_dir: Path, force: bool = False) -> dict:
    layout_path = work_dir / f"{page_png.stem}.layout.json"
    crops_dir = work_dir / "crops"
    if layout_path.is_file() and not force:
        cached = json.loads(layout_path.read_text(encoding="utf-8"))
        if cached.get("ok", True):
            print(f"[m1] 复用版面结果 {layout_path}", flush=True)
            return cached
        # 之前失败的结果不能复用（例如环境变量缺失导致 paddle 导入失败）
        print(f"[m1] 忽略上次失败的版面缓存 {layout_path}", flush=True)
        layout_path.unlink(missing_ok=True)
    print("[m1] 版面检测（PP-DocLayout_plus-L）…", flush=True)
    result = run_adapter_command(
        "paddle",
        "layout_blocks",
        ["--image", str(page_png), "--out-dir", str(crops_dir)],
        env_extra=PADDLE_ENV,
        timeout_s=1800.0,
    )
    if not result.get("ok"):
        # 版面失败时不能继续，否则会产出「有标题无正文」的空 markdown
        raise RuntimeError("版面检测失败：" + str(result.get("error") or result))
    layout_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def mask_page(page_png: Path, layout: dict, work_dir: Path, debug: bool, keep: list[str] | None = None) -> Path:
    layout_path = work_dir / f"{page_png.stem}.layout.json"
    masked_path = work_dir / f"{page_png.stem}.masked.png"
    debug_path = work_dir / f"{page_png.stem}.debug.png" if debug else ""
    extra: list[str] = []
    if keep:
        extra.extend(["--keep", ",".join(keep)])
    print("[m1] 涂白公式/编号/页眉页码区…", flush=True)
    info = _run_tools(
        [
            str(ROOT / "scripts" / "mask_formulas.py"),
            "--page",
            str(page_png),
            "--layout",
            str(layout_path),
            "--out",
            str(masked_path),
            "--labels",
            MASKED_LABELS,
            "--fill",
            "auto",
            *extra,
            *(["--debug-out", str(debug_path)] if debug_path else []),
        ]
    )
    if not masked_path.is_file():
        raise RuntimeError("涂白失败：" + json.dumps(info, ensure_ascii=False))
    return masked_path


def _iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    if x2 <= x1 or y2 <= y1:
        return 0.0
    inter = (x2 - x1) * (y2 - y1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def detect_inline_formulas(page_png: Path, layout: dict, work_dir: Path, dpi: int, force: bool = False) -> dict:
    """用 Pix2Text MFD-1.5（ONNX）补检行内公式（embedding），并入 layout；只增不改 plus-L 的结构。"""
    info = {"detected": 0, "added": 0, "infer_ms": None}
    if not INLINE_DETECT_SCRIPT.is_file() or not MFD_MODEL.is_file() or not RAPIDOCR_PY.is_file():
        print("[m1] 跳过行内公式检测（缺少 MFD 模型或 rapidocr 环境）", flush=True)
        return info
    cache = work_dir / f"{page_png.stem}.inline.json"
    if cache.is_file() and not force:
        payload = json.loads(cache.read_text(encoding="utf-8"))
        print(f"[m1] 复用行内公式检测 {cache}", flush=True)
    else:
        print("[m1] 行内公式检测（Pix2Text MFD-1.5）…", flush=True)
        out = work_dir / f"{page_png.stem}.inline.raw.json"
        completed = subprocess.run(
            [
                str(RAPIDOCR_PY),
                str(INLINE_DETECT_SCRIPT),
                "--image",
                str(page_png),
                "--model",
                str(MFD_MODEL),
                "--out",
                str(out),
                "--imgsz",
                "1280",
                "--conf",
                "0.25",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600.0,
            **_no_window_kwargs(),
        )
        if completed.returncode != 0 or not out.is_file():
            tail = (completed.stderr or completed.stdout or "")[-300:]
            print(f"[m1] 行内公式检测失败，跳过：{tail}", flush=True)
            return info
        payload = json.loads(out.read_text(encoding="utf-8"))
        cache.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    detections = payload.get("detections") or []
    info["detected"] = sum(1 for det in detections if det.get("type") == "embedding")
    info["infer_ms"] = payload.get("infer_ms")
    items = layout.get("items") or []
    occupied = [
        _box_of(item)
        for item in items
        if item.get("label") in {"formula", "formula_number"} and item.get("box")
    ]
    table_boxes = [
        _box_of(item)
        for item in items
        if item.get("label") == "table" and item.get("box")
    ]
    text_boxes = [
        _box_of(item)
        for item in items
        if item.get("label") in TEXT_LABELS and len(_box_of(item)) == 4
    ]
    scale = dpi / 150.0
    crops_dir = work_dir / "crops"
    crops_dir.mkdir(parents=True, exist_ok=True)
    used = {str(item.get("region_id")) for item in items}
    added: list[dict] = []
    page_image = None
    for det in detections:
        if det.get("type") != "embedding":
            continue
        box = [float(v) for v in det.get("box") or []]
        if len(box) != 4:
            continue
        width, height = box[2] - box[0], box[3] - box[1]
        if float(det.get("score") or 0.0) < INLINE_MIN_SCORE:
            continue
        if width < INLINE_MIN_WIDTH * scale or height < INLINE_MIN_HEIGHT * scale:
            # 正文行内的小符号：落在文本行内、高度与行高相符才放行，避免把标点、
            # 上下标碎片也收进来。
            line = next((text_box for text_box in text_boxes if _inside(_center(box), text_box)), None)
            if line is None:
                continue
            line_height = line[3] - line[1]
            if (
                line_height <= 0
                or width < INLINE_TEXT_MIN_WIDTH * scale
                or height < line_height * INLINE_TEXT_MIN_HEIGHT_RATIO
                or height > line_height * INLINE_TEXT_MAX_HEIGHT_RATIO
                or width > line_height * INLINE_TEXT_MAX_WIDTH_RATIO
            ):
                continue
        # 表格内部的数字/符号不是行内公式。表格框很大，IoU 很小，必须用
        # “中心点落在表格内”判断，否则会把整张表的单元格数字塞进 INLINE_MAX。
        if any(_inside(_center(box), table, 0.0) for table in table_boxes):
            continue
        if any(_iou(box, other) > INLINE_OVERLAP_SKIP for other in occupied):
            continue
        index = 1
        while f"mfd-{index:02d}" in used:
            index += 1
        rid = f"mfd-{index:02d}"
        used.add(rid)
        if page_image is None:
            from PIL import Image

            page_image = Image.open(page_png).convert("RGB")
        pad = int(round(INLINE_PAD * scale))
        crop_box = (
            max(0, int(box[0]) - pad),
            max(0, int(box[1]) - pad),
            min(page_image.width, int(box[2]) + pad),
            min(page_image.height, int(box[3]) + pad),
        )
        crop = page_image.crop(crop_box)
        crop = crop.resize((crop.width * 2, crop.height * 2), Image.LANCZOS)
        canvas = Image.new("RGB", (crop.width + 48, crop.height + 48), "white")
        canvas.paste(crop, (24, 24))
        crop_path = crops_dir / f"{rid}.png"
        canvas.save(crop_path)
        added.append(
            {
                "label": "formula",
                "score": det.get("score"),
                "box": box,
                "region_id": rid,
                "crop": str(crop_path),
                "source": "mfd",
            }
        )
        if len(added) >= INLINE_MAX:
            break
    # MFD 偶尔把相邻符号/同一个公式拆出“父框+子框”：父框与子框横向重叠大于
    # 纵向重叠、父框明显更大时，保留子框、丢弃父框，否则同一公式会被插两次
    # 或挤占相邻公式的位置（p103 `S11/S22/S33`、p235 多子式）。
    if len(added) > 1:
        kept_added = []
        for item in added:
            box = tuple(item["box"])
            area = (box[2] - box[0]) * (box[3] - box[1])
            covered = False
            for other in added:
                if other is item:
                    continue
                obox = tuple(other["box"])
                oarea = (obox[2] - obox[0]) * (obox[3] - obox[1])
                inter_x = min(box[2], obox[2]) - max(box[0], obox[0])
                inter_y = min(box[3], obox[3]) - max(box[1], obox[1])
                if inter_x <= 0 or inter_y <= 0 or oarea <= 0:
                    continue
                covered_ratio = inter_x * inter_y / oarea
                if covered_ratio >= 0.9 and area >= oarea * 1.8 and inter_x > inter_y:
                    covered = True
                    break
            if not covered:
                kept_added.append(item)
        info["overlap_parents_dropped"] = len(added) - len(kept_added)
        added = kept_added
    if added:
        items.extend(added)
        layout["items"] = items
        # 版面 JSON 会被 mask_formulas.py 重新读取，必须把新增块写回去，否则行内区不会被涂白
        layout_path = work_dir / f"{page_png.stem}.layout.json"
        layout_path.write_text(json.dumps(layout, ensure_ascii=False, indent=2), encoding="utf-8")
    info["added"] = len(added)
    print(f"[m1] 行内公式检测：MFD 检出 {info["detected"]} 个，过滤后纳入 {len(added)} 个", flush=True)
    return info


def ocr_text(masked_png: Path, label: str = "涂白后的整页") -> dict:
    print(f"[m1] 正文识别（rapidocr，{label}）…", flush=True)
    return run_engine(get_engine("rapidocr"), masked_png, timeout_s=600.0)


def ocr_number_crop(crop: Path) -> dict:
    return run_engine(get_engine("rapidocr"), crop, timeout_s=120.0)


def _estimate_display_em(text: str) -> float:
    """按字形宽度粗略估算一段文字的显示宽度（以行高 1em 为单位）。"""
    total = 0.0
    for char in text:
        if ord(char) > 0x2E7F:
            total += 1.0
        elif char in "，。、；：！？“”‘’（）《》【】…—·":
            total += 0.6
        else:
            total += 0.55
    return total


def _recover_short_lines(masked_png: Path, text_result: dict, work_dir: Path) -> tuple[dict, int]:
    """长行被 RapidOCR 压成符号时，用 PaddleOCR 对整行条带复核；仅替换明显变长的行。"""
    from PIL import Image

    items = [dict(item) for item in text_result.get("items") or []]
    heights = []
    for item in items:
        box = _line_box(item)
        if box is not None:
            heights.append(box[3] - box[1])
    if not heights:
        return text_result, 0
    heights.sort()
    median_h = heights[len(heights) // 2]
    if median_h <= 0:
        return text_result, 0
    recheck_dir = work_dir / "text_recheck"
    recheck_dir.mkdir(parents=True, exist_ok=True)
    checked = 0
    changed = 0
    for index, item in enumerate(items):
        box = _line_box(item)
        if box is None:
            continue
        x0, y0, x1, y1 = box
        width = x1 - x0
        height = y1 - y0
        if height < 24 or width < 6 * height:
            continue
        recognized = _estimate_display_em(str(item.get("text") or ""))
        if recognized >= 0.55 * (width / height):
            continue
        if checked >= 4:
            break
        checked += 1
        with Image.open(masked_png) as page:
            crop = page.crop(
                (max(0, int(x0) - 4), max(0, int(y0) - 3), int(x1) + 4, int(y1) + 3)
            )
        strip_path = recheck_dir / f"line-{index:03d}.png"
        crop.save(strip_path)
        try:
            result = run_engine(get_engine("paddleocr"), strip_path, timeout_s=180.0)
        except Exception as exc:  # 复核失败时保留原识别
            print(f"[m1] 短行复核失败 {index}: {exc}", flush=True)
            continue
        texts = [
            str(line.get("text") or "").strip()
            for line in result.get("items") or []
            if str(line.get("text") or "").strip()
        ]
        candidate = "".join(texts)
        if len(candidate) > len(str(item.get("text") or "")) + 2:
            item["text"] = candidate
            item["score"] = max(float(item.get("score") or 0.0), 0.6)
            item["rechecked"] = True
            changed += 1
    short_checked = 0
    short_changed = 0
    for index, item in enumerate(items):
        if item.get("rechecked"):
            continue
        box = _line_box(item)
        if box is None:
            continue
        x0, y0, x1, y1 = box
        text = str(item.get("text") or "").strip()
        if not text or len(text) > 3:
            continue
        if x1 - x0 < 60:
            continue
        if short_checked >= 4:
            break
        short_checked += 1
        with Image.open(masked_png) as page:
            crop = page.crop((max(0, int(x0) - 4), max(0, int(y0) - 3), int(x1) + 4, int(y1) + 3))
        strip_path = recheck_dir / f"short-{index:03d}.png"
        crop.save(strip_path)
        try:
            result = run_engine(get_engine("rapidocr"), strip_path, timeout_s=120.0)
        except Exception as exc:  # 复核失败时保留原识别
            print(f"[m1] 短词复核失败 {index}: {exc}", flush=True)
            continue
        texts = [
            str(line.get("text") or "").strip()
            for line in result.get("items") or []
            if str(line.get("text") or "").strip()
        ]
        candidate = " ".join(texts).strip()
        suffix = candidate[len(text):] if candidate.startswith(text) else ""
        if suffix.strip() and re.fullmatch(r"[0-9 .,·]+", suffix.strip()):
            continue
        if len(candidate) > len(text) + 1 and not re.search(r"[\\^_{}]", candidate):
            item["text"] = candidate
            item["score"] = max(float(item.get("score") or 0.0), 0.6)
            item["rechecked"] = True
            short_changed += 1
    if short_checked:
        print(f"[m1] 短词复核 {short_checked} 行，补全 {short_changed} 行", flush=True)
    if checked:
        print(f"[m1] 短行复核 {checked} 行，补全 {changed} 行", flush=True)
    merged = dict(text_result)
    merged["items"] = items
    return merged, changed


def ocr_formulas(crops: list[dict], work_dir: Path, engine: str = "ppformulanet-plus-m", sr: str = "none") -> dict[str, dict]:
    """批量识别行间公式；返回 region_id -> 结果。"""
    if not crops:
        return {}
    spec = FORMULA_ENGINES.get(engine)
    if spec is None:
        raise SystemExit(f"未知公式引擎 {engine!r}；可选: {', '.join(FORMULA_ENGINES)}")
    manifest = work_dir / "formula_manifest.json"
    manifest.write_text(json.dumps(crops, ensure_ascii=False, indent=2), encoding="utf-8")
    sr_note = "" if sr == "none" else f"，超分 {sr}"
    print(f"[m1] 行间公式识别（{spec['label']}{sr_note}，{len(crops)} 个）…", flush=True)
    opts = [f"manifest={manifest}"]
    if sr != "none":
        opts.append(f"sr={sr}")
    result = run_adapter_command(
        spec["venv"],
        spec["adapter"],
        [*spec["args"], *[value for opt in opts for value in ("--opt", opt)]],
        env_extra=spec["env"],
        timeout_s=3600.0,
    )
    out: dict[str, dict] = {}
    for item in result.get("items") or []:
        out[str(item.get("id"))] = item
    return out


_INLINE_LEADING_ARTIFACT_RE = re.compile(r"^(?:\\(?:cdot|cdots|ldots|bullet|circ|ast)\s*)+")
_INLINE_LEADING_STRAY_RE = re.compile(r"^(?:i|l|I|1)\s+(?=[A-Za-z]+\s*[_^])")
_INLINE_LEADING_DOT_RE = re.compile(r"^\.\s*(?=[A-Za-z\\])")
_INLINE_LEADING_PRIME_RE = re.compile(r"^(?:\^\{(?:\\prime|\\backprime|')\})+")
_INLINE_LEADING_PUNCT_RE = re.compile(r"^[,，;；:：、]\s*")
_INLINE_TRAILING_PUNCT_RE = re.compile(r"\s*[,，;；:：、.。]\s*$")
_INLINE_TRAILING_ARTIFACT_RE = re.compile(r"(?:\^\{(?:\\prime|\\backprime|')})+$")


def _strip_inline_artifacts(latex: str) -> str:
    """去掉行内公式裁图带入的邻字残影（前导 CJK 笔画、首尾撇号等）。"""
    result = str(latex or "").strip()
    if not result:
        return result
    previous = None
    while previous != result:
        previous = result
        result = _INLINE_LEADING_PRIME_RE.sub("", result).strip()
        result = _INLINE_LEADING_ARTIFACT_RE.sub("", result).strip()
        result = _INLINE_LEADING_STRAY_RE.sub("", result).strip()
        result = _INLINE_LEADING_DOT_RE.sub("", result).strip()
        result = _INLINE_LEADING_PUNCT_RE.sub("", result).strip()
        result = _INLINE_TRAILING_PUNCT_RE.sub("", result).strip()
        result = _INLINE_TRAILING_ARTIFACT_RE.sub("", result).strip()
    return result


def _normalize_inline_latex(latex: str) -> str:
    """把重识别常见的 fraktur 单字母下标归一成普通斜体变量。"""
    latex = _strip_inline_artifacts(latex)
    match = re.fullmatch(r"([A-Za-z])_\{\\mathfrak\{([A-Za-z])\}\}", latex)
    if match:
        return f"{match.group(1)}_{{{match.group(2)}}}"
    return latex


# 行内/行间公式里的大写缩写被模型误识（如 VSWR→VSNR）时，用本页正文做
# 一致性校正：仅在同一位置只差一个“易混字符”、且正文出现该词≥2 次、
# 误识词全文未出现时替换，避免凭空造词。
_ACRONYM_TOKEN_RE = re.compile(r"(?<![A-Za-z\\])([A-Z]{3,6})(?![A-Za-z0-9_])")
_ACRONYM_CONFUSABLE = {
    frozenset(pair) for pair in ("NW", "NM", "WN", "MW", "RA", "AR", "OQ", "LI", "IL", "OC", "CO")
}


def _acronym_candidates(token: str, corpus: str) -> list[str]:
    found: list[str] = []
    for word in re.findall(r"(?<![A-Za-z])[A-Z]{3,6}(?![A-Za-z])", corpus):
        if word == token or len(word) != len(token) or word in found:
            continue
        diff = [(left, right) for left, right in zip(token, word) if left != right]
        if len(diff) != 1 or frozenset(diff[0]) not in _ACRONYM_CONFUSABLE:
            continue
        if corpus.count(word) >= 2:
            found.append(word)
    return found


def _correct_latex_acronyms(
    inline_latex: dict[str, str], display_latex: dict[str, str], text_result: dict
) -> None:
    """用本页正文的缩写写法校正公式内部的 OCR 误识（VSNR→VSWR 一类）。"""
    corpus = "\n".join(
        str(item.get("text") or "") for item in text_result.get("items") or []
    )
    if not corpus:
        return

    def fix(latex: str) -> str:
        def replace(match: re.Match) -> str:
            token = match.group(1)
            if token in corpus:
                return token
            candidates = _acronym_candidates(token, corpus)
            return candidates[0] if candidates else token

        return _ACRONYM_TOKEN_RE.sub(replace, latex)

    for target in (inline_latex, display_latex):
        for region_id, latex in list(target.items()):
            target[region_id] = fix(latex)


def _retry_inline_formulas(
    items: list[dict],
    formulas: dict[str, dict],
    number_of: dict[str, dict],
    work_dir: Path,
    engine: str,
) -> tuple[dict[str, dict], int, int]:
    """对清洗失败的单个行内公式做一次无超分重识别。

    首次识别带 espcn_x3 时，b09 的 P_a 会被读成 P_{面}；关闭超分、裁图加
    白边后能恢复成 P_{mathfrak{a}}。这里只重试“清洗后为空”的公式，不
    动已经合法的结果，避免 F_a 这类小图被重识别成 F_{mathfrak{g}}。
    """
    from PIL import Image

    pending = []
    for item in items:
        if item.get("label") != "formula" or not item.get("crop"):
            continue
        rid = str(item.get("region_id"))
        if rid in number_of:
            continue
        raw = str((formulas.get(rid) or {}).get("latex") or "")
        allow_single = bool((formulas.get(rid) or {}).get("single_letter_recheck"))
        if _sanitize_inline_math(raw, allow_single=allow_single):
            continue
        pending.append(item)
    if not pending:
        return formulas, 0, 0

    retry_dir = work_dir / "retry"
    retry_dir.mkdir(parents=True, exist_ok=True)
    crops = []
    for item in pending:
        rid = str(item["region_id"])
        try:
            image = Image.open(item["crop"]).convert("RGB")
        except OSError:
            continue
        canvas = Image.new("RGB", (image.width + 64, image.height + 64), "white")
        canvas.paste(image, (32, 32))
        path = retry_dir / f"{rid}.png"
        canvas.save(path)
        crops.append({"id": rid, "image": str(path)})
    if not crops:
        return formulas, 0, 0

    print(f"[m1] 行内公式清洗失败，关闭超分重识别 {len(crops)} 个…", flush=True)
    retried = ocr_formulas(crops, retry_dir, engine=engine, sr="none")
    recovered = 0
    for item in pending:
        rid = str(item["region_id"])
        result = retried.get(rid) or {}
        latex = _sanitize_inline_math(str(result.get("latex") or ""))
        if not latex:
            continue
        latex = _normalize_inline_latex(latex)
        formulas[rid] = {**result, "latex": latex, "retry": True}
        recovered += 1
    return formulas, len(crops), recovered


def _box_center(box) -> tuple[float, float]:
    points = [(float(point[0]), float(point[1])) for point in box if len(point) >= 2]
    if not points:
        return 0.0, 0.0
    return (
        sum(point[0] for point in points) / len(points),
        sum(point[1] for point in points) / len(points),
    )


def _recheck_single_letter_inline(
    items: list[dict],
    formulas: dict[str, dict],
    number_of: dict[str, dict],
    work_dir: Path,
) -> tuple[dict[str, dict], int]:
    """单字母行内公式二次复核。

    plus-M 对 ``D``/``C`` 这类单字母会丢字或大小写出错；``_sanitize_inline_math``
    又会把单字符一律丢弃。这里把候选裁图竖排成一张图，用正文同款 RapidOCR
    复核一次（只起一个子进程）；复核字母一致时才标记 ``single_letter_recheck``，
    允许清洗规则放行。
    """
    from PIL import Image

    singles: list[tuple[dict, str]] = []
    for item in items:
        rid = str(item.get("region_id"))
        if item.get("label") != "formula" or not item.get("crop") or rid in number_of:
            continue
        raw = str((formulas.get(rid) or {}).get("latex") or "")
        stripped = re.sub(r"\\[A-Za-z]+", "", raw)
        stripped = re.sub(r"[{}()\[\]\s$]", "", stripped)
        if re.fullmatch(r"[A-Za-z]", stripped):
            singles.append((item, stripped))
    if not singles:
        return formulas, 0

    recheck_dir = work_dir / "retry"
    recheck_dir.mkdir(parents=True, exist_ok=True)
    images: list[tuple[object, int]] = []
    bands: list[tuple[dict, str, int, int]] = []
    top = 24
    width = 0
    for item, letter in singles:
        try:
            image = Image.open(item["crop"]).convert("RGB")
        except OSError:
            continue
        images.append((image, top))
        bands.append((item, letter, top, top + image.height))
        width = max(width, image.width)
        top += image.height + 24
    if not images:
        return formulas, 0
    canvas = Image.new("RGB", (width + 48, top + 24), "white")
    for image, y0 in images:
        canvas.paste(image, (24, y0))
    montage = recheck_dir / "single-letters.png"
    canvas.save(montage)

    print(f"[m1] 单字母行内公式复核 {len(bands)} 个…", flush=True)
    result = ocr_number_crop(montage)
    detected: dict[str, tuple[str, float]] = {}
    for line in result.get("items") or []:
        text = str(line.get("text") or "").strip()
        if not re.fullmatch(r"[A-Za-z]", text):
            continue
        _cx, cy = _box_center(line.get("box") or [])
        for item, _letter, y0, y1 in bands:
            if y0 - 6 <= cy <= y1 + 6:
                detected[str(item["region_id"])] = (text, float(line.get("score") or 0.0))
                break

    changed = 0
    for item, letter in singles:
        rid = str(item["region_id"])
        found = detected.get(rid)
        chosen = letter
        extra: dict = {}
        if found is not None:
            text, score = found
            # 只有“同字母、大小写不同”才采用复核结果（D/l 与 D 不算），否则保留
            # plus-M 的字母，避免把 D 复核成 O 这类新错误。
            if text.lower() == letter.lower():
                chosen = text
            extra = {"recheck_text": text, "recheck_score": round(score, 4)}
        # 单字母统一写成裸字母：模型常输出 \pmb{I}、\mathrm{D} 这类带样式的
        # 结果，既不是单字符（能绕过清洗）又会渲染成粗体/错误样式。
        formulas[rid] = {
            **(formulas.get(rid) or {}),
            "latex": chosen,
            "single_letter_recheck": True,
            **extra,
        }
        changed += 1
    return formulas, changed


def ocr_tables(page_png: Path, layout: dict, work_dir: Path, force: bool = False) -> dict[str, dict]:
    """识别版面里的表格区域（T1：OpenCV 线框 + PP-OCRv6 单元格识别）；返回 region_id -> 结果。"""
    blocks = [item for item in layout.get("items") or [] if item.get("label") == "table"]
    cache = work_dir / f"{page_png.stem}.tables.json"
    payload = None
    if cache.is_file() and not force:
        try:
            cached = json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cached = None
        if cached is not None and cached.get("schema") == TABLE_CACHE_SCHEMA:
            print(f"[m1] 复用表格识别结果 {cache}", flush=True)
            payload = cached
        else:
            print("[m1] 表格缓存版本过期，重新识别", flush=True)
    if payload is None:
        if not blocks:
            payload = {"schema": TABLE_CACHE_SCHEMA, "items": []}
        else:
            layout_path = work_dir / f"{page_png.stem}.layout.json"
            print(f"[m1] 表格识别（OpenCV 线框 + PP-OCRv6_medium_rec，{len(blocks)} 个）…", flush=True)
            payload = run_adapter_command(
                "paddle",
                "table_ocr",
                [
                    "--image",
                    str(page_png),
                    "--opt",
                    f"layout={layout_path}",
                    "--opt",
                    f"math_backfill={1 if TABLE_MATH_BACKFILL else 0}",
                ],
                env_extra=PADDLE_ENV,
                timeout_s=1800.0,
            )
            payload["schema"] = TABLE_CACHE_SCHEMA
            cache.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {str(item.get("id")): item for item in payload.get("items") or []}


# ---------------------------------------------------------------- 组装


def _visual_rows(segments: list[dict]) -> list[list[dict]]:
    """把同一视觉行的 OCR 片段聚成一排。

    行内公式被涂白后，正文 OCR 往往把一行切成「式中，」「为反射功率，」等多个
    片段，行内公式框正好落在片段之间的空隙里。这里先按中心 y 聚行，再按 x 排序，
    供 assemble 把片段与 $latex$ 一起交织。
    """
    if not segments:
        return []
    rows = sorted(segments, key=lambda row: ((row["box"][1] + row["box"][3]) / 2.0, row["box"][0]))
    heights = [row["box"][3] - row["box"][1] for row in rows]
    median_h = sorted(heights)[len(heights) // 2] if heights else 20.0
    tolerance = max(6.0, median_h * 0.6)
    groups: list[list[dict]] = []
    current: list[dict] = []
    for row in rows:
        cy = (row["box"][1] + row["box"][3]) / 2.0
        if current:
            current_cy = sum((item["box"][1] + item["box"][3]) / 2.0 for item in current) / len(current)
            if abs(cy - current_cy) > tolerance:
                groups.append(current)
                current = []
        current.append(row)
    if current:
        groups.append(current)
    return [sorted(group, key=lambda item: item["box"][0]) for group in groups]


def _insert_sites_from_raw(text: str, raw_text: str) -> list[tuple[int, str]]:
    """未涂白行相对涂白行“多出来”的片段，即公式残影及其插入位置。"""
    if not raw_text or raw_text == text:
        return []
    sites: list[tuple[int, str]] = []
    matcher = difflib.SequenceMatcher(None, text, raw_text, autojunk=False)
    for tag, i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag != "insert":
            continue
        piece = raw_text[j1:j2]
        if not piece.strip():
            continue
        # 行首/行尾混入的相邻行文字（以汉字开头）不是公式残影；以拉丁字母、
        # 数字或数学符号开头的混合片段（如“S11（输入VSWR)。”）是公式残影，
        # 保留其插入点，由切点对齐负责舍弃多余的字。
        if re.match(r"[\u4e00-\u9fff]", piece.lstrip()):
            continue
        sites.append((i1, piece))
    return sites


def _aligned_cuts(
    holes: list[tuple[float, float]],
    predicted: list[int],
    text: str,
    raw_text: str | None,
) -> list[int] | None:
    """用未涂白行文本校正切点；不可信时返回 None，交给比例+标点回退。"""
    sites = _insert_sites_from_raw(text, raw_text or "")
    if len(sites) < len(holes):
        return None
    cuts: list[int] = []
    cursor = 0
    last_pos = 0
    for expected in predicted:
        best: tuple[int, int] | None = None
        for site_index in range(cursor, len(sites)):
            pos = sites[site_index][0]
            if pos < last_pos:
                continue
            if best is None or abs(pos - expected) < abs(best[1] - expected):
                best = (site_index, pos)
        if best is None or abs(best[1] - expected) > 8:
            return None
        cursor = best[0] + 1
        last_pos = best[1]
        cuts.append(best[1])
    return cuts


def _raw_line_text(
    lines: list[tuple[tuple[float, float, float, float], str]],
    box: tuple[float, float, float, float],
) -> str | None:
    """取与视觉行位置最接近的未涂白 OCR 行文本。"""
    if not lines:
        return None
    x1, y1, x2, y2 = box
    best: tuple[float, str] | None = None
    for line_box, text in lines:
        overlap = min(y2, line_box[3]) - max(y1, line_box[1])
        if overlap <= 0:
            continue
        x_overlap = min(x2, line_box[2]) - max(x1, line_box[0])
        if x_overlap <= 0:
            continue
        score = overlap + min(x_overlap, 50.0) * 0.01
        if best is None or score > best[0]:
            best = (score, text)
    return best[1] if best else None


def _is_subsequence(short: str, long: str) -> bool:
    """short 是否为 long 的子序列（允许 long 中多出若干字符）。"""
    iterator = iter(long)
    return all(char in iterator for char in short)


# 子图题被布局模型漏检时（如 p179 图 9.4 的“（b）测量结果”），布局里没有
# 对应块，但整页未涂白 OCR 行里仍有这条文字；按几何关系挂回图片。
_SUB_CAPTION_LINE_RE = re.compile(r"^[（(]\s*[a-zA-Z]\s*[）)]")


def _attach_raw_subcaptions(blocks: list[dict], raw_text_result: dict | None) -> int:
    """用整页未涂白 OCR 行补齐被布局漏检的子图题，返回补上的数量。"""
    if not raw_text_result:
        return 0
    lines: list[tuple[tuple[float, float, float, float], str]] = []
    for item in raw_text_result.get("items") or []:
        text = str(item.get("text") or "").strip()
        box = _line_box(item)
        if not text or box is None or len(text) > 40:
            continue
        if _SUB_CAPTION_LINE_RE.match(text):
            lines.append((box, text))
    if not lines:
        return 0
    attached = 0
    for block in blocks:
        if block.get("type") != "figure":
            continue
        for entry in block.get("images") or []:
            if entry.get("caption"):
                continue
            ibox = tuple(entry.get("box") or ())
            if len(ibox) != 4:
                continue
            best: tuple[float, str] | None = None
            for rbox, rtext in lines:
                cy = _center(rbox)[1]
                if not (ibox[3] - 8 <= cy <= ibox[3] + 70):
                    continue
                overlap = min(ibox[2], rbox[2]) - max(ibox[0], rbox[0])
                if overlap < 0.4 * max(1.0, min(ibox[2] - ibox[0], rbox[2] - rbox[0])):
                    continue
                gap = abs(cy - ibox[3])
                if best is None or gap < best[0]:
                    best = (gap, rtext)
            if best is not None:
                entry["caption"] = best[1]
                attached += 1
    return attached


def _recover_figure_subcaptions(
    blocks: list[dict], page_png: Path, work_dir: Path
) -> int:
    """图块内被版面并入的子图题：布局漏检时从图片条带 OCR 找回并裁掉题字。

    p42 图 1.21 的“（b） 结构图”没有 figure_title 块，文字落在 image 块内部；
    这里对没有子图题、且尺寸足够的图片裁底部条带 OCR，命中 (a)/(b)… 题行时
    把它作为子图题，并把裁图下沿收窄到题行上沿，避免题字留在图片里。
    """
    from PIL import Image

    recheck_dir = work_dir / "figure_recheck"
    recovered = 0
    existing_captions = [
        re.sub(r"[\s（）()【】\[\]]", "", str(entry.get("caption") or ""))
        for block in blocks
        if block.get("type") == "figure"
        for entry in (block.get("images") or [])
        if str(entry.get("caption") or "").strip()
    ]
    for block in blocks:
        if block.get("type") != "figure":
            continue
        for index, entry in enumerate(block.get("images") or []):
            if str(entry.get("caption") or "").strip():
                continue
            box = entry.get("box") or []
            if len(box) != 4:
                continue
            x1, y1, x2, y2 = (float(value) for value in box)
            width, height = x2 - x1, y2 - y1
            if width < 200.0 or height < 80.0:
                continue
            band_top = y2 - 0.35 * height - 30.0
            band_bottom = y2 + 40.0
            try:
                with Image.open(page_png) as page_image:
                    page_width, page_height = page_image.size
                    left = max(0, int(x1))
                    right = min(page_width, int(x2))
                    top = max(0, int(band_top))
                    bottom = min(page_height, int(band_bottom))
                    if right - left < 80 or bottom - top < 30:
                        continue
                    recheck_dir.mkdir(parents=True, exist_ok=True)
                    crop_path = recheck_dir / (
                        f"{entry.get('region_id') or 'figure'}-{index}.png"
                    )
                    page_image.crop((left, top, right, bottom)).save(crop_path)
            except OSError:
                continue
            try:
                result = run_engine(get_engine("rapidocr"), crop_path, timeout_s=120.0)
            except Exception as exc:  # 条带复核失败不影响主流程
                print(f"[m1] 子图题复核失败 {crop_path.name}: {exc}", flush=True)
                continue
            candidates: list[tuple[float, float, str]] = []
            for item in result.get("items") or []:
                text = str(item.get("text") or "").strip()
                line_box = _line_box(item)
                if not text or line_box is None or len(text) > 40:
                    continue
                if not _SUB_CAPTION_LINE_RE.match(text):
                    continue
                center_y = _center(line_box)[1] + top
                if not (band_top <= center_y <= band_bottom):
                    continue
                line_left = line_box[0] + left
                line_right = line_box[2] + left
                line_width = line_right - line_left
                if line_width <= 0:
                    continue
                horizontal_overlap = min(x2, line_right) - max(x1, line_left)
                if horizontal_overlap < 0.6 * line_width:
                    continue
                candidates.append((center_y, line_box[1] + top, line_left, text, line_box[3] - line_box[1]))
            if not candidates:
                continue
            candidates = [
                candidate for candidate in candidates
                if not any(
                    len(compact_existing) > len(compact_candidate)
                    and compact_existing.startswith(compact_candidate)
                    for compact_candidate in [re.sub(r"[\s（）()【】\[\]]", "", candidate[3])]
                    for compact_existing in existing_captions
                )
            ]
            if not candidates:
                continue
            # 先按视觉行分组（行内以中心距不超过半个行高归并），行内再从左到右排序，
            # 例如 p73 “(a) 外形”“(b) 等效电路”在同一条题行上。
            candidates.sort(key=lambda candidate: (candidate[0], candidate[2]))
            ordered: list[tuple] = []
            row: list[tuple] = []
            row_center = 0.0
            for candidate in candidates:
                tolerance = 0.5 * candidate[4] if candidate[4] > 0 else 6.0
                if row and abs(candidate[0] - row_center) > tolerance:
                    ordered.extend(sorted(row, key=lambda item: item[2]))
                    row = []
                row.append(candidate)
                row_center = sum(item[0] for item in row) / len(row)
            if row:
                ordered.extend(sorted(row, key=lambda item: item[2]))
            texts = [candidate[3] for candidate in ordered]
            _, line_top, _, first_text, _ = ordered[0]
            entry["caption"] = first_text
            if len(texts) > 1:
                entry["subcaptions"] = texts
            if y1 + 20.0 < line_top < y2:
                entry["box"] = [x1, y1, x2, line_top - 2.0]
            recovered += 1
    return recovered


# 标题可疑模式：章号丢失（“第章”），或编号后多出一个粘在中文前的拉丁字母
# （p101 “5.2 H环流器及隔离器…”）。命中时对标题块局部重新 OCR。
_SUSPECT_TITLE_RE = re.compile(
    r"第章|(?:(?<=\s)|^)[A-Za-z]\s*(?=[\u4e00-\u9fff])"
)


def _recheck_suspect_headings(
    blocks: list[dict],
    page_png: Path,
    work_dir: Path,
) -> tuple[int, int]:
    """对可疑标题块做局部未涂白 OCR 复核，返回 (复核数, 修正数)。

    整页未涂白 OCR 只在页面含公式时才跑；没有公式的页面标题一旦被涂白
    OCR 多插字（p101），就没有参照可换。这里只对命中可疑模式的标题裁图
    单独识别，成本约 0.05–0.2 s/条，不改变其余页面。
    """
    from PIL import Image

    checked = 0
    changed = 0
    for block in blocks:
        if block.get("type") != "section_heading":
            continue
        text = str(block.get("text") or "")
        if not _SUSPECT_TITLE_RE.search(text):
            continue
        box = block.get("box") or []
        if len(box) != 4:
            continue
        checked += 1
        x1, y1, x2, y2 = (float(value) for value in box)
        crop_dir = work_dir / "title_recheck"
        crop_dir.mkdir(parents=True, exist_ok=True)
        crop_path = crop_dir / f"{block.get('region_id')}.png"
        try:
            with Image.open(page_png) as page_image:
                page_image.crop(
                    (max(0, int(x1) - 6), max(0, int(y1) - 6),
                     int(x2) + 6, int(y2) + 6)
                ).save(crop_path)
            result = run_engine(get_engine("rapidocr"), crop_path, timeout_s=120.0)
            if os.environ.get("FORMATDESK_TITLE_DEBUG"):
                with (crop_dir / "debug.log").open("a", encoding="utf-8") as handle:
                    handle.write(
                        f"{block.get('region_id')} ok={result.get('ok')} "
                        f"items={len(result.get('items') or [])} "
                        f"raw={[i.get('text') for i in (result.get('items') or [])]}\n"
                    )
        except Exception as exc:  # 复核失败保留原文本
            print(f"[m1] 标题复核失败 {block.get('region_id')}: {exc}", flush=True)
            continue
        picked_items: list[tuple[float, str]] = []
        for item in result.get("items") or []:
            item_text = str(item.get("text") or "").strip()
            if not item_text:
                continue
            item_box = _line_box(item)
            left = item_box[0] if item_box else 0.0
            picked_items.append((left, item_text))
        picked = [text for _, text in sorted(picked_items)]
        if not picked:
            continue
        candidate = " ".join(picked)
        compact_candidate = re.sub(r"\s+", "", candidate)
        compact_text = re.sub(r"\s+", "", text)
        adopt = len(compact_candidate) > len(compact_text) or (
            len(compact_text) == len(compact_candidate) + 1
            and _is_subsequence(compact_candidate, compact_text)
        )
        if not adopt or compact_candidate == compact_text:
            continue
        candidate = re.sub(r"^(第[0-9一二三四五六七八九十百]+章)\s*章?\s*", r"\1 ", candidate).strip()
        candidate = re.sub(r"^(\d+(?:\.\d+)*)(?=[\u4e00-\u9fff])", r"\1 ", candidate).strip()
        block["text"] = candidate
        changed += 1
    return checked, changed


def _raw_block_text(
    lines: list[tuple[tuple[float, float, float, float], str]],
    box: tuple[float, float, float, float],
) -> str | None:
    """把落在同一块内的多条未涂白 OCR 行按从左到右拼成一个整串。

    `_raw_line_text` 只取“最接近的一条”，会把被拆成两半的标题（章封面
    “第5章” + “环流器和隔离器”）丢掉前半。这里按纵向中心落在块内、横向
    有重叠取候选，按 x 排序；相邻两段间隙大于约 0.35 字高时补一个空格。
    """
    if not lines:
        return None
    x1, y1, x2, y2 = box
    candidates: list[tuple[float, float, str]] = []
    for line_box, text in lines:
        cy = (line_box[1] + line_box[3]) / 2.0
        if not (y1 - 4.0 <= cy <= y2 + 4.0):
            continue
        if min(x2, line_box[2]) - max(x1, line_box[0]) <= 0:
            continue
        candidates.append((line_box[0], line_box[2], text))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    pieces: list[str] = []
    last_x2: float | None = None
    height = max(1.0, y2 - y1)
    for left, right, text in candidates:
        text = text.strip()
        if not text:
            continue
        if last_x2 is not None and left - last_x2 > height * 0.35 and pieces:
            pieces.append(" ")
        pieces.append(text)
        last_x2 = right
    return "".join(pieces).strip() or None


def _recover_greek_inline(
    row_formulas: list[tuple[dict, tuple[float, float, float, float], str]],
    group_box: tuple[float, float, float, float],
    raw_line: str | None,
    stats: dict | None = None,
) -> list[tuple[dict, tuple[float, float, float, float], str]]:
    """单符号行内公式按未涂白行文本回填希腊字母。

    公式裁图很小且带邻字残影时，识别模型会把 Γ 读成 "T."、"α" 读成 "a" 等；
    未涂白 OCR 行文本保留了原字符，可按公式中心的相对 x 在文本里就近找希腊
    字母。只在"裁图结果是一个拉丁字母、窗口内没有拉丁字母、窗口内有希腊
    字母"时替换，避免误改普通单字母变量。
    """
    if not raw_line:
        return row_formulas
    ordered = sorted(row_formulas, key=lambda item: item[1][0])
    gx1 = group_box[0]
    gw = max(1.0, group_box[2] - gx1)
    used: set[int] = set()
    recovered: list[tuple[dict, tuple[float, float, float, float], str]] = []
    for item, fbox, latex in ordered:
        stripped = _strip_inline_artifacts(latex)
        if len(stripped) == 1 and stripped.isascii() and stripped.isalpha():
            rel = min(1.0, max(0.0, ((fbox[0] + fbox[2]) / 2.0 - gx1) / gw))
            index = int(round(rel * max(0, len(raw_line) - 1)))
            radius = max(3, int(round(len(raw_line) * 0.08)))
            lo, hi = max(0, index - radius), min(len(raw_line), index + radius + 1)
            window = raw_line[lo:hi]
            greek = [(offset, char) for offset, char in enumerate(window) if char in GREEK_LETTER_LATEX]
            has_latin = any(char.isascii() and char.isalpha() for char in window)
            if greek and not has_latin:
                for offset, char in greek:
                    raw_index = lo + offset
                    if raw_index in used:
                        continue
                    used.add(raw_index)
                    recovered.append((item, fbox, GREEK_LETTER_LATEX[char]))
                    if stats is not None:
                        stats["inline_greek_recovered"] = stats.get("inline_greek_recovered", 0) + 1
                    break
                else:
                    recovered.append((item, fbox, latex))
                continue
        recovered.append((item, fbox, latex))
    return sorted(recovered, key=lambda item: item[1][0])


def _split_text_by_formulas(
    text: str,
    box: tuple[float, float, float, float],
    formula_boxes: list[tuple[float, float, float, float]],
    sibling_boxes: list[tuple[float, float, float, float]] | None = None,
    raw_text: str | None = None,
    align_stats: dict | None = None,
) -> list[tuple[float, str]]:
    """把一个横跨行内公式的 OCR 行框按公式位置切成文字片段。

    涂白后 RapidOCR 通常会在公式两侧断开；但遇到公式贴得很近、或底层模型
    返回一个覆盖公式的长行框时，整行会被当成一个 piece，公式 anchor 只能
    排到整段之后。这里优先用同位置的“未涂白 OCR 行文本”对齐出公式在涂白
    文本中的精确切点（下限/右限都受公式洞约束），失败再按有效文字宽度比例
    估算并做距离 ≤2 的标点吸附。
    """
    if not text or not formula_boxes:
        return [(box[0], text)]
    x1, y1, x2, y2 = box
    width = max(1.0, x2 - x1)
    cuts = []
    for fx1, fy1, fx2, fy2 in formula_boxes:
        if fy2 <= y1 or fy1 >= y2:
            continue
        center_x = (fx1 + fx2) / 2.0
        if not (x1 < center_x < x2):
            continue
        start, end = max(x1, fx1), min(x2, fx2)
        # 同一视行可能被 OCR 拆成相邻两行：公式洞落在两行接缝处时，另一行的
        # 起点已经给出了接缝，本行不再按该洞切分。否则本行末尾会被错误地
        # 切成独立片段，公式插到它前面（p168“测量放大器 S22 的可能”）。
        if sibling_boxes and any(
            tuple(other) != box and start - 8.0 <= other[0] <= end + 80.0
            for other in sibling_boxes
        ):
            continue
        cuts.append((start, end))
    if not cuts:
        return [(x1, text)]
    cuts.sort()
    merged: list[tuple[float, float]] = []
    for start, end in cuts:
        if merged and start <= merged[-1][1] + 1.0:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((max(x1, start), min(x2, end)))
    holes = [(start, end) for start, end in merged if end > start]
    # 涂白行框有时从“公式洞”内部起算（p103“和参数…”行：行框起点落在 S22 洞
    # 里，文字实际从洞右侧开始）。此时行首的洞位于全部文字之前，不能用来切
    # 分文本，只作为公式锚点；否则比例换算会把切点整体右移一个字。
    char_width = width / max(1, len(text))
    text_start = x1
    for start, end in holes:
        if start - x1 < char_width * 0.5 and end > text_start:
            text_start = max(text_start, end)
    if text_start > x1:
        holes = [(start, end) for start, end in holes if start >= text_start - 1.0]
        width = max(1.0, x2 - text_start)
    # 文字只占“行框宽 − 公式洞总宽”；用含洞的宽度做分母会把切点整体向左
    # 偏移（p168：两处行内公式，切点偏 2 个汉字，公式插到“大”后而非
    # “信号”后）。这里按洞之前的累计宽度折算有效文字宽度。
    total_hole = sum(end - start for start, end in holes)
    effective = max(1.0, width - total_hole)
    predicted: list[int] = []
    holes_before = 0.0
    for start, _end in holes:
        pos_in_text = (start - text_start) - holes_before
        left = int(round(len(text) * pos_in_text / effective))
        left = max((predicted[-1] if predicted else 0), min(len(text), left))
        predicted.append(left)
        holes_before += _end - start

    def _shift_open_bracket(pos: int) -> int:
        """公式落在行首左括号之后时，把公式放到括号之前（括号属于后文）。"""
        head = text[:pos].strip()
        if head and len(head) <= 1 and head in "（(【[［":
            return 0
        return pos

    aligned = _aligned_cuts(holes, predicted, text, raw_text)
    if aligned is not None:
        cut_positions = []
        prev = 0
        for pos in aligned:
            pos = max(prev, _shift_open_bracket(pos))
            cut_positions.append(pos)
            prev = pos
        if align_stats is not None:
            align_stats["aligned"] = align_stats.get("aligned", 0) + 1
    else:
        if raw_text and align_stats is not None:
            align_stats["failed"] = align_stats.get("failed", 0) + 1
        cut_positions = []
        prev = 0
        # 没有未涂白文本可对齐时才走这个回退：允许 7 字标点吸附（保持旧行为，
        # 单测 test_split_text_by_formula_anchor 依赖）；一旦有未涂白文本，
        # 对齐成功走精确切点，对齐失败也只允许 2 字，避免把逗号后的词拉到
        # 公式之前（第168页 S11 案例）。
        snap_window = 7 if raw_text is None else 2
        for base in predicted:
            left = base
            for pos in range(left - 1, max(prev, left - snap_window) - 1, -1):
                if pos < len(text) and text[pos] in "，,。；;：:、":
                    left = pos + 1
                    break
            left = max(prev, _shift_open_bracket(min(len(text), left)))
            left = max(prev, min(len(text), left))
            cut_positions.append(left)
            prev = left

    fragments: list[tuple[float, str]] = []
    prev = 0
    cursor_x = text_start
    for (_start, end), left in zip(holes, cut_positions):
        if left > prev:
            fragments.append((cursor_x, text[prev:left]))
        # 公式区已被涂白，不占正文字符；下一个文字片段仍从原索引继续。
        prev = left
        cursor_x = end
    if prev < len(text):
        fragments.append((cursor_x, text[prev:]))
    return fragments


def _join_pieces(pieces: list[tuple[float, str, bool]]) -> str:
    """按 x 拼接文字/公式，相邻两个公式之间补一个空格，避免 `$a$$b$` 粘连。"""
    ordered = [piece for piece in sorted(pieces, key=lambda piece: piece[0]) if piece[1]]
    if (
        len(ordered) >= 2
        and ordered[-1][2] is False
        and ordered[-1][1].strip() in {"0", "O", "o"}
        and len(ordered[-1][1].strip()) == 1
        and ordered[-2][2] is True
    ):
        # 公式行尾的“0/O/o”多是相邻小块把句号误认成数字后的附赠字符（p157/p197）。
        ordered.pop()
    out = ""
    prev_math = False
    for _x, text, is_math in ordered:
        if out and is_math and prev_math:
            out += " "
        out += text
        prev_math = is_math
    return out


def _sanitize_inline_math(latex: str, allow_single: bool = False) -> str:
    """过滤行内公式的误检/杂讯：单字符、括号字母、纯文本、中文混入一律丢弃。

    ``allow_single`` 只给 ``_recheck_single_letter_inline`` 复核通过的
    “D/I/C”这类单个拉丁字母用，其余路径保持原严格规则。
    """
    latex = str(latex or "").strip().strip("$").strip()
    latex = latex.rstrip("，,；;。.").strip()
    if not latex or len(latex) > 80 or "\n" in latex or re.search(r"[\u4e00-\u9fff]", latex):
        return ""
    bare = re.sub(r"\\left|\\right|\\bigl|\\bigr|\\Bigl|\\Bigr|\\middle", "", latex)
    bare = re.sub(r"[{}()\[\]\s]", "", bare)
    if allow_single and re.fullmatch(r"[A-Za-z]", bare):
        return latex
    if re.fullmatch(r"[A-Za-z0-9]", bare):
        return ""
    if re.fullmatch(r"[0-9A-Za-z.]+", latex):
        return ""
    return latex


_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")


def _latex_with_cjk_text(latex: str) -> str:
    """公式里夹带的中文（如“总的不确定度 = …”）包进 \\text{}，避免 LaTeX 报错。"""
    return _CJK_RUN_RE.sub(lambda match: r"\text{" + match.group(0) + "}", latex)


_FIGURE_TITLE_RE = re.compile(
    r"^\s*(图|表|Fig\.?|Figure)\s*([0-9]+(?:[.\-][0-9]+)*)\s*(.*)$"
)


def _normalize_caption(text: str) -> str:
    """图题规范化：``图7.22驻波比…`` → ``图 7.22 驻波比…``，与正文排版一致。"""
    text = " ".join(str(text or "").split())
    # 扫描件里图号的分隔符常被读成间隔号（“图 1 ·29”），而图号本身用的是
    # 连字符/小数点（“图 1-29”/“图 1.29”）；只在图题编号位置把间隔号还原为
    # 连字符，避免模型把 “-” 读成 “·” 后图号变形。
    if re.match(r"^(?:图|表|Fig\.?|Figure)\s*\d", text):
        text = re.sub(r"(?<=\d)\s*[·•]\s*(?=\d)", "-", text)
    match = _FIGURE_TITLE_RE.match(text)
    if not match:
        return text
    kind, number, rest = match.groups()
    return f"{kind} {number} {rest.strip()}".strip()


_CONTINUATION_LABEL_RE = re.compile(r"^(?:纯|续|続|继)\s*表$")


def _normalize_continuation_label(text: str) -> str:
    """“续表”标签的 OCR 变体（如“纯表”）归一，避免续表标签语义错位。"""
    compact = re.sub(r"\s+", "", str(text or ""))
    if _CONTINUATION_LABEL_RE.fullmatch(compact):
        return "续表"
    return text


def _md_cell(text: str) -> str:
    return str(text).replace("|", "\\|")

_HEADER_MATH_CELL_RE = re.compile(
    r"^(?P<prefix>.*?)(?P<base>[A-Za-z])[\s·/／、-]*(?P<sub>[A-Za-z]{1,3})(?P<suffix>\s*[（(][^）)]*[）)])?$"
)
_TABLE_HEADER_MATH_UNIT_RE = re.compile(r"(?i)(?:db|mhz|khz|ghz|hz|kv|kw|mw|mm|cm|km|kg|℃|°c|%)")


def _table_header_math_cell(cell: str) -> str:
    """表头数学回填：把“温度系数F_t”/“高度系数F（峰值）”还原为“$F_{t}$”。

    已有回填（含 `$`）或带单位的表头保持原样，避免二次包裹。
    """
    text = str(cell or "").strip()
    if not text or "$" in text or "/" in text or _TABLE_HEADER_MATH_UNIT_RE.search(text):
        return cell
    match = _HEADER_MATH_CELL_RE.match(text)
    if not match:
        return cell
    prefix = match.group("prefix").strip()
    sub = match.group("sub")
    suffix = match.group("suffix") or ""
    if not prefix or len(sub) < 1:
        return cell
    return f"{prefix}${match.group('base')}_{{{sub}}}{suffix}".strip()


def _table_markdown(rows: list[list[str]]) -> str:
    """与 table_ocr.build_markdown 同格式的 GFM 表格。"""
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    table = [list(row) + [""] * (width - len(row)) for row in rows]
    table[0] = [_table_header_math_cell(cell) for cell in table[0]]
    lines = ["| " + " | ".join(_md_cell(cell) for cell in table[0]) + " |"]
    lines.append("| " + " | ".join("---" for _ in range(width)) + " |")
    for row in table[1:]:
        lines.append("| " + " | ".join(_md_cell(cell) for cell in row) + " |")
    return "\n".join(lines)


_HEADER_KEYWORD_RE = re.compile(
    r"范围|电平|带宽|参数|项目|类型|名称|指标|条件|说明|备注|情况|频段|功率|误差|序号|单位|数值|方向性|频带"
)

# 结尾类小标题：排版模型常把它们识别成 text，需要按整块文本提升为节标题。
_SECTION_ENDING_RE = re.compile(r"^(结论|小结|总结|摘要|结束语|致谢|参考文献)$")


def _is_value_cell(text: str) -> bool:
    """单元格是否像一个纯数值（不含汉字、含数字），用于判断续表页的表头。"""
    text = str(text or "").strip()
    if not text or re.search(r"[\u4e00-\u9fff]", text):
        return False
    return re.search(r"\d", text) is not None


def _looks_like_headerless_continuation(
    grid: list[list[str]], item: dict, items: list[dict]
) -> bool:
    """跨页续表且本页没印表头：表格是页首首块、首行是数据行。

    例：p215 页首直接是 4 行数据，首行「与 DCS1800 共址 / 1710~1785 MHz /
    -98dBm / 100kHz」会被 markdown 当成表头。p228 这类带「续表」标签并重印
    表头的页面，首个内容块是标签文本或首行是表头关键词，不会命中。
    """
    if len(grid) < 2:
        return False
    cols = max((len(row) for row in grid), default=0)
    if cols < 2:
        return False
    box = list(item.get("box") or [])
    if len(box) != 4:
        return False
    # 页面上第一个实质内容块（前面只允许页眉/页码/页脚）。
    skip_labels = {"header", "number", "footer", "footnote"}
    first_content = None
    for other in items:
        if str(other.get("label") or "") in skip_labels:
            continue
        first_content = other
        break
    if first_content is not item:
        return False
    page_bottom = max(
        (float(_box_of(it)[3]) for it in items if len(_box_of(it)) == 4),
        default=0.0,
    )
    if page_bottom <= 0 or float(box[1]) / page_bottom > 0.16:
        return False
    cells = [str(c).strip() for c in grid[0]]
    non_empty = [c for c in cells if c]
    if len(non_empty) < 2:
        return False
    if any(_HEADER_KEYWORD_RE.search(c) for c in non_empty):
        return False
    value_cells = [c for c in non_empty if _is_value_cell(c)]
    if len(value_cells) / len(non_empty) < 0.5:
        return False
    # 至少一个带单位字母/符号的值，避免把纯数字表误当续表。
    return any(re.search(r"[A-Za-z%Ω℃]", c) for c in value_cells)


def _table_point(
    px: float,
    py: float,
    table_box: list[float] | tuple[float, ...],
    skew_angle: float,
) -> tuple[float, float]:
    """页面坐标 -> table_ocr 去倾斜后的表内坐标。

    table_ocr 在倾斜时用 ``cv2.getRotationMatrix2D(表图中心, skew, 1)`` 旋转表图，
    单元格框是旋转后图像坐标；这里用同一仿射矩阵把页面点映射过去。
    """
    x1, y1, x2, y2 = [float(v) for v in table_box]
    width = max(x2 - x1, 1.0)
    height = max(y2 - y1, 1.0)
    center_x, center_y = width / 2.0, height / 2.0
    angle = math.radians(float(skew_angle or 0.0))
    cos_v, sin_v = math.cos(angle), math.sin(angle)
    offset_x = (1.0 - cos_v) * center_x - sin_v * center_y
    offset_y = sin_v * center_x + (1.0 - cos_v) * center_y
    dx, dy = px - x1, py - y1
    return (
        cos_v * dx + sin_v * dy + offset_x,
        -sin_v * dx + cos_v * dy + offset_y,
    )


def _backfill_table_formulas(
    grid: list[list[str]],
    cells: list[dict],
    table_box: list[float] | tuple[float, ...],
    skew_angle: float,
    formulas_items: list[dict],
    formulas: dict[str, dict],
    row_map: list[int] | None = None,
) -> int:
    """把表格区域内已识别的公式 LaTeX 写回对应单元格，返回回填格数。

    公式框是页面坐标，单元格框是去倾斜后的表内坐标，先换算再按格心兜底匹配。
    row_map 为表格行展开后的映射（原行号 -> 输出起始行号），没有展开时为恒等。
    """
    if not grid or not cells or len(table_box) != 4:
        return 0
    tx1, ty1, tx2, ty2 = [float(v) for v in table_box]
    applied = 0
    for item in formulas_items:
        region_id = str(item.get("region_id") or "")
        latex = str((formulas.get(region_id) or {}).get("latex") or "").strip()
        box = item.get("box") or []
        if not latex or len(box) != 4:
            continue
        cx = (float(box[0]) + float(box[2])) / 2.0
        cy = (float(box[1]) + float(box[3])) / 2.0
        if not (tx1 <= cx <= tx2 and ty1 <= cy <= ty2):
            continue
        qx, qy = _table_point(cx, cy, table_box, skew_angle)
        target = None
        for cell in cells:
            cbox = cell.get("box") or []
            if len(cbox) != 4:
                continue
            x1, y1, x2, y2 = [float(v) for v in cbox]
            if x1 <= qx <= x2 and y1 <= qy <= y2:
                target = cell
                break
        if target is None:
            # 去倾斜后的 1-2px 误差可能落在格线外，取最近格心兜底（超过半行高放弃）
            best = None
            best_distance = 1e9
            for cell in cells:
                cbox = cell.get("box") or []
                if len(cbox) != 4:
                    continue
                x1, y1, x2, y2 = [float(v) for v in cbox]
                distance = abs((x1 + x2) / 2.0 - qx) + abs((y1 + y2) / 2.0 - qy)
                if distance < best_distance:
                    best, best_distance = cell, distance
            if best is None or best_distance > 60.0:
                continue
            target = best
        row = int(target.get("row") or 0)
        col = int(target.get("col") or 0)
        if row_map is not None and 0 <= row < len(row_map):
            row = int(row_map[row])
        if 0 <= row < len(grid) and 0 <= col < len(grid[row]):
            grid[row][col] = f"${latex}$"
            applied += 1
    return applied


def assemble(
    layout: dict,
    text_result: dict,
    formulas: dict[str, dict],
    number_texts: dict[str, str],
    tables: dict[str, dict] | None = None,
    raw_text_result: dict | None = None,
) -> tuple[str, list[dict], dict]:
    items = [dict(item) for item in layout.get("items") or []]
    raw_lines: list[tuple[tuple[float, float, float, float], str]] = []
    if raw_text_result:
        for raw_item in raw_text_result.get("items") or []:
            raw_text = str(raw_item.get("text") or "")
            raw_box = _line_box(raw_item)
            if raw_text and raw_box is not None:
                raw_lines.append((raw_box, raw_text))
    align_stats: dict = {}
    stats = {
        "layout_boxes": len(items),
        "labels": {},
        "text_lines": 0,
        "text_lines_dropped": 0,
        "display_formulas": 0,
        "inline_formulas": 0,
        "formula_failed": 0,
        "inline_formulas_with_latex": 0,
        "inline_formulas_raw_aligned": 0,
        "inline_formulas_raw_failed": 0,
    }
    for item in items:
        label = item.get("label") or "unknown"
        stats["labels"][label] = stats["labels"].get(label, 0) + 1

    # 公式编号 -> 最近的公式（编号在公式右侧、纵向中心落在公式带内）
    formulas_items, number_of = _map_formula_numbers(items)

    # 正文行归属：rapidocr 的行中心落在哪个 text / paragraph_title 块里
    text_blocks = [item for item in items if item.get("label") in TEXT_LABELS]
    dropped_zones = [
        _box_of(item)
        for item in items
        if item.get("label") in {"header", "footer", "number"}
    ]
    lines_by_block: dict[str, list[dict]] = {block["region_id"]: [] for block in text_blocks}
    # 参考文献块：保留行边界，按条目逐行输出（不参与正文行内公式拼装）。
    reference_lines: dict[str, list[dict]] = {
        block["region_id"]: []
        for block in text_blocks
        if block.get("label") == "reference"
    }
    for line in text_result.get("items") or []:
        box = _line_box(line)
        if box is None:
            continue
        stats["text_lines"] += 1
        line_text = str(line.get("text") or "").strip()
        line_score = float(line.get("score") or 0.0)
        # 孤立低分单字符（句号常被 OCR 成 0/O/o），直接丢弃，避免“。”变成“0”。
        if (
            len(line_text) == 1
            and line_text in {"0", "O", "o"}
            and line_score < 0.75
            and (box[2] - box[0]) < 20.0
        ):
            stats["text_noise_dropped"] = stats.get("text_noise_dropped", 0) + 1
            continue
        point = _center(box)
        if any(_inside(point, zone, expand=4.0) for zone in dropped_zones):
            stats["text_lines_dropped"] += 1
            continue
        owner = None
        owner_area = None
        for block in text_blocks:
            bbox = _box_of(block)
            if _inside(point, bbox, expand=6.0):
                area = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
                if owner_area is None or area < owner_area:
                    owner, owner_area = block, area
        if owner is None:
            stats["text_lines_dropped"] += 1
            continue
        record = {
            "text": str(line.get("text") or ""),
            "score": float(line.get("score") or 0.0),
            "box": [round(float(v), 1) for v in box],
        }
        lines_by_block[owner["region_id"]].append(record)
        if owner.get("label") == "reference":
            reference_lines[owner["region_id"]].append(record)

    # 图块：先把同一图区内的多个 image/chart 聚成一个区域，再给区域配主图题、吞掉子图题。
    def _caption_text(block_id: str) -> str:
        rows = lines_by_block.get(block_id) or []
        if not rows:
            return ""
        # 图题里常夹行内公式，涂白后同一视觉行被切成多个片段；片段框的 y 起点
        # 会因括号/希腊字母等字形高度不同而相差几个像素，只按 y1 排序会把
        # 后半段排到前面（p167 图 8.5 的“的设想（不可实现）图 8.5 …”）。
        # 先按行中心 y 聚行，再在行内按 x 排序，保证阅读顺序。
        heights = [row["box"][3] - row["box"][1] for row in rows]
        heights.sort()
        tolerance = max(6.0, (heights[len(heights) // 2] if heights else 20.0) * 0.6)
        ordered_rows = sorted(rows, key=lambda row: (_center(row["box"])[1], row["box"][0]))
        lines: list[list[dict]] = []
        for row in ordered_rows:
            center_y = _center(row["box"])[1]
            if lines:
                line_center = sum(_center(item["box"])[1] for item in lines[-1]) / len(lines[-1])
                if abs(center_y - line_center) <= tolerance:
                    lines[-1].append(row)
                    continue
            lines.append([row])
        out: list[str] = []
        for line in lines:
            for row in sorted(line, key=lambda item: item["box"][0]):
                out.append(str(row.get("text") or "").strip())
        text = "".join(out)
        # 图题块内若夹行内公式，涂白会把公式挖掉；同一行未涂白 OCR 能读出被挖
        # 掉的符号（p167 图 8.5 的 S22）。掩膜版是未涂白文本的子序列且只少少量
        # 字符时采用未涂白文本，避免图题丢符号。
        if rows and raw_lines:
            bx0 = min(row["box"][0] for row in rows)
            by0 = min(row["box"][1] for row in rows)
            bx1 = max(row["box"][2] for row in rows)
            by1 = max(row["box"][3] for row in rows)
            block_h = max(1.0, by1 - by0)
            block_w = max(1.0, bx1 - bx0)
            raw_parts: list[tuple[float, str]] = []
            for raw_box, raw_text in raw_lines:
                inter_y = min(by1, raw_box[3]) - max(by0, raw_box[1])
                inter_x = min(bx1, raw_box[2]) - max(bx0, raw_box[0])
                if inter_y >= 0.6 * block_h and inter_x >= 0.5 * block_w:
                    raw_parts.append((_center(raw_box)[1], raw_text))
            if raw_parts:
                raw_joined = "".join(item for _, item in sorted(raw_parts))
                compact_masked = "".join(text.split())
                compact_raw = "".join(raw_joined.split())
                if (
                    compact_masked
                    and len(compact_raw) > len(compact_masked)
                    and len(compact_raw) - len(compact_masked) <= 8
                    and _is_subsequence(compact_masked, compact_raw)
                ):
                    text = raw_joined
        return text

    image_items = [
        item for item in items
        if item.get("label") in FIGURE_LABELS and len(_box_of(item)) == 4
    ]
    figure_titles = [
        item for item in items
        if item.get("label") == "figure_title" and len(_box_of(item)) == 4
    ]
    title_texts = {title["region_id"]: _caption_text(title["region_id"]) for title in figure_titles}
    # 部分书的子图题不是 figure_title 而是普通 text（“（a）实验室应用的小功率
    # 精密负载”），只按 figure_title 配对会让子图题落回正文、顺序随版面乱序。
    # 把“以 (a)/(b)… 开头的 text 块”也当作子图题候选。
    subcaption_label_re = re.compile(r"^[（(]\s*[a-zA-Z]\s*[）)]")
    subcaption_items: list[dict] = []
    for item in items:
        if item.get("label") != "text" or item.get("region_id") in title_texts:
            continue
        text = _caption_text(str(item.get("region_id") or "")).strip()
        if subcaption_label_re.match(text):
            subcaption_items.append(item)
            title_texts[str(item.get("region_id") or "")] = text
    caption_candidates = figure_titles + subcaption_items

    def _attaches(ibox: tuple, rbox: tuple) -> bool:
        inter_y = min(ibox[3], rbox[3]) - max(ibox[1], rbox[1])
        if inter_y > 0:
            # 同一行并排的子图：允许一定横向间隙。
            horizontal_gap = max(ibox[0] - rbox[2], rbox[0] - ibox[2], 0.0)
            return horizontal_gap <= 240.0
        # 上下排列的子图：允许较小纵向间隙且横向重叠。
        vertical_gap = max(ibox[1] - rbox[3], rbox[1] - ibox[3], 0.0)
        overlap = min(ibox[2], rbox[2]) - max(ibox[0], rbox[0])
        return vertical_gap <= 90.0 and overlap > 0.3 * min(ibox[2] - ibox[0], rbox[2] - rbox[0])

    regions: list[dict] = []
    for image in sorted(image_items, key=lambda item: (_center(_box_of(item))[1], _center(_box_of(item))[0])):
        ibox = _box_of(image)
        region = None
        for candidate in regions:
            if _attaches(ibox, candidate["box"]):
                region = candidate
                break
        if region is None:
            region = {"images": [], "box": ibox}
            regions.append(region)
        region["images"].append(image)
        rbox = region["box"]
        region["box"] = (
            min(rbox[0], ibox[0]), min(rbox[1], ibox[1]),
            max(rbox[2], ibox[2]), max(rbox[3], ibox[3]),
        )

    # 左右并排的子图若被版面切成两个相邻图区、却共用同一个居中的主图题，
    # 合并为一个图区，让主图题只出现一次、子图题各归其图。两张独立插图各有
    # 自己的窄图题时不会被合并（居中主图题相对合并后的宽度必须足够宽）。
    def _x_overlap_ratio(box_a: tuple, box_b: tuple) -> float:
        inter = min(box_a[2], box_b[2]) - max(box_a[0], box_b[0])
        smaller = min(box_a[2] - box_a[0], box_b[2] - box_b[0])
        return inter / smaller if smaller > 0 else 0.0

    merge_title_re = re.compile(r"^(图|表|Fig\.?|Figure)\s*[0-9]")
    merged_any = True
    while merged_any:
        merged_any = False
        for first_index in range(len(regions)):
            if merged_any:
                break
            for second_index in range(first_index + 1, len(regions)):
                left, right = regions[first_index], regions[second_index]
                lbox, rbox = left["box"], right["box"]
                if lbox[0] > rbox[0]:
                    lbox, rbox = rbox, lbox
                gap = rbox[0] - lbox[2]
                inter_y = min(lbox[3], rbox[3]) - max(lbox[1], rbox[1])
                min_height = min(lbox[3] - lbox[1], rbox[3] - rbox[1])
                if gap < -5 or gap > 400 or inter_y <= 0.6 * min_height:
                    continue
                union = (
                    min(lbox[0], rbox[0]), min(lbox[1], rbox[1]),
                    max(lbox[2], rbox[2]), max(lbox[3], rbox[3]),
                )
                below = [
                    title for title in figure_titles
                    if merge_title_re.match(title_texts.get(title["region_id"], ""))
                    and union[3] - 10 <= _center(_box_of(title))[1] <= union[3] + 330
                    and _x_overlap_ratio(union, _box_of(title)) >= 0.6
                ]
                if len(below) != 1:
                    continue
                regions[first_index] = {
                    "images": left["images"] + right["images"],
                    "box": union,
                }
                regions.pop(second_index)
                merged_any = True
                break

    consumed_titles: set[str] = set()
    main_title_re = re.compile(r"^(图|表|Fig\.?|Figure)\s*[0-9]")
    figure_pairs: list[dict] = []
    main_title_re = re.compile(r"^(图|表|Fig\.?|Figure)\s*[0-9]")
    for region in regions:
        rbox = region["box"]
        candidates = [
            title for title in figure_titles
            if title["region_id"] not in consumed_titles
            and _center(_box_of(title))[1] >= rbox[3] - 10
            and _center(_box_of(title))[1] <= rbox[3] + 330
            and _box_of(title)[0] <= rbox[2] + 200
            and _box_of(title)[2] >= rbox[0] - 200
        ]
        main_titles = [title for title in candidates if main_title_re.match(title_texts.get(title["region_id"], ""))]
        if main_titles:
            title = min(main_titles, key=lambda item: _center(_box_of(item))[1] - rbox[3])
        elif candidates:
            title = max(candidates, key=lambda item: len(title_texts.get(item["region_id"], "")))
        else:
            title = None
        caption = ""
        if title is not None:
            caption = title_texts.get(title["region_id"], "")
        # 子图题：每张子图取正下方最近、横向重叠的图题块（非主图题），单独输出。
        image_captions: dict[str, str] = {}
        caption_boxes: dict[str, tuple[float, float, float, float]] = {}
        ordered_images = sorted(
            region["images"],
            key=lambda item: (_center(_box_of(item))[1], _center(_box_of(item))[0]),
        )
        for image in ordered_images:
            ibox = _box_of(image)
            choices = []
            for title in caption_candidates:
                if title["region_id"] in consumed_titles:
                    continue
                tbox = _box_of(title)
                center_y = _center(tbox)[1]
                if not (ibox[3] - 5 <= center_y <= ibox[3] + 120):
                    continue
                overlap = min(tbox[2], ibox[2]) - max(tbox[0], ibox[0])
                if overlap <= 0.3 * min(tbox[2] - tbox[0], ibox[2] - ibox[0]):
                    continue
                sub_text = title_texts.get(title["region_id"], "")
                if not sub_text or main_title_re.match(sub_text):
                    continue
                choices.append((abs(center_y - ibox[3]), title["region_id"], sub_text))
            if choices:
                _, sub_id, sub_text = min(choices)
                consumed_titles.add(sub_id)
                image_captions[str(image.get("region_id") or "")] = sub_text
                caption_boxes[str(image.get("region_id") or "")] = _box_of(next(
                    title for title in caption_candidates if title["region_id"] == sub_id
                ))
        # 区域内/区域下沿的图题块（含 (a)/(b) 子图题与主图题）一并消费，避免重复成段。
        for candidate in caption_candidates:
            if candidate["region_id"] in consumed_titles:
                continue
            cbox = _box_of(candidate)
            center_y = _center(cbox)[1]
            if not (rbox[1] - 10 <= center_y <= rbox[3] + 330):
                continue
            if cbox[0] > rbox[2] + 200 or cbox[2] < rbox[0] - 200:
                continue
            consumed_titles.add(candidate["region_id"])
        # 子图排序按子图题位置（阅读顺序），而不是图块自身位置：并排或错位
        # 摆放时（p69 的 (a) 上、(b)/(c) 下，其中 (c) 更高）图块 y 排序会把
        # (c) 排到 (b) 前面；子图题的先后才是 (a)(b)(c)。
        if caption_boxes and len(caption_boxes) == len(region["images"]):
            images = sorted(
                region["images"],
                key=lambda item: (
                    (_center(caption_boxes[str(item.get("region_id") or "")]))[1],
                    (_center(caption_boxes[str(item.get("region_id") or "")]))[0],
                ),
            )
        else:
            # 有子图没有子图题时（p33 中间图缺题），图块原顺序就是阅读顺序；
            # 按“有题图的题 y / 无题图自身中心 y”混排会把无题图排到最前。
            images = list(ordered_images)
        # 子图题带 (a)/(b)/(c) 字母序号时以序号为准：错位摆放（p69 的 (b) 在左下、
        # (c) 在右侧更高处）按图题 y 排序会把 (c) 排到 (b) 前，序号才是阅读顺序。
        letter_of: dict[str, str] = {}
        for item in images:
            sub_text = image_captions.get(str(item.get("region_id") or ""), "")
            match = re.match(r"^[（(]\s*([a-zA-Z])\s*[）)]", sub_text or "")
            if match:
                letter_of[str(item.get("region_id") or "")] = match.group(1).lower()
        if len(letter_of) == len(images) and len(set(letter_of.values())) == len(images):
            images = sorted(images, key=lambda item: letter_of[str(item.get("region_id") or "")])
        # 逗号式图题回退可能选中子图题本身：图题与子图题同文时不再重复输出图题。
        caption_norm = _normalize_caption(str(caption or "")).strip()
        if caption_norm and any(
            _normalize_caption(text).strip() == caption_norm
            for text in (image_captions or {}).values()
        ):
            caption = ""
        figure_pairs.append({"images": images, "caption": caption, "image_captions": image_captions, "caption_boxes": caption_boxes})

    # 单个宽图区里并排多张子图、每张各带主图题时，按图题 x 中心切分图区，逐图挂题输出。
    split_pairs: list[dict] = []
    for pair in figure_pairs:
        pair_images = pair["images"]
        if len(pair_images) != 1:
            split_pairs.append(pair)
            continue
        ibox = _box_of(pair_images[0])
        if len(ibox) != 4:
            split_pairs.append(pair)
            continue
        attached = [
            title for title in figure_titles
            if main_title_re.match(title_texts.get(title["region_id"], ""))
            and ibox[3] - 10 <= _center(_box_of(title))[1] <= ibox[3] + 330
            and min(_box_of(title)[2], ibox[2]) - max(_box_of(title)[0], ibox[0]) > 60
        ]
        attached.sort(key=lambda title: _center(_box_of(title))[0])
        centers = [_center(_box_of(title))[0] for title in attached]
        caption_texts = {title_texts.get(title["region_id"], "").strip() for title in attached}
        if os.environ.get("FORMATDESK_DEBUG_FIG"):
            print(
                f"[figsplit] {pair_images[0].get('region_id')} attached={[title['region_id'] for title in attached]} "
                f"centers={[round(center, 1) for center in centers]} caption={pair.get('caption')!r} "
                f"texts={sorted(caption_texts)} ibox={[round(value, 1) for value in ibox]}",
                flush=True,
            )
        if not 2 <= len(attached) <= 6 or str(pair.get("caption") or "").strip() not in caption_texts:
            split_pairs.append(pair)
            continue
        if any(center < ibox[0] - 20 or center > ibox[2] + 20 for center in centers):
            split_pairs.append(pair)
            continue
        if any(second - first < 120 for first, second in zip(centers, centers[1:])):
            split_pairs.append(pair)
            continue
        edges = [ibox[0]] + [(first + second) / 2 for first, second in zip(centers, centers[1:])] + [ibox[2]]
        segments = [
            (edges[index], ibox[1], edges[index + 1], ibox[3])
            for index in range(len(edges) - 1)
        ]
        if any(segment[2] - segment[0] < 150 for segment in segments):
            split_pairs.append(pair)
            continue
        rid = str(pair_images[0].get("region_id") or "")
        for index, (title, segment) in enumerate(zip(attached, segments)):
            consumed_titles.add(title["region_id"])
            split_pairs.append({
                "images": [{"region_id": f"{rid}#{index + 1}", "box": segment, "label": "image"}],
                "caption": title_texts.get(title["region_id"], ""),
                "image_captions": {},
            })
        stats["figures_split_by_caption"] = stats.get("figures_split_by_caption", 0) + len(attached) - 1
    figure_pairs = split_pairs

    # 横向并排的两张独立插图各带自己的主图题时，按图逐张挂题输出（p135 图 7.6/图 7.7）。
    # 若图区里已有子图题（(a)/(b) 等），说明它们是同一张组合图，保持原样。
    per_image_pairs: list[dict] = []
    for pair in figure_pairs:
        pair_images = pair["images"]
        if len(pair_images) < 2 or pair.get("image_captions"):
            per_image_pairs.append(pair)
            continue
        matched: list[tuple[dict, dict]] = []
        used_titles: set[str] = set()
        matched_ok = True
        for image in pair_images:
            ibox = _box_of(image)
            options: list[tuple[float, dict]] = []
            for title in figure_titles:
                text = str(title_texts.get(title["region_id"], "")).strip()
                if not main_title_re.match(text) or title["region_id"] in used_titles:
                    continue
                tbox = _box_of(title)
                center_y = _center(tbox)[1]
                if not (ibox[3] - 10 <= center_y <= ibox[3] + 150):
                    continue
                overlap = min(tbox[2], ibox[2]) - max(tbox[0], ibox[0])
                if overlap < 0.6 * min(tbox[2] - tbox[0], ibox[2] - ibox[0]):
                    continue
                options.append((abs(center_y - ibox[3]), title))
            if not options:
                matched_ok = False
                break
            options.sort(key=lambda item: item[0])
            title = options[0][1]
            used_titles.add(title["region_id"])
            matched.append((image, title))
        if not matched_ok or len(matched) != len(pair_images):
            per_image_pairs.append(pair)
            continue
        for image, title in matched:
            per_image_pairs.append(
                {
                    "images": [image],
                    "caption": title_texts.get(title["region_id"], ""),
                    "image_captions": {},
                }
            )
    figure_pairs = per_image_pairs

    text_boxes = [_box_of(block) for block in text_blocks if len(_box_of(block)) == 4]
    content_width = 0.0
    if text_boxes:
        content_width = max(box[2] for box in text_boxes) - min(box[0] for box in text_boxes)
    table_boxes = [
        _box_of(item) for item in items
        if item.get("label") == "table" and len(_box_of(item)) == 4
    ]
    image_boxes = [
        _box_of(item) for item in items
        if item.get("label") in FIGURE_LABELS and len(_box_of(item)) == 4
    ]

    def _in_region(item: dict, regions: list[tuple[float, float, float, float]]) -> bool:
        box = _box_of(item)
        if len(box) != 4 or not regions:
            return False
        point = _center(box)
        return any(_inside(point, region) for region in regions)

    def _in_text_block(box: tuple[float, float, float, float]) -> bool:
        point = _center(box)
        return any(_inside(point, text_box, 6.0) for text_box in text_boxes)

    reference_boxes = [
        _box_of(block) for block in text_blocks
        if block.get("label") == "reference" and len(_box_of(block)) == 4
    ]

    def _in_reference_block(box: tuple[float, float, float, float]) -> bool:
        # 参考文献里的公式（如 [1] 的英文标题）按行间输出且不占编号。
        point = _center(box)
        return any(_inside(point, ref_box, 6.0) for ref_box in reference_boxes)

    def _display_box_ok(formula: dict, box: tuple[float, float, float, float]) -> bool:
        # 表格内部与图片内部的公式已由表格回填/图块处理，不在这里重复输出。
        if _in_region(formula, table_boxes) or _in_region(formula, image_boxes):
            return False
        return (box[2] - box[0]) >= 30.0

    # 无编号公式的定位判据改为“几何优先”：中心落在文本行内的才走行内；
    # 独立成行的公式一律按行间公式保留，避免行内清洗失败后整条公式消失。
    inline_latex: dict[str, str] = {}
    inline_items: list[dict] = []
    display_latex: dict[str, str] = {}
    for formula in formulas_items:
        region_id = formula["region_id"]
        if number_of.get(region_id) is not None:
            continue
        result = formulas.get(region_id) or {}
        original = str(result.get("latex") or "").strip()
        raw = _strip_inline_artifacts(original)
        box = _box_of(formula)
        if not raw or len(box) != 4:
            continue
        ok_raw, _raw_reason = _sanity_check_latex(raw)
        # 裁图带入左侧 CJK 笔画残影时模型常输出“，N”“.x”一类前缀；前缀被
        # 剥掉后若只剩单字母，说明它是真实行内变量，允许按单字母保留。
        stripped_single = len(raw) == 1 and raw.isalpha() and raw != original
        latex = _sanitize_inline_math(
            raw,
            allow_single=bool(result.get("single_letter_recheck")) or stripped_single,
        )
        ok_inline, _inline_reason = _sanity_check_latex(latex) if latex else (False, "")
        in_text = _in_text_block(box)
        if in_text and latex and ok_inline and len(latex) <= 160 and "\n" not in latex:
            inline_latex[region_id] = latex
            inline_items.append(formula)
            continue
        # 行内清洗失败或公式落在文本行外：按行间公式保留（中文用 \text 包裹）。
        if not ok_raw:
            continue
        if in_text and content_width and (box[2] - box[0]) < content_width * 0.10:
            continue
        if _display_box_ok(formula, box) or _in_reference_block(box):
            display_latex[region_id] = _latex_with_cjk_text(raw)

    _correct_latex_acronyms(inline_latex, display_latex, text_result)

    used_inline: set[str] = set()
    blocks: list[dict] = []
    for block in text_blocks:
        if block["region_id"] in consumed_titles:
            continue
        if block.get("label") == "reference":
            # 参考文献单独按条目输出，避免被 _join_lines 合并成一段。
            continue
        lines = lines_by_block.get(block["region_id"]) or []
        if not lines:
            continue
        ordered_lines = _order_segments(lines)
        block_box = tuple(block.get("box") or (0.0, 0.0, 0.0, 0.0))
        block_inlines = [
            item for item in inline_items
            if _inside(_center(_box_of(item)), block_box, 6.0)
            # 识别失败的行内公式（latex 为空）不参与标题完整性判断：否则
            # 章封面的大号“5”被误检为公式时会挡住未涂白标题回填（p100）。
            and inline_latex.get(str(item.get("region_id")))
        ]
        row_texts: list[str] = []
        for group in _visual_rows(ordered_lines):
            top = min(row["box"][1] for row in group)
            bottom = max(row["box"][3] for row in group)
            row_formulas: list[tuple[dict, tuple[float, float, float, float], str]] = []
            for item in block_inlines:
                rid = str(item.get("region_id"))
                latex = inline_latex.get(rid)
                if not latex or rid in used_inline:
                    continue
                fbox = _box_of(item)
                fcy = _center(fbox)[1]
                if not (top - 6.0 <= fcy <= bottom + 6.0):
                    continue
                row_formulas.append((item, fbox, latex))
            formula_boxes = [fbox for _item, fbox, _latex in row_formulas]
            pieces: list[tuple[float, str, bool]] = []
            group_box = (
                min(row["box"][0] for row in group),
                top,
                max(row["box"][2] for row in group),
                bottom,
            )
            raw_line = _raw_line_text(raw_lines, group_box)
            row_formulas = _recover_greek_inline(row_formulas, group_box, raw_line, stats)
            formula_boxes = [fbox for _item, fbox, _latex in row_formulas]
            for row in group:
                sibling_boxes = [other["box"] for other in group]
                for x, fragment in _split_text_by_formulas(
                    row["text"], row["box"], formula_boxes, sibling_boxes, raw_line, align_stats
                ):
                    if fragment:
                        pieces.append((x, fragment, False))
            for item, fbox, latex in row_formulas:
                pieces.append((fbox[0], f"${latex}$", True))
                used_inline.add(str(item.get("region_id")))
                stats["inline_formulas_with_latex"] += 1
            row_texts.append(_join_pieces(pieces))
        text = _join_lines(row_texts)
        if text:
            text = _normalize_continuation_label(text)
        if not text:
            continue
        score = round(sum(row["score"] for row in lines) / len(lines), 4) if lines else 0.0
        is_title = block.get("label") in {"paragraph_title", "doc_title"}
        if is_title:
            # 标题常因行框边缘被裁掉一个字（“互调的测量”→“调的测量”）。未涂白
            # OCR 对整行标题识别更完整；标题不含行内公式时以更长的未涂白文本为准。
            if raw_lines:
                raw_title = _raw_block_text(raw_lines, block_box)
                if raw_title:
                    raw_title = raw_title.strip()
                    compact_raw = re.sub(r"\s+", "", raw_title)
                    compact_text = re.sub(r"\s+", "", text)
                    # 未涂白 OCR 常把“10.6.1”这样的章节号单独成块，比较时
                    # 保留涂白文本里的编号前缀，只替换标题文字部分。
                    prefix = re.match(r"^\d+(?:\.\d+)*\s*", text)
                    prefix_text = prefix.group(0) if prefix else ""
                    # 未涂白行有时本身已带编号（p73“3.1 Wilkinson…”），直接拼
                    # 前缀会得到“3.1 3.1 …”；先把未涂白文本开头的编号剥掉。
                    raw_title_body = (
                        re.sub(r"^\s*\d+(?:\.\d+)*\s*", "", raw_title) if prefix_text else raw_title
                    )
                    candidate = f"{prefix_text}{raw_title_body}"
                    compact_candidate = re.sub(r"\s+", "", candidate)
                    if not block_inlines:
                        # 涂白页偶尔把标题里的一个字符擦成孤立的拉丁字母（p135
                        # “7.5 i通过式功率测量技术”）：未涂白标题与之仅差这个残影时，
                        # 以未涂白文本为准，不必等它更长。
                        compact_without_stray = re.sub(
                            r"(?<=[0-9])([iIl1])(?=[\u4e00-\u9fffA-Za-z])", "", compact_text
                        )
                        if len(compact_candidate) > len(compact_text) or (
                            compact_without_stray == compact_candidate
                            and compact_candidate != compact_text
                        ):
                            text = candidate
                        elif len(compact_text) == len(compact_candidate) + 1 and _is_subsequence(
                            compact_candidate, compact_text
                        ):
                            # 涂白页 OCR 偶尔在标题里凭空插入一个字（p130
                            # “7.2 身射频功率的定义”）。未涂白标题正好比它少一字
                            # 且是它的子序列时，以未涂白为准。
                            text = candidate
                    if block_inlines or "$" in compact_text:
                        # 标题夹行内公式时，掩膜版把公式挖成洞、片段可能错序
                        # （p166 “Hot S22”指标、大信号 S 参数测量），还会把
                        # 编号后的残留字符读成 “,9”；未涂白整行文本含公式字符
                        # 且中文顺序完整时采用未涂白文本。
                        stripped_compact = re.sub(r"\$[^$]*\$", "", compact_text)
                        cjk_text = "".join(
                            ch for ch in stripped_compact if "\u4e00" <= ch <= "\u9fff"
                        )
                        cjk_candidate = "".join(
                            ch for ch in compact_candidate if "\u4e00" <= ch <= "\u9fff"
                        )
                        if (
                            cjk_text
                            and len(cjk_text) >= 4
                            and len(cjk_text) - 2 <= len(cjk_candidate) <= len(cjk_text) + 6
                            and _is_subsequence(cjk_text, cjk_candidate)
                        ):
                            text = candidate
                    # 章号被涂白页误检成行内公式或孤立字母（p110“第$f$章”、
                    # p100“第章”）时，从完整未涂白标题里取回章号，只修章号，
                    # 标题正文仍用涂白页的有序文本（未涂白整行可能片段错序）。
                    if re.match(
                        r"^第\s*(?:\$[^$]*\$|[A-Za-z])?\s*章", text
                    ) and re.match(r"^第\s*[0-9一二三四五六七八九十百]+\s*章", raw_title):
                        number = re.match(r"^第\s*([0-9一二三四五六七八九十百]+)\s*章", raw_title)
                        text = re.sub(
                            r"^第\s*(?:\$[^$]*\$|[A-Za-z])?\s*章",
                            f"第{number.group(1)}章",
                            text,
                            count=1,
                        )
            # 标题里的行内公式偶尔把中文括号也识别进公式（p122“效率（(η)）”），
            # 与标题自带的中文括号重复；去掉公式内的一对 ASCII 括号。
            text = re.sub(r"（\$\(([^$()]*)\)\$）", r"（$\1$）", text)
            # 中英文混排标题补空格（p1 封面“实用射频测试和测量SHIYONG…”）。
            text = re.sub(r"(?<=[\u4e00-\u9fff])(?=[A-Za-z])", " ", text)
            text = re.sub(r"(?<=[A-Za-z])(?=[\u4e00-\u9fff])", " ", text)
            # 章标题规范：去重后保留“第N章 标题”之间的一个空格。
            text = re.sub(r"^(第[0-9一二三四五六七八九十百]+章)\s*章?\s*", r"\1 ", text).strip()
            # 数字编号后紧跟中文时补一个空格（如 “9.4天馈系统” → “9.4 天馈系统”）。
            text = re.sub(r"^(\d+(?:\.\d+)*)(?=[\u4e00-\u9fff])", r"\1 ", text).strip()
        blocks.append(
            {
                "region_id": block["region_id"],
                "label": block.get("label"),
                "type": "section_heading" if is_title else "paragraph",
                "box": block.get("box"),
                "engine": "rapidocr",
                "text": text,
                "score": score,
                "needs_review": score < 0.75,
                "notes": "",
            }
        )

    for formula in formulas_items:
        region_id = formula["region_id"]
        fbox = _box_of(formula)
        number = number_of.get(region_id)
        if number is None and region_id in display_latex:
            stats["display_formulas"] += 1
            stats["unnumbered_display_formulas"] = stats.get("unnumbered_display_formulas", 0) + 1
            blocks.append(
                {
                    "region_id": region_id,
                    "label": "formula",
                    "type": "display_formula",
                    "box": formula.get("box"),
                    "engine": "PP-FormulaNet_plus-M",
                    "latex": display_latex[region_id],
                    "number": "",
                    "score": formula.get("score"),
                    "needs_review": False,
                    "notes": "无编号公式，按行间公式保留",
                }
            )
            continue
        if number is None:
            stats["inline_formulas"] += 1
            blocks.append(
                {
                    "region_id": region_id,
                    "label": "formula",
                    "type": "inline_formula",
                    "box": formula.get("box"),
                    "engine": "PP-FormulaNet_plus-M",
                    "latex": inline_latex.get(region_id, ""),
                    "score": formula.get("score"),
                    "needs_review": region_id not in inline_latex,
                    "notes": (
                        "" if region_id in used_inline
                        else ("行内公式已识别但未定位到正文，保留原文本" if region_id in inline_latex
                              else "行内公式识别失败，保留原文本")
                    ),
                }
            )
            continue
        stats["display_formulas"] += 1
        result = formulas.get(region_id) or {}
        latex = str(result.get("latex") or "").strip()
        ok, reason = _sanity_check_latex(latex)
        if not ok:
            stats["formula_failed"] += 1
        is_reference = _in_reference_block(fbox)
        number_text = "" if is_reference else number_texts.get(number["region_id"], "")
        blocks.append(
            {
                "region_id": region_id,
                "label": "formula",
                "type": "display_formula",
                "box": formula.get("box"),
                "number_box": number.get("box"),
                "number_region_id": number["region_id"],
                "engine": "PP-FormulaNet_plus-M",
                "latex": latex,
                "number": number_text,
                "score": result.get("score"),
                "ok": bool(result.get("ok")) and ok,
                "needs_review": (not result.get("ok")) or (not ok),
                "notes": ("参考文献中的公式，不占编号。" if is_reference else reason),
            }
        )

    # 参考文献块：每个条目 [1]/[2]... 单独成行输出，避免被合并成一段。
    for block in text_blocks:
        if block.get("label") != "reference":
            continue
        region_id = block["region_id"]
        rows = sorted(
            reference_lines.get(region_id) or [],
            key=lambda row: (row["box"][1], row["box"][0]),
        )
        if not rows:
            continue
        entries: list[str] = []
        buffer = ""
        for row in rows:
            text = str(row.get("text") or "").strip()
            if not text:
                continue
            if re.match(r"^\[\d+\]", text):
                if buffer:
                    entries.append(buffer)
                buffer = text
            elif buffer:
                buffer += " " + text
            else:
                buffer = text
        if buffer:
            entries.append(buffer)
        blocks.append(
            {
                "region_id": region_id,
                "label": "reference",
                "type": "paragraph",
                "box": block.get("box"),
                "engine": "rapidocr",
                "text": "\n".join(entries),
                "score": round(sum(row["score"] for row in rows) / len(rows), 4),
                "needs_review": False,
                "notes": "",
            }
        )

    # 表格块：T1 结果按行/列还原成 markdown 表格
    tables = tables or {}
    stats["tables"] = 0
    stats["table_failed"] = 0
    for item in items:
        if item.get("label") != "table":
            continue
        region_id = str(item.get("region_id") or "")
        result = tables.get(region_id) or {}
        ok = bool(result.get("ok"))
        stats["tables"] += 1
        if not ok:
            stats["table_failed"] += 1
        grid = [list(row) for row in (result.get("grid") or [])]
        math_cells = _backfill_table_formulas(
            grid,
            result.get("cells") or [],
            item.get("box") or [],
            result.get("skew_angle") or 0.0,
            formulas_items,
            formulas,
            result.get("row_map"),
        )
        if math_cells:
            stats["table_math_cells"] = stats.get("table_math_cells", 0) + math_cells
        headerless = _looks_like_headerless_continuation(grid, item, items)
        if headerless and grid:
            grid.insert(0, [""] * max(len(row) for row in grid))
            stats["headerless_tables"] = stats.get("headerless_tables", 0) + 1
        blocks.append(
            {
                "region_id": region_id,
                "label": "table",
                "type": "table",
                "box": item.get("box"),
                "engine": "table-ocr (PP-OCRv6_medium_rec)",
                "rows": result.get("rows") or 0,
                "cols": result.get("cols") or 0,
                "grid": grid,
                "cells": result.get("cells") or [],
                "markdown": _table_markdown(grid)
                if (math_cells or headerless)
                else (result.get("markdown") or ""),
                "html": result.get("html") or "",
                "skew_angle": result.get("skew_angle") or 0.0,
                "ok": ok,
                "needs_review": not ok,
                "notes": "" if ok else str(result.get("error") or "表格识别失败"),
            }
        )

    # 图块：markdown 里输出原书裁图；图片文件路径由 main 裁剪后回填。
    stats["figures"] = 0
    page_max_y = max(
        (_box_of(item)[3] for item in items if len(_box_of(item)) == 4),
        default=0.0,
    )
    for pair in figure_pairs:
        images = pair["images"]
        if not str(pair.get("caption") or "").strip() and len(images) == 1:
            solo_box = _box_of(images[0])
            if len(solo_box) == 4 and page_max_y > 0 and (solo_box[3] - solo_box[1]) > 0.55 * page_max_y:
                stats["figures_decorative_skipped"] = stats.get("figures_decorative_skipped", 0) + 1
                continue
        stats["figures"] += 1
        entry_images: list[dict] = []
        caption_boxes = pair.get("caption_boxes") or {}
        for item in images:
            entry_box = item.get("box")
            caption_box = caption_boxes.get(str(item.get("region_id") or ""))
            if (
                isinstance(entry_box, (list, tuple)) and len(entry_box) == 4
                and isinstance(caption_box, (list, tuple)) and len(caption_box) == 4
            ):
                entry_x1, entry_y1, entry_x2, entry_y2 = (float(value) for value in entry_box)
                caption_top = float(caption_box[1])
                # 子图题被版面并入图片块时（p39 图 1.17 的“（b） 结构图”落在 image
                # 范围内），裁图会把题字切进图片；这里把下沿收窄到题块上沿，题文本
                # 仍由子图题单独输出。配对逻辑不受影响（只在输出/裁图时收窄）。
                if entry_y1 + 20.0 < caption_top < entry_y2 - 2.0:
                    entry_box = [entry_x1, entry_y1, entry_x2, caption_top - 2.0]
            entry_images.append(
                {
                    "region_id": item.get("region_id"),
                    "box": entry_box,
                    "path": "",
                    "caption": (pair.get("image_captions") or {}).get(str(item.get("region_id") or ""), ""),
                }
            )
        blocks.append(
            {
                "region_id": images[0].get("region_id"),
                "label": "figure",
                "type": "figure",
                "box": images[0].get("box"),
                "images": entry_images,
                "caption": pair["caption"],
                "image": "",
                "engine": "pdf-render",
                "needs_review": False,
                "notes": "",
            }
        )

    stats["inline_formulas_raw_aligned"] = align_stats.get("aligned", 0)
    stats["inline_formulas_raw_failed"] = align_stats.get("failed", 0)

    # 结尾类小标题（结论/小结/总结/摘要/结束语/致谢/参考文献）：排版模型常把这类
    # 左对齐独立短行识别成 text，这里按“整块文本完全等于该词”提升为节标题。
    for block in blocks:
        if block.get("type") != "paragraph":
            continue
        compact = re.sub(r"\s+", "", str(block.get("text") or ""))
        if not _SECTION_ENDING_RE.match(compact):
            continue
        block["type"] = "section_heading"
        block["label"] = "paragraph_title"
        block["text"] = compact
        block["engine"] = f"{block.get('engine') or 'rapidocr'}+ending-heading"
        stats["section_endings_promoted"] = stats.get("section_endings_promoted", 0) + 1

    blocks.sort(key=lambda block: (round(_center(_box_of(block))[1] / 10.0), _center(_box_of(block))[0]))
    return "", blocks, stats


def _drop_cover_art(blocks: list[dict], stats: dict) -> list[dict]:
    """无正文的封面/衬页上，无题装饰图不输出（p1 封面的 `![]()` 插图）。"""
    has_body = any(
        b.get("type") in {"text", "paragraph_title"}
        and b.get("band") not in {"header", "number", "footer"}
        and len(re.sub(r"\s+", "", str(b.get("text") or ""))) >= 4
        for b in blocks
    )
    if has_body:
        return blocks
    kept = []
    for b in blocks:
        if b.get("type") == "figure" and not str(b.get("caption") or "").strip():
            images = b.get("images") or []
            if images and not any(str(img.get("caption") or "").strip() for img in images):
                stats["cover_art_skipped"] = stats.get("cover_art_skipped", 0) + 1
                continue
        kept.append(b)
    return kept


def build_markdown(page: int, blocks: list[dict], stats: dict, meta: dict) -> str:
    """只输出 PDF 页面的正文内容；引擎/耗时/生成时间等元信息写入 blocks.jsonl 与日志，不进 markdown。"""
    del page, stats, meta  # 元信息不写入正文
    lines: list[str] = []
    for block in blocks:
        if block["type"] == "section_heading":
            lines.extend([f"## {block['text']}", ""])
        elif block["type"] == "paragraph":
            lines.extend([block["text"], ""])
        elif block["type"] == "display_formula":
            latex = block.get("latex") or ""
            number = block.get("number") or ""
            lines.append("$$")
            lines.append(latex)
            if number:
                lines.append(f"\\tag{{{number}}}")
            lines.append("$$")
            lines.append("")
        elif block["type"] == "table":
            markdown = (block.get("markdown") or "").strip()
            if markdown:
                lines.extend([markdown, ""])
            elif block.get("needs_review"):
                lines.extend([f"> 表格识别失败：{block.get('notes') or '未知原因'}", ""])
        elif block["type"] == "figure":
            entries = [entry for entry in (block.get("images") or []) if entry.get("path")]
            if not entries and block.get("image"):
                entries = [{"path": block["image"]}]
            caption = _normalize_caption(block.get("caption") or "")
            if entries:
                for index, entry in enumerate(entries):
                    sub_caption = _normalize_caption(entry.get("caption") or "")
                    sub_captions = [
                        _normalize_caption(text)
                        for text in (entry.get("subcaptions") or [])
                    ]
                    sub_captions = [text for text in sub_captions if text] or (
                        [sub_caption] if sub_caption else []
                    )
                    alt = sub_captions[0] if sub_captions else (
                        caption if index == 0 else ""
                    )
                    lines.append(f"![{alt}]({entry['path']})")
                    for text_line in sub_captions:
                        lines.append(text_line)
                lines.append("")
                if caption:
                    # 图题不能只放在 alt 里：Markdown 渲染时不显示 alt，会“有图无题”。
                    lines.extend([caption, ""])
            elif caption:
                lines.extend([caption, ""])
        # inline_formula 不在 M1 正文里输出
    return "\n".join(lines).rstrip() + "\n"


def _split_formula_clusters(
    formula_items: list[dict],
    layout: dict,
    work_dir: Path,
    line_height: float,
    max_rows: int = 4,
) -> tuple[list[dict], int]:
    """把“一框多式”的公式裁图按水平空白带切成多段。

    仅处理高度超过 2.2 倍文本行高的无编号公式框；切分失败时退回整框。
    合成公式项同时写回 layout["items"]，供 assemble 的公式遍历使用。
    """
    if not formula_items or line_height <= 0:
        return formula_items, 0
    from PIL import Image
    import numpy as np

    cluster_dir = work_dir / "cluster"
    cluster_dir.mkdir(parents=True, exist_ok=True)
    result: list[dict] = []
    split_count = 0
    layout_items = layout.get("items") or []
    for item in formula_items:
        box = _box_of(item)
        crop_path = Path(str(item.get("crop") or ""))
        if len(box) != 4 or not crop_path.is_file():
            result.append(item)
            continue
        if (box[3] - box[1]) <= line_height * 2.2:
            result.append(item)
            continue
        try:
            image = Image.open(crop_path).convert("L")
            pixels = np.asarray(image)
            ink = (pixels < 200).sum(axis=1)
            threshold = max(2, int(pixels.shape[1] * 0.005))
            segments: list[tuple[int, int]] = []
            seg_start: int | None = None
            gap = 0
            for y, value in enumerate(ink):
                if value > threshold:
                    if seg_start is None:
                        seg_start = y
                    gap = 0
                elif seg_start is not None:
                    gap += 1
                    if gap >= 6:
                        seg_end = y - gap + 1
                        if seg_end - seg_start >= 20:
                            segments.append((seg_start, seg_end))
                        seg_start = None
                        gap = 0
            if seg_start is not None and len(ink) - seg_start >= 20:
                segments.append((seg_start, len(ink)))
            if not (2 <= len(segments) <= max_rows):
                result.append(item)
                continue
            height = box[3] - box[1]
            crop_height = pixels.shape[0]
            region_id = str(item["region_id"])
            synthetic: list[dict] = []
            for index, (start, end) in enumerate(segments, start=1):
                pad = 4
                top = max(0, start - pad)
                bottom = min(crop_height, end + pad)
                if bottom - top < 12:
                    continue
                target = cluster_dir / f"{region_id}-r{index}.png"
                image.crop((0, top, image.width, bottom)).save(target)
                sub_box = [
                    box[0],
                    box[1] + height * (top / crop_height),
                    box[2],
                    box[1] + height * (bottom / crop_height),
                ]
                clone = dict(item)
                clone["region_id"] = f"{region_id}-r{index}"
                clone["box"] = [round(float(value), 1) for value in sub_box]
                clone["crop"] = str(target)
                synthetic.append(clone)
            if len(synthetic) < 2:
                result.append(item)
                continue
            if item in layout_items:
                layout_items.remove(item)
            layout_items.extend(synthetic)
            result.extend(synthetic)
            split_count += len(synthetic)
        except Exception as exc:  # 切分失败时退回整框，不影响主流程
            print(f"[m1] 公式簇切分失败 {item.get('region_id')}: {exc}", flush=True)
            result.append(item)
    return result, split_count


_NUMBERED_HEADING_FUSION_RE = re.compile(r"^(?P<num>\d+(?:\.\d+){0,3})(?P<rest>.*)$")


def _fix_heading_number_fusion(blocks: list[dict]) -> int:
    """相邻标题推出串号：模型偶尔把“6.2”识成“6.211”（与后一标题 6.2.1 撞号）。

    仅当本标题编号末段不少于 3 位数字（明显是两段粘连）、后一标题比它多一段，
    且本编号等于“后一标题去掉末段”的父级编号再加恰好 2 位数字时，改回父级编号。
    """
    headings = [b for b in blocks if b.get("type") == "section_heading"]
    fixed = 0
    for cur, nxt in zip(headings, headings[1:]):
        text = str(cur.get("text") or "").strip()
        nxt_text = str(nxt.get("text") or "").strip()
        m_cur = _NUMBERED_HEADING_FUSION_RE.match(text)
        m_nxt = _NUMBERED_HEADING_FUSION_RE.match(nxt_text)
        if not m_cur or not m_nxt:
            continue
        parts = m_cur.group("num").split(".")
        if len(parts[-1]) < 3:
            continue
        nxt_parts = m_nxt.group("num").split(".")
        if len(nxt_parts) < 3:
            continue
        if parts[:-1] != nxt_parts[:-2]:
            continue
        parent = ".".join(nxt_parts[:-1])
        flat_cur = "".join(parts)
        flat_parent = "".join(parent.split("."))
        if not flat_cur.startswith(flat_parent):
            continue
        if len(flat_cur) - len(flat_parent) != 2:
            continue
        new_text = parent + m_cur.group("rest")
        if new_text == text:
            continue
        cur["text"] = new_text
        notes = str(cur.get("notes") or "")
        cur["notes"] = (notes + ";heading_number_fusion").strip(";")
        fixed += 1
    return fixed


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description="PDF 单页 -> 结构/正文/行间公式 markdown（M1）")
    parser.add_argument("--pdf", default=str(PDF_DEFAULT))
    parser.add_argument("--page", type=int, default=19)
    parser.add_argument("--dpi", type=int, default=180)
    parser.add_argument("--out", default=str(ROOT / "outputs" / "m1"))
    parser.add_argument("--pages-dir", default=str(ROOT / "outputs" / "pages"))
    parser.add_argument("--force", action="store_true", help="忽略版面/公式缓存，重新检测")
    parser.add_argument("--debug", action="store_true", help="输出调试图（版面框叠图）")
    parser.add_argument(
        "--formula-engine",
        choices=sorted(FORMULA_ENGINES),
        default="ppformulanet-plus-m",
        help="行间公式模型：ppformulanet-plus-m（默认）或 texo",
    )
    parser.add_argument(
        "--sr",
        choices=SR_CHOICES,
        default="none",
        help="公式识别前的轻量超分（T0-1 实验选项，默认 none）",
    )
    args = parser.parse_args()

    started = time.perf_counter()
    out_dir = Path(args.out)
    work_dir = out_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    pages_dir = Path(args.pages_dir)
    pdf = Path(args.pdf)

    page_png = ensure_page(pdf, args.page, args.dpi, pages_dir)
    layout = detect_layout(page_png, work_dir, force=args.force)
    inline_info = detect_inline_formulas(page_png, layout, work_dir, args.dpi, force=args.force)
    layout_items = layout.get("items") or []
    _formulas, number_of = _map_formula_numbers(layout_items)
    inline_ids = [
        item["region_id"]
        for item in layout_items
        if item.get("label") == "formula" and item.get("region_id") not in number_of
    ]
    masked = mask_page(page_png, layout, work_dir, debug=args.debug)
    text_result = ocr_text(masked)
    text_result, _lines_rechecked = _recover_short_lines(masked, text_result, work_dir)

    items = layout_items
    number_items = [item for item in items if item.get("label") == "formula_number" and item.get("crop")]
    number_texts: dict[str, str] = {}
    number_paths: dict[str, str] = {}
    if number_items:
        entries = [
            {
                "id": number["region_id"],
                "image": number["crop"],
                "out": str(work_dir / "number_crops" / f"{number['region_id']}.png"),
            }
            for number in number_items
        ]
        manifest = work_dir / "number_manifest.json"
        manifest.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
        prepared = _run_tools(
            [
                str(ROOT / "scripts" / "prepare_crops.py"),
                "--manifest",
                str(manifest),
                "--border",
                "24",
                "--scale",
                "2",
            ]
        )
        number_paths = {str(row["id"]): str(row["out"]) for row in prepared.get("items") or []}
    print(f"[m1] 公式编号识别（rapidocr，{len(number_items)} 个，已加白边放大）…", flush=True)
    for number in number_items:
        crop = Path(number_paths.get(number["region_id"]) or number["crop"])
        result = ocr_number_crop(crop)
        raw = str(result.get("text") or "").strip()
        if not raw:
            raw = "".join(str(item.get("text") or "") for item in result.get("items") or [])
        number_texts[number["region_id"]] = _normalize_number(raw)

    # 行间公式候选：稍后在 assemble 里按「是否有编号」判定，这里把所有公式裁剪都送去识别
    formula_items = [
        item for item in items if item.get("label") == "formula" and item.get("crop")
    ]
    # 表格内公式：整格识别对超分敏感（实测 espcn_x3 把 ε_r 读成 ε_f），表内公式
    # 一律不用超分；页级公式仍按 --sr 配置。
    table_boxes = [
        tuple(float(v) for v in _box_of(item))
        for item in items
        if item.get("label") == "table" and len(_box_of(item)) == 4
    ]

    def _inside_table(formula: dict) -> bool:
        box = _box_of(formula)
        if len(box) != 4 or not table_boxes:
            return False
        cx = (box[0] + box[2]) / 2.0
        cy = (box[1] + box[3]) / 2.0
        return any(t[0] <= cx <= t[2] and t[1] <= cy <= t[3] for t in table_boxes)

    page_formula_items = [item for item in formula_items if not _inside_table(item)]
    table_formula_items = [item for item in formula_items if _inside_table(item)]
    # 一框多式的公式簇：先按行切分，再逐段识别（仅无编号、且高度异常大的公式框）。
    text_line_heights = [
        box[3] - box[1]
        for line in text_result.get("items") or []
        if (box := _line_box(line)) is not None
    ]
    line_height = (
        sorted(text_line_heights)[len(text_line_heights) // 2]
        if text_line_heights
        else 0.0
    )
    page_formula_items, split_clusters = _split_formula_clusters(
        page_formula_items, layout, work_dir, line_height
    )
    formula_crops = [
        {"id": item["region_id"], "image": item["crop"]} for item in page_formula_items
    ]
    table_formula_crops = [
        {"id": item["region_id"], "image": item["crop"]} for item in table_formula_items
    ]
    formula_cache = work_dir / f"{page_png.stem}.formulas.{args.formula_engine}.{args.sr}.json"
    cached_formulas = (
        json.loads(formula_cache.read_text(encoding="utf-8"))
        if formula_cache.is_file() and not args.force
        else None
    )
    mfd_ids = {str(item.get("region_id")) for item in items if item.get("source") == "mfd"}
    if cached_formulas is not None and not split_clusters and mfd_ids <= set(cached_formulas):
        print(f"[m1] 复用公式识别结果 {formula_cache}", flush=True)
        formulas = cached_formulas
    else:
        formulas = (
            ocr_formulas(formula_crops, work_dir, engine=args.formula_engine, sr=args.sr)
            if formula_crops
            else {}
        )
        if table_formula_crops:
            table_formula_dir = work_dir / "formula-table"
            table_formula_dir.mkdir(parents=True, exist_ok=True)
            table_formulas = ocr_formulas(
                table_formula_crops, table_formula_dir, engine=args.formula_engine, sr="none"
            )
            formulas.update(table_formulas)
        formula_cache.write_text(json.dumps(formulas, ensure_ascii=False, indent=2), encoding="utf-8")

    formulas, inline_single = _recheck_single_letter_inline(items, formulas, number_of, work_dir)
    formulas, inline_retried, inline_recovered = _retry_inline_formulas(
        items, formulas, number_of, work_dir, args.formula_engine
    )
    if inline_single or inline_retried:
        formula_cache.write_text(json.dumps(formulas, ensure_ascii=False, indent=2), encoding="utf-8")

    table_results = ocr_tables(page_png, layout, work_dir, force=args.force)

    # 行内公式的精确插点：对未涂白原页再跑一次正文 OCR，用其行文本与涂白后
    # 行文本对齐，得到公式在涂白文本中的真实切点（见 _aligned_cuts）。
    raw_text_result = None
    if page_formula_items or table_formula_items:
        raw_cache = work_dir / f"{page_png.stem}.text-unmasked.json"
        if raw_cache.is_file() and not args.force:
            try:
                raw_text_result = json.loads(raw_cache.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                raw_text_result = None
        if raw_text_result is None:
            raw_text_result = ocr_text(page_png, "未涂白原页")
            raw_cache.write_text(
                json.dumps(raw_text_result, ensure_ascii=False, indent=2), encoding="utf-8"
            )

    _, blocks, stats = assemble(
        layout, text_result, formulas, number_texts, table_results, raw_text_result
    )
    stats["raw_subcaptions"] = _attach_raw_subcaptions(blocks, raw_text_result)
    stats["subcaptions_recovered"] = _recover_figure_subcaptions(blocks, page_png, work_dir)
    headings_checked, headings_corrected = _recheck_suspect_headings(
        blocks, page_png, work_dir
    )
    stats["headings_rechecked"] = headings_checked
    stats["headings_corrected"] = headings_corrected
    stats["headings_renumbered"] = _fix_heading_number_fusion(blocks)
    figure_dir = out_dir / "images"
    figure_index = 0
    for block in blocks:
        if block.get("type") != "figure":
            continue
        entries = block.get("images") or [{"box": block.get("box")}]
        block["images"] = entries
        for entry in entries:
            figure_index += 1
            box = entry.get("box") or block.get("box") or []
            target = figure_dir / f"page-{args.page:04d}-fig-{figure_index:02d}.png"
            try:
                if len(box) != 4:
                    raise ValueError("图块坐标无效")
                from PIL import Image

                figure_dir.mkdir(parents=True, exist_ok=True)
                with Image.open(page_png) as page_image:
                    x1, y1, x2, y2 = [int(round(float(value))) for value in box]
                    page_image.crop((x1, y1, x2, y2)).save(target)
                entry["path"] = f"images/{target.name}"
            except Exception as exc:  # 裁图失败时退化为只输出图题
                print(f"[m1] 图片裁剪失败 {block.get('region_id')}: {exc}", flush=True)
                entry["path"] = ""
        block["image"] = entries[0].get("path") or ""
    stats["figures_cropped"] = sum(
        1 for block in blocks
        if block.get("type") == "figure"
        and any(entry.get("path") for entry in (block.get("images") or []))
    )
    stats["inline_formulas_retried"] = inline_retried
    stats["inline_formulas_recovered"] = inline_recovered
    stats["inline_formulas_single_rechecked"] = inline_single
    stats["table_formula_crops"] = len(table_formula_crops)
    stats["formula_clusters_split"] = split_clusters
    meta = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "page": args.page,
        "dpi": args.dpi,
        "layout_model": "PP-DocLayout_plus-L",
        "text_engine": "rapidocr",
        "formula_engine": FORMULA_ENGINES[args.formula_engine]["label"],
        "sr": args.sr,
        "inline_model": "pix2text-mfd-1.5" if inline_info.get("added") else "",
    }
    blocks = _drop_cover_art(blocks, stats)
    markdown = build_markdown(args.page, blocks, stats, meta)
    md_path = out_dir / f"page-{args.page:04d}.md"
    md_path.write_text(markdown, encoding="utf-8", newline="\n")
    blocks_path = out_dir / f"page-{args.page:04d}.blocks.jsonl"
    with blocks_path.open("w", encoding="utf-8", newline="\n") as handle:
        for block in blocks:
            handle.write(json.dumps(block, ensure_ascii=False) + "\n")

    elapsed = round(time.perf_counter() - started, 2)
    summary = {
        "ok": True,
        "page": args.page,
        "markdown": str(md_path),
        "blocks": str(blocks_path),
        "debug": str(work_dir / f"{page_png.stem}.debug.png") if args.debug else "",
        "formula_engine": FORMULA_ENGINES[args.formula_engine]["label"],
        "sr": args.sr,
        "elapsed_s": elapsed,
        "stats": stats,
        "timings": {
            "layout_ms": (layout.get("timings") or {}).get("infer_ms"),
            "text_ms": text_result.get("elapsed_ms"),
            "formula_total_ms": sum(float(v.get("elapsed_ms") or 0.0) for v in formulas.values()),
            "inline_ms": inline_info.get("infer_ms"),
        },
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
