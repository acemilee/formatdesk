"""OCR 工作区自动发现测试。"""

from __future__ import annotations

from pathlib import Path

from formatdesk.tasks import find_ocr_workspace


def _make_workspace(root: Path) -> Path:
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "pdf_page_m1.py").write_text("", encoding="utf-8")
    (root / "envs" / "tools" / "Scripts").mkdir(parents=True)
    (root / "envs" / "tools" / "Scripts" / "python.exe").write_text("", encoding="utf-8")
    return root


def test_configured_workspace_wins(tmp_path, monkeypatch):
    workspace = _make_workspace(tmp_path / "ws")
    monkeypatch.delenv("FORMATDESK_OCR_WORKSPACE", raising=False)
    assert find_ocr_workspace(str(workspace)) == workspace


def test_env_workspace_is_used_when_configured_is_empty_or_invalid(tmp_path, monkeypatch):
    workspace = _make_workspace(tmp_path / "ws")
    monkeypatch.setenv("FORMATDESK_OCR_WORKSPACE", str(workspace))
    assert find_ocr_workspace("") == workspace
    assert find_ocr_workspace(str(tmp_path / "missing")) == workspace


def test_missing_workspace_returns_none(tmp_path, monkeypatch):
    monkeypatch.delenv("FORMATDESK_OCR_WORKSPACE", raising=False)
    assert find_ocr_workspace(str(tmp_path / "missing"), roots=[tmp_path]) is None
