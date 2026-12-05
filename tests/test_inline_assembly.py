from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "packaging" / "ocr_chain" / "scripts" / "pdf_page_m1.py"


def _module():
    spec = importlib.util.spec_from_file_location("pdf_page_m1_inline_test", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_split_text_by_formula_anchor() -> None:
    module = _module()
    fragments = module._split_text_by_formulas(
        "为温度系数，为高度系数。",
        (1383.9, 802.9, 1706.1, 855.0),
        [(1617.6, 813.5, 1656.9, 849.1)],
    )
    assert [text for _x, text in fragments] == ["为温度系数，", "为高度系数。"]


def test_join_pieces_puts_math_back_in_place() -> None:
    module = _module()
    pieces = [
        (1349.0, "$F_t$", True),
        (1383.9, "为温度系数，", False),
        (1617.6, "$F_a$", True),
        (1656.9, "为高度系数。", False),
    ]
    assert module._join_pieces(pieces) == "$F_t$为温度系数，$F_a$为高度系数。"


def test_adjacent_math_gets_a_space() -> None:
    module = _module()
    assert module._join_pieces([(1.0, "$a$", True), (2.0, "$b$", True)]) == "$a$ $b$"


def test_normalize_fraktur_single_letter() -> None:
    module = _module()
    assert module._normalize_inline_latex(r"P_{\mathfrak{a}}") == "P_{a}"
    assert module._normalize_inline_latex(r"P_{\mathbf{avg}}") == r"P_{\mathbf{avg}}"
