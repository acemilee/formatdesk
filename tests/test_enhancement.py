import hashlib
import json
from pathlib import Path

import pytest

from formatdesk import enhancement


def _entry(relative: str, data: bytes) -> dict:
    return {
        "path": relative,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def _pack(tmp_path: Path) -> tuple[Path, dict]:
    source = tmp_path / "source"
    files = {
        "layout/inference.json": b'{"model": "layout"}',
        "formula/inference.json": b'{"model": "formula"}',
        "ocr/det/inference.json": b'{"model": "det"}',
    }
    for relative, data in files.items():
        target = source / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    manifest = {
        "schema": 1,
        "name": "formatdesk-enhancement",
        "version": "2026.12.04",
        "license": "Apache-2.0",
        "source": "PaddleOCR 官方模型",
        "components": {
            "layout": {"root": "layout", "files": [_entry("layout/inference.json", files["layout/inference.json"])]},
            "formula": {"root": "formula", "files": [_entry("formula/inference.json", files["formula/inference.json"])]},
            "ocr": {"root": "ocr", "files": [_entry("ocr/det/inference.json", files["ocr/det/inference.json"])]},
        },
    }
    (source / enhancement.MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    return source, manifest


def test_read_manifest_roundtrip(tmp_path):
    source, manifest = _pack(tmp_path)
    loaded = enhancement.read_manifest(source / enhancement.MANIFEST_NAME)
    assert loaded["name"] == manifest["name"]
    assert sorted(loaded["components"]) == ["formula", "layout", "ocr"]


def test_read_manifest_rejects_bad_schema(tmp_path):
    source, _ = _pack(tmp_path)
    manifest = json.loads((source / enhancement.MANIFEST_NAME).read_text(encoding="utf-8"))
    manifest["schema"] = 2
    (source / enhancement.MANIFEST_NAME).write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(enhancement.PackError, match="版本"):
        enhancement.read_manifest(source / enhancement.MANIFEST_NAME)


@pytest.mark.parametrize("bad", ["../escape.bin", "/abs.bin", "C:/win.bin", "a\\b.bin", ""])
def test_read_manifest_rejects_unsafe_paths(tmp_path, bad):
    source, _ = _pack(tmp_path)
    manifest = json.loads((source / enhancement.MANIFEST_NAME).read_text(encoding="utf-8"))
    manifest["components"]["layout"]["files"][0]["path"] = bad
    (source / enhancement.MANIFEST_NAME).write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(enhancement.PackError):
        enhancement.read_manifest(source / enhancement.MANIFEST_NAME)


def test_read_manifest_rejects_duplicate_file(tmp_path):
    source, _ = _pack(tmp_path)
    manifest = json.loads((source / enhancement.MANIFEST_NAME).read_text(encoding="utf-8"))
    duplicated = dict(manifest["components"]["layout"]["files"][0])
    manifest["components"]["ocr"]["files"].append(duplicated)
    (source / enhancement.MANIFEST_NAME).write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(enhancement.PackError, match="重复"):
        enhancement.read_manifest(source / enhancement.MANIFEST_NAME)


def test_verify_ok(tmp_path):
    source, manifest = _pack(tmp_path)
    assert enhancement.verify(source, manifest) == []


def test_verify_detects_tampered_file(tmp_path):
    source, manifest = _pack(tmp_path)
    (source / "formula/inference.json").write_bytes(b'{"model": "changed"}')
    problems = enhancement.verify(source, manifest)
    assert problems and "SHA-256" in problems[0]


def test_verify_detects_missing_file(tmp_path):
    source, manifest = _pack(tmp_path)
    (source / "layout/inference.json").unlink()
    problems = enhancement.verify(source, manifest)
    assert problems and "缺失" in problems[0]


def test_component_root(tmp_path):
    source, manifest = _pack(tmp_path)
    assert enhancement.component_root(source, manifest, "ocr") == source / "ocr"
    with pytest.raises(enhancement.PackError, match="没有组件"):
        enhancement.component_root(source, manifest, "table")


def test_install_and_load(tmp_path):
    source, _ = _pack(tmp_path)
    target = tmp_path / "installed" / "enhancement"
    enhancement.install(source, target)
    assert (target / "formula/inference.json").is_file()
    installed = enhancement.load_installed(target)
    assert installed is not None
    root, manifest = installed
    assert root == target
    assert "formula" in manifest["components"]


def test_install_refuses_broken_pack_and_keeps_old(tmp_path):
    source, _ = _pack(tmp_path)
    target = tmp_path / "installed" / "enhancement"
    enhancement.install(source, target)
    before = (target / "layout/inference.json").read_bytes()

    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / enhancement.MANIFEST_NAME).write_bytes(
        (source / enhancement.MANIFEST_NAME).read_bytes()
    )
    for relative in ("layout/inference.json", "formula/inference.json", "ocr/det/inference.json"):
        path = broken / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"tampered")

    with pytest.raises(enhancement.PackError, match="校验失败"):
        enhancement.install(broken, target)
    assert (target / "layout/inference.json").read_bytes() == before
