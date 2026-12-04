"""适配器共享工具：参数解析、统一结果结构、原子写入。

适配器的硬约定：
* 只通过 ``--result-json`` 文件返回结构化结果（不解析 stdout）；
* 结果文件遵循 ``schema_version`` 规定的字段；
* 失败时也尽量写出带 ``ok=false``/``error`` 的结果文件，并返回非 0 退出码。
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import tempfile
import time
import traceback
from importlib import metadata
from pathlib import Path
from typing import Any, Callable


def _package_versions(names: tuple[str, ...]) -> dict[str, str | None]:
    versions: dict[str, str | None] = {}
    for name in names:
        try:
            versions[name] = metadata.version(name)
        except Exception:  # pragma: no cover - 环境缺包时才走到这里
            versions[name] = None
    return versions


def write_result(path: str | Path, payload: dict[str, Any]) -> None:
    """原子写 JSON（UTF-8、不转义中文），避免读到半截文件。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="ocr_result_", suffix=".json", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(tmp_name, target)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def parse_opts(values: list[str]) -> dict[str, str]:
    """把 ``--opt key=value`` 列表解析成字典。"""
    opts: dict[str, str] = {}
    for item in values or []:
        key, sep, value = item.partition("=")
        if not sep:
            raise SystemExit(f"--opt 需要 KEY=VALUE 形式，收到: {item!r}")
        opts[key.strip()] = value.strip()
    return opts


def as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def run_adapter(
    run: Callable[[argparse.Namespace], dict[str, Any]],
    *,
    engine: str,
    kind: str,
    versions: tuple[str, ...] = (),
) -> None:
    """适配器主函数包裹：解析参数 -> 执行 -> 写统一结果 -> 退出。"""
    from ocr_hub import SCHEMA_VERSION

    parser = argparse.ArgumentParser(description=f"{engine} OCR adapter")
    parser.add_argument(
        "--image",
        default="",
        help="输入图片路径（批量适配器可省略，改由 --opt manifest=... 指定）",
    )
    parser.add_argument("--result-json", required=True, help="结构化结果输出路径")
    parser.add_argument("--model", default="", help="模型标识/名称（可选）")
    parser.add_argument("--model-dir", default="", help="本地模型目录（可选）")
    parser.add_argument("--weights", default="", help="本地权重文件（可选）")
    parser.add_argument("--lang", default="", help="文字识别语言（可选）")
    parser.add_argument("--max-length", type=int, default=1024, help="生成式模型的最大长度")
    parser.add_argument("--out-dir", default="", help="附加输出目录（如版面裁剪图）")
    parser.add_argument(
        "--opt",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="引擎私有选项，可重复",
    )
    args = parser.parse_args()
    args.opts = parse_opts(args.opt)

    base: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "engine": engine,
        "kind": kind,
        "image": str(Path(args.image).resolve()) if args.image else "",
        "device": "cpu",
        "python": platform.python_version(),
        "package_versions": _package_versions(versions),
        "items": [],
        "warnings": [],
        "timings": {},
    }

    started = time.perf_counter()
    try:
        out = run(args)
    except Exception as exc:  # noqa: BLE001 - 适配器要把任何异常变成结构化结果
        base.update(
            {
                "ok": False,
                "model": args.model or "",
                "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 1),
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(limit=6),
            }
        )
        write_result(args.result_json, base)
        raise SystemExit(1) from exc

    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
    items = out.get("items") or []
    base.update(
        {
            "ok": True,
            "model": out.get("model") or args.model or "",
            "elapsed_ms": elapsed_ms,
            "items": items,
            "extra": out.get("extra") or {},
            "warnings": out.get("warnings") or [],
            "timings": out.get("timings") or {},
            "device": out.get("device") or "cpu",
        }
    )
    if kind == "text":
        texts = [str(item.get("text") or "") for item in items if item.get("text")]
        base["text"] = out.get("text") if out.get("text") is not None else "\n".join(texts)
    elif kind == "formula":
        latexes = [str(item.get("latex") or "") for item in items if item.get("latex")]
        base["latex"] = out.get("latex") if out.get("latex") is not None else "\n\n".join(latexes)

    write_result(args.result_json, base)
