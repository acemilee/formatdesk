"""精修产物图片引用的复制逻辑（不依赖外部 OCR 工作区）。"""

from __future__ import annotations

from pathlib import Path

from formatdesk.refine import _copy_references


def test_copy_references_keeps_relative_directories(tmp_path: Path) -> None:
    page = tmp_path / "page"
    (page / "figures").mkdir(parents=True)
    (page / "images").mkdir()
    (page / "figures" / "p0024-table-1.png").write_bytes(b"table")
    (page / "images" / "page-1.png").write_bytes(b"image")
    text = (
        "![表格 page-0024-b15](figures/p0024-table-1.png)\n"
        "![第 1 页图 1](images/page-1.png)\n"
        "![外链](https://example.com/x.png)\n"
    )
    target = tmp_path / "out"
    target.mkdir()

    copied = _copy_references([text], [page], target)

    assert copied == 2
    assert (target / "figures" / "p0024-table-1.png").read_bytes() == b"table"
    assert (target / "images" / "page-1.png").read_bytes() == b"image"


def test_copy_references_ignores_outside_the_page(tmp_path: Path) -> None:
    page = tmp_path / "page"
    page.mkdir()
    (tmp_path / "secret.png").write_bytes(b"secret")
    target = tmp_path / "out"
    target.mkdir()

    copied = _copy_references(["![x](../secret.png)"], [page], target)

    assert copied == 0
    assert not (target / "secret.png").exists()
