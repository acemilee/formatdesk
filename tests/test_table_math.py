from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OCR_SRC = ROOT / "packaging" / "ocr_chain" / "src"
TABLE_OCR = OCR_SRC / "ocr_hub" / "adapters" / "table_ocr.py"


def _module():
    sys.path.insert(0, str(OCR_SRC))
    spec = importlib.util.spec_from_file_location("table_ocr_math_test", TABLE_OCR)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_header_math_parts() -> None:
    module = _module()
    assert module._header_math_parts("温度系数F") == ("温度系数", "F", "")
    assert module._header_math_parts("高度系数F（平均值）") == ("高度系数", "F", "（平均值）")
    assert module._header_math_parts("增益K(峰值)") == ("增益", "K", "(峰值)")


def test_header_math_parts_rejects_non_math() -> None:
    module = _module()
    assert module._header_math_parts("温度/℃") is None
    assert module._header_math_parts("频率/MHz") is None
    assert module._header_math_parts("$F_{t}$") is None
    assert module._header_math_parts("F") is None


def test_math_pair_finds_base_and_subscript() -> None:
    try:
        import cv2
        import numpy as np
    except ImportError:  # pragma: no cover - 测试环境缺 cv2 时跳过
        return
    module = _module()
    image = np.full((60, 220, 3), 255, dtype=np.uint8)
    cv2.putText(image, "F", (120, 42), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (0, 0, 0), 2, cv2.LINE_AA)
    cv2.putText(image, "t", (141, 45), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 1, cv2.LINE_AA)
    pair = module._math_pair(image)
    assert pair is not None
    assert pair[0]["w"] > pair[1]["w"]
