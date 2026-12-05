"""增强包（OCR 增强资源）的清单校验与安装。

增强包是一个独立目录，根部 ``pack.json`` 记录版本、许可与各组件文件（相对
路径、字节数、SHA-256）。本模块只做本机读取、校验与安装，不联网；下载与
断点由界面或外部脚本负责。安装只写目标增强包目录，不触碰其它目录。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

SCHEMA_VERSION = 1
MANIFEST_NAME = "pack.json"
_SHA256_CHARS = set("0123456789abcdef")


class PackError(RuntimeError):
    """增强包清单或文件不符合约定。"""


def _digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


def _safe_relative(raw: object, label: str = "路径") -> str:
    if not isinstance(raw, str) or not raw:
        raise PackError(f"增强包{label}必须是非空字符串。")
    if "\\" in raw:
        raise PackError(f"增强包{label}必须使用 /：{raw}")
    if raw.startswith("/") or ":" in raw:
        raise PackError(f"增强包{label}必须是相对路径：{raw}")
    parts = Path(raw).parts
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise PackError(f"增强包{label}越界：{raw}")
    return Path(raw).as_posix()


def read_manifest(path: Path) -> dict:
    """读取并校验 pack.json；返回原始字典（已确认结构合法）。"""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise PackError(f"无法读取增强包清单：{exc}") from exc
    except json.JSONDecodeError as exc:
        raise PackError(f"增强包清单不是合法 JSON：{exc}") from exc
    if not isinstance(raw, dict):
        raise PackError("增强包清单必须是对象。")
    if raw.get("schema") != SCHEMA_VERSION:
        raise PackError(f"增强包清单版本不受支持：{raw.get('schema')!r}")
    for key in ("name", "version", "license"):
        if not isinstance(raw.get(key), str) or not raw[key]:
            raise PackError(f"增强包清单缺少 {key}。")
    components = raw.get("components")
    if not isinstance(components, dict) or not components:
        raise PackError("增强包清单缺少组件。")
    seen: set[str] = set()
    for name, component in components.items():
        if not isinstance(component, dict):
            raise PackError(f"组件 {name} 必须是对象。")
        _safe_relative(component.get("root"), f" {name} 的根目录")
        files = component.get("files")
        if not isinstance(files, list) or not files:
            raise PackError(f"组件 {name} 没有文件。")
        for entry in files:
            if not isinstance(entry, dict):
                raise PackError(f"组件 {name} 的文件条目必须是对象。")
            relative = _safe_relative(entry.get("path"), "文件")
            if relative in seen:
                raise PackError(f"增强包清单重复文件：{relative}")
            seen.add(relative)
            digest = entry.get("sha256")
            if (
                not isinstance(digest, str)
                or len(digest) != 64
                or not set(digest.lower()) <= _SHA256_CHARS
            ):
                raise PackError(f"文件 {relative} 的 sha256 无效。")
            size = entry.get("size")
            if not isinstance(size, int) or isinstance(size, bool) or size < 0:
                raise PackError(f"文件 {relative} 的 size 无效。")
    return raw


def verify(root: Path, manifest: dict) -> list[str]:
    """逐文件核对存在性、字节数与 SHA-256；返回问题列表（空即通过）。"""
    root = Path(root)
    problems: list[str] = []
    for component in manifest["components"].values():
        for entry in component["files"]:
            relative = entry["path"]
            file_path = root / relative
            if not file_path.is_file():
                problems.append(f"{relative} 缺失")
                continue
            if file_path.stat().st_size != entry["size"]:
                problems.append(f"{relative} 大小不符")
                continue
            if _digest(file_path) != entry["sha256"].lower():
                problems.append(f"{relative} SHA-256 不符")
    return problems


def component_root(root: Path, manifest: dict, component: str) -> Path:
    """返回某组件在包内的模型目录（清单的 root）。"""
    if component not in manifest["components"]:
        raise PackError(f"增强包没有组件 {component}。")
    relative = _safe_relative(
        manifest["components"][component]["root"], f" {component} 的根目录"
    )
    return Path(root) / relative


def load_installed(base_dir: Path) -> tuple[Path, dict] | None:
    """读取已安装增强包；未安装或清单损坏时返回 None。"""
    base_dir = Path(base_dir)
    manifest_path = base_dir / MANIFEST_NAME
    if not manifest_path.is_file():
        return None
    try:
        return base_dir, read_manifest(manifest_path)
    except PackError:
        return None


def install(source: Path, target: Path) -> Path:
    """校验源包后安装到 target；校验失败或替换失败时保留既有 target。"""
    source = Path(source)
    target = Path(target)
    manifest = read_manifest(source / MANIFEST_NAME)
    problems = verify(source, manifest)
    if problems:
        raise PackError("增强包校验失败：" + "；".join(problems[:5]))
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}-", dir=target.parent))
    try:
        staged = staging / "pack"
        shutil.copytree(source, staged)
        if target.exists():
            backup = target.with_name(target.name + ".old")
            if backup.exists():
                shutil.rmtree(backup)
            os.replace(target, backup)
            try:
                os.replace(staged, target)
            except OSError:
                os.replace(backup, target)
                raise
            shutil.rmtree(backup, ignore_errors=True)
        else:
            os.replace(staged, target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return target
