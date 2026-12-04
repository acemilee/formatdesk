"""ocr_hub 命令行入口：列出引擎、自检、单引擎运行、全量冒烟测试。

用法（在仓库根目录）::

    python scripts\\ocr.py list
    python scripts\\ocr.py doctor
    python scripts\\ocr.py run ppformulanet-plus-s
    python scripts\\ocr.py run texo --image assets\\samples\\formula\\formula_integral.png
    python scripts\\ocr.py smoke

所有引擎都在各自虚拟环境（envs/*）里以子进程运行，本进程只依赖标准库。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from ocr_hub import __version__
from ocr_hub.paths import ENVS_DIR, MODELS_DIR, OUTPUTS_DIR, ROOT, venv_python
from ocr_hub.registry import ENGINES, get
from ocr_hub.runner import run_engine

# 每个引擎必须存在的关键产物（相对仓库根）；用于 doctor / smoke 前置检查
ENGINE_ARTIFACTS: dict[str, tuple[tuple[str, str], ...]] = {
    "paddleocr": (
        ("models/paddlex/official_models/PP-OCRv6_medium_det", "PP-OCRv6 检测模型"),
        ("models/paddlex/official_models/PP-OCRv6_medium_rec", "PP-OCRv6 识别模型"),
    ),
    "ppformulanet-plus-s": (
        ("models/paddlex/official_models/PP-FormulaNet_plus-S", "PP-FormulaNet_plus-S 权重"),
    ),
    "ppformulanet-plus-m": (
        ("models/paddlex/official_models/PP-FormulaNet_plus-M", "PP-FormulaNet_plus-M 权重"),
    ),
    "rapidocr": (
        ("envs/rapidocr/Lib/site-packages/rapidocr/models", "内置 ONNX 模型（随 wheel 安装）"),
    ),
    "texo": (
        ("models/texo/model.safetensors", "Texo 权重"),
        ("models/texo/config.json", "Texo 配置"),
        ("models/texo/tokenizer.json", "Texo tokenizer"),
    ),
    "pix2tex": (
        ("models/pix2tex/weights.pth", "pix2tex 权重"),
    ),
}


def _enable_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except Exception:
            pass


def _artifact_status(engine_id: str) -> list[tuple[str, Path, bool]]:
    rows = []
    for relative, label in ENGINE_ARTIFACTS.get(engine_id, ()):
        path = ROOT / relative
        rows.append((label, path, path.exists()))
    return rows


def _env_status(spec) -> list[tuple[str, bool]]:
    python = venv_python(spec.venv)
    adapter_file = ROOT / "src" / "ocr_hub" / "adapters" / f"{spec.adapter}.py"
    sample = ROOT / spec.default_sample
    return [
        (f"虚拟环境 envs/{spec.venv}/Scripts/python.exe", python.exists()),
        (f"适配器 src/ocr_hub/adapters/{spec.adapter}.py", adapter_file.exists()),
        (f"默认样本 {spec.default_sample}", sample.exists()),
    ]


def _format_check(ok: bool) -> str:
    return "OK    " if ok else "缺失  "


def cmd_list(args: argparse.Namespace) -> int:
    print(f"ocr_hub {__version__}  |  已部署引擎 {len(ENGINES)} 个\n")
    print(f"{'引擎 ID':<22}{'类型':<10}{'虚拟环境':<12}{'说明'}")
    print("-" * 110)
    for spec in ENGINES.values():
        print(f"{spec.engine_id:<22}{spec.kind:<10}{spec.venv:<12}{spec.display_name}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    specs = [get(args.engine)] if args.engine else list(ENGINES.values())
    all_ok = True
    for spec in specs:
        print(f"\n[{spec.engine_id}] {spec.display_name}")
        for label, ok in _env_status(spec):
            print(f"  {_format_check(ok)} {label}")
            all_ok = all_ok and ok
        for label, path, ok in _artifact_status(spec.engine_id):
            shown = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
            print(f"  {_format_check(ok)} {label}: {shown}")
            all_ok = all_ok and ok
    print()
    print("全部就绪，可以运行 smoke。" if all_ok else "存在缺失项：请先运行 scripts/bootstrap/setup-all.ps1 与 scripts/download_models.ps1")
    return 0 if all_ok else 1


def _summary(result: dict) -> str:
    if not result.get("ok"):
        return f"失败: {result.get('error', '未知错误')}"
    parts = [
        f"model={result.get('model', '')}",
        f"elapsed={result.get('elapsed_ms', 0)} ms",
    ]
    timings = result.get("timings") or {}
    if timings:
        parts.append("timings=" + "/".join(f"{k}:{v}" for k, v in timings.items() if isinstance(v, (int, float))))
    if result.get("kind") == "text":
        text = (result.get("text") or "").replace("\n", " ⏎ ")
        parts.append(f"text={text[:160]}")
    else:
        latex = (result.get("latex") or "").replace("\n", " ")
        parts.append(f"latex={latex[:160]}")
    return " | ".join(parts)


def cmd_run(args: argparse.Namespace) -> int:
    spec = get(args.engine)
    image = Path(args.image) if args.image else ROOT / spec.default_sample
    if not image.is_absolute():
        image = (ROOT / image).resolve()
    if not image.exists():
        print(f"输入图片不存在: {image}", file=sys.stderr)
        return 2

    print(f"引擎: {spec.engine_id} ({spec.display_name})\n图片: {image}\n运行中……")
    started = time.perf_counter()
    result = run_engine(spec, image, timeout_s=args.timeout)
    print(f"\n返回码: {result.get('run', {}).get('returncode')} | 总耗时: {round((time.perf_counter() - started) * 1000, 1)} ms")
    print(_summary(result))
    if result.get("stderr_tail"):
        print("\nSTDERR 尾部:\n" + result["stderr_tail"])

    if args.json:
        out = Path(args.json)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n结果已写入: {out}")
    return 0 if result.get("ok") else 1


def _md_escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def cmd_smoke(args: argparse.Namespace) -> int:
    ids = [item.strip() for item in args.only.split(",")] if args.only else list(ENGINES)
    rows: list[dict] = []
    for engine_id in ids:
        spec = get(engine_id)
        image = ROOT / spec.default_sample
        print(f"\n=== {engine_id} ===")
        if not image.exists():
            print(f"  跳过：默认样本不存在 {spec.default_sample}")
            rows.append({"engine": engine_id, "ok": False, "error": f"样本不存在: {spec.default_sample}"})
            continue
        result = run_engine(spec, image, timeout_s=args.timeout)
        print("  " + _summary(result))
        rows.append(
            {
                "engine": engine_id,
                "title": spec.display_name,
                "kind": spec.kind,
                "image": spec.default_sample,
                "ok": bool(result.get("ok")),
                "model": result.get("model", ""),
                "elapsed_ms": result.get("elapsed_ms"),
                "timings": result.get("timings") or {},
                "output": (result.get("text") if spec.kind == "text" else result.get("latex")) or "",
                "error": result.get("error", ""),
            }
        )
        if result.get("ok") and args.json:
            pass

    ok_count = sum(1 for row in rows if row["ok"])
    print(f"\n冒烟结果: {ok_count}/{len(rows)} 通过")

    report_path = Path(args.report) if args.report else OUTPUTS_DIR / "smoke_report.md"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# OCR 引擎冒烟测试报告",
        "",
        f"- 生成时间: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 平台: Windows / CPU（无 GPU）",
        f"- 结果: **{ok_count}/{len(rows)} 通过**",
        "",
        "| 引擎 | 类型 | 模型 | 耗时(ms) | 状态 | 输出（截断 120 字） |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        status = "PASS" if row["ok"] else "FAIL"
        shown = row.get("output") or row.get("error") or ""
        lines.append(
            f"| `{row['engine']}` | {row.get('kind', '')} | {_md_escape(str(row.get('model', '')))} | "
            f"{row.get('elapsed_ms', '')} | {status} | {_md_escape(str(shown))[:120]} |"
        )
    lines.append("")
    report_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"报告: {report_path}")

    if args.json:
        json_path = OUTPUTS_DIR / "smoke_result.json"
        json_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"结构化结果: {json_path}")
    return 0 if ok_count == len(rows) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ocr.py", description="多引擎 OCR 统一命令行")
    parser.add_argument("--version", action="version", version=f"ocr_hub {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="列出已部署引擎")
    p_list.set_defaults(func=cmd_list)

    p_doctor = sub.add_parser("doctor", help="检查环境与模型产物")
    p_doctor.add_argument("--engine", default="", help="只检查指定引擎")
    p_doctor.set_defaults(func=cmd_doctor)

    p_run = sub.add_parser("run", help="运行单个引擎")
    p_run.add_argument("engine", help="引擎 ID（见 list 输出）")
    p_run.add_argument("--image", default="", help="输入图片路径（默认用引擎自带样本）")
    p_run.add_argument("--json", default="", help="把结构化结果写入指定 JSON 文件")
    p_run.add_argument("--timeout", type=float, default=1800.0, help="子进程超时秒数")
    p_run.set_defaults(func=cmd_run)

    p_smoke = sub.add_parser("smoke", help="全量冒烟测试并生成报告")
    p_smoke.add_argument("--only", default="", help="只跑指定引擎，逗号分隔")
    p_smoke.add_argument("--report", default="", help="markdown 报告输出路径")
    p_smoke.add_argument("--json", action="store_true", help="额外输出结构化结果")
    p_smoke.add_argument("--timeout", type=float, default=1800.0, help="单引擎子进程超时秒数")
    p_smoke.set_defaults(func=cmd_smoke)
    return parser


def main(argv: list[str] | None = None) -> int:
    _enable_utf8()
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
