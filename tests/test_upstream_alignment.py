"""上游对齐护栏测试。

这些断言的作用：让“上游没有的行为”在测试阶段就失败，而不是等到用户发现。
"""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKER = ROOT / "packaging" / "check_upstream_alignment.py"


def _checker():
    spec = importlib.util.spec_from_file_location("check_upstream_alignment", CHECKER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_repo_matches_upstream_baseline():
    result = _checker().check()
    assert result["ok"], f"存在未登记的上游漂移：{result.get('unapproved')}"


def test_baseline_covers_core_files():
    payload = json.loads((ROOT / "packaging" / "upstream_baseline.json").read_text(encoding="utf-8"))
    files = payload["files"]
    for rel in (
        "src/formatdesk/refine.py",
        "src/formatdesk/tasks.py",
        "tests/test_tasks.py",
        "packaging/ocr_chain/scripts/pdf_page_m1.py",
        "packaging/formatdesk.spec",
    ):
        assert rel in files, f"基线缺少 {rel}"
    assert payload["upstream_version"].startswith("v0.1")


def test_allowlist_entries_are_traceable():
    module = _checker()
    payload = json.loads(
        (ROOT / "packaging" / "upstream_local_patches.json").read_text(encoding="utf-8")
    )
    for entry in payload["patches"]:
        assert entry.get("kind") in {"added", "modified", "missing"}
        assert module.in_scope(entry["path"]), entry["path"]
        for field in ("reason", "approved_by", "date", "commit"):
            assert str(entry.get(field, "")).strip(), f"白名单缺字段 {field}: {entry}"


def test_official_table_output_has_no_image_crops():
    text = (ROOT / "packaging" / "ocr_chain" / "scripts" / "pdf_page_m1.py").read_text(encoding="utf-8")
    for marker in ("detect_chart_regions", "figure_image", "figures/", "<!-- chart"):
        assert marker not in text, f"官方管线脚本中不应出现本地裁图标记：{marker}"
    assert '"type": "table"' in text
