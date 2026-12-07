"""OCR 工作区自动发现测试。"""

from __future__ import annotations

from pathlib import Path

from formatdesk import tasks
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
    for name in ("FORMATDESK_OCR_WORKSPACE", "FORMATDESK_OCR_SUPPORT"):
        monkeypatch.delenv(name, raising=False)
    assert find_ocr_workspace(str(tmp_path / "missing"), roots=[tmp_path]) is None


def test_legacy_support_env_name_is_accepted(tmp_path, monkeypatch):
    workspace = _make_workspace(tmp_path / "ws")
    monkeypatch.delenv("FORMATDESK_OCR_WORKSPACE", raising=False)
    monkeypatch.setenv("FORMATDESK_OCR_SUPPORT", str(workspace))
    assert find_ocr_workspace("") == workspace


def test_localappdata_workspace_is_a_standard_root(tmp_path, monkeypatch):
    local = tmp_path / "Local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.delenv("FORMATDESK_OCR_WORKSPACE", raising=False)
    monkeypatch.delenv("FORMATDESK_OCR_SUPPORT", raising=False)
    roots = tasks._workspace_roots()
    assert local / "FormatDesk" in roots
    workspace = _make_workspace(local / "FormatDesk" / "ocr-support")
    assert find_ocr_workspace("") == workspace
