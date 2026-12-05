"""构建 FormatDesk OCR 增强包（离线、可重复）。

用法（在 `formatdesk/` 项目根执行）：

    python packaging/build_enhancement_pack.py `
        --source E:\\Task26-11\\OCR_test\\models\\paddlex\\official_models `
        --out build\\enhance-pack

缺省只生成 `pack.json` 清单并报告体积（不复制文件）；加 `--copy` 才把模型
文件复制进包目录，得到一个可安装的增强包。包格式见 docs/增强包方案.md。

本脚本不联网、不改动源模型目录；源模型来自 PaddleOCR 官方发布（Apache-2.0）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from datetime import date
from pathlib import Path

NAME = "formatdesk-enhancement"
LICENSE = "Apache-2.0"

# 组件 -> [(源模型目录名, 包内目标子目录)]
COMPONENTS: dict[str, list[tuple[str, str]]] = {
    "layout": [("PP-DocLayout_plus-L", "layout")],
    "formula": [("PP-FormulaNet_plus-M", "formula")],
    "ocr": [
        ("PP-OCRv6_medium_det", "ocr/det"),
        ("PP-OCRv6_medium_rec", "ocr/rec"),
    ],
}


def _sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


def build(
    source: Path,
    out: Path,
    *,
    components: list[str],
    copy_files: bool,
    version: str,
) -> dict:
    missing = [
        model_dir
        for component in components
        for model_dir, _ in COMPONENTS[component]
        if not (source / model_dir).is_dir()
    ]
    if missing:
        raise SystemExit(
            "缺少模型目录：" + "、".join(missing) + "；请检查 --source 是否指向官方模型目录。"
        )

    manifest: dict = {
        "schema": 1,
        "name": NAME,
        "version": version,
        "license": LICENSE,
        "source": "PaddleOCR 官方发布模型（本地构建）",
        "created": date.today().isoformat(),
        "components": {},
    }
    total = 0
    for component in components:
        files: list[dict] = []
        models: list[str] = []
        for model_dir, destination in COMPONENTS[component]:
            root = source / model_dir
            models.append(model_dir)
            for file_path in sorted(root.rglob("*")):
                if not file_path.is_file():
                    continue
                relative = f"{destination}/{file_path.relative_to(root).as_posix()}"
                size = file_path.stat().st_size
                files.append(
                    {"path": relative, "size": size, "sha256": _sha256(file_path)}
                )
                total += size
                if copy_files:
                    target = out / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(file_path, target)
        manifest["components"][component] = {
            "model": ", ".join(models),
            "root": COMPONENTS[component][0][1].split("/")[0],
            "files": files,
        }

    out.mkdir(parents=True, exist_ok=True)
    (out / "pack.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return {
        "manifest": out / "pack.json",
        "files": sum(len(c["files"]) for c in manifest["components"].values()),
        "bytes": total,
        "copied": copy_files,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="构建 FormatDesk OCR 增强包")
    parser.add_argument("--source", required=True, type=Path, help="官方模型目录")
    parser.add_argument("--out", default=Path("build/enhance-pack"), type=Path, help="包输出目录")
    parser.add_argument(
        "--components",
        default="layout,formula,ocr",
        help="逗号分隔的组件：layout,formula,ocr",
    )
    parser.add_argument("--copy", action="store_true", help="复制模型文件（缺省只写清单）")
    parser.add_argument("--version", default=date.today().isoformat(), help="包版本")
    args = parser.parse_args(argv)

    components = [item.strip() for item in args.components.split(",") if item.strip()]
    unknown = [item for item in components if item not in COMPONENTS]
    if unknown:
        parser.error("未知组件：" + "、".join(unknown))
    if not components:
        parser.error("至少选择一个组件。")

    source = args.source.expanduser().resolve()
    out = args.out.expanduser().resolve()
    if not source.is_dir():
        parser.error(f"源模型目录不存在：{source}")
    if out == source or source in out.parents:
        parser.error("--out 不能位于 --source 内。")

    result = build(
        source,
        out,
        components=components,
        copy_files=args.copy,
        version=args.version,
    )
    print(f"清单：{result['manifest']}")
    print(f"组件：{', '.join(components)}；文件 {result['files']} 个；合计 {result['bytes'] / 1024 / 1024:.1f} MiB")
    print("已复制模型文件，可安装。" if result["copied"] else "未复制文件（加 --copy 生成可安装包）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
