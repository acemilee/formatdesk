"""精修档外部链路测试（复用 OCR_test 工作区，默认跳过）。

设置 ``FORMATDESK_TEST_EXTERNAL=1`` 且存在 OCR 工作区时才运行；单页约 1 分钟。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from formatdesk import refine
from formatdesk.tasks import JobError

WORKSPACE = Path(os.environ.get("FORMATDESK_TEST_OCR_WORKSPACE", r"E:\Task26-11\OCR_test"))
BOOK = Path(__file__).resolve().parents[1] / "验证" / "实用射频测试和测量.pdf"

pytestmark = pytest.mark.skipif(
    os.environ.get("FORMATDESK_TEST_EXTERNAL") != "1" or not WORKSPACE.is_dir() or not BOOK.is_file(),
    reason="精修外部链路测试需 FORMATDESK_TEST_EXTERNAL=1、OCR 工作区与样书",
)


def test_refine_page_19_matches_reference(tmp_path):
    target = tmp_path / "book-p19.md"
    emitted: list[tuple[str, int]] = []
    warnings = refine.convert(BOOK, target, WORKSPACE, lambda label, progress: emitted.append((label, progress)),
                              page_range=((19, 19),))
    text = target.read_text(encoding="utf-8")
    assert text.startswith("<!-- page 19 refine -->")
    assert "电容和电感" in text
    assert text.count("\\tag{") >= 7
    assert warnings == ()
    assert emitted and emitted[-1][1] == 100


def test_refine_requires_workspace(tmp_path):
    with pytest.raises(JobError) as excinfo:
        refine.convert(BOOK, tmp_path / "x.md", None, lambda label, progress: None,
                       page_range=((19, 19),))
    assert excinfo.value.kind == "dependency"
