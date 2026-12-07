from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OCR_SRC = ROOT / "packaging" / "ocr_chain" / "src"
TABLE_OCR = OCR_SRC / "ocr_hub" / "adapters" / "table_ocr.py"


def _module():
    sys.path.insert(0, str(OCR_SRC))
    spec = importlib.util.spec_from_file_location("table_ocr_deskew_test", TABLE_OCR)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_estimate_skew_recovers_rotated_grid() -> None:
    try:
        import cv2
        import numpy as np
    except ImportError:  # pragma: no cover - 测试环境缺 cv2 时跳过
        return

    module = _module()
    binary = np.zeros((600, 800), dtype=np.uint8)
    for y in (100, 180, 260, 340, 420):
        cv2.line(binary, (100, y), (700, y), 255, 2)
    for x in (100, 250, 400, 550, 700):
        cv2.line(binary, (x, 100), (x, 420), 255, 2)

    # 模拟扫描倾斜 +1.0 度，估计器应返回约 -1.0 度来校正。
    rotated = module._rotate(binary, 1.0, 0)
    angle = module._estimate_skew(rotated)
    assert abs(angle + 1.0) < 0.25, angle

    corrected = module._rotate(rotated, angle, 0)
    xs, ys = module.detect_grid(corrected)
    assert len(xs) >= 5
    assert len(ys) >= 5


def test_estimate_skew_skips_straight_grid() -> None:
    try:
        import cv2
        import numpy as np
    except ImportError:  # pragma: no cover
        return

    module = _module()
    binary = np.zeros((500, 700), dtype=np.uint8)
    for y in (80, 160, 240, 320, 400):
        cv2.line(binary, (60, y), (640, y), 255, 2)
    for x in (60, 200, 340, 480, 640):
        cv2.line(binary, (x, 80), (x, 400), 255, 2)
    assert module._estimate_skew(binary) == 0.0
