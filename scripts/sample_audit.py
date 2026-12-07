#!/usr/bin/env python3
"""随机抽样精修复核：抽页 → 精修 → 生成“原页渲染 + MD”对照材料。

用途：不依赖用户手测，主动发现 PDF→Markdown 的公式/表格/图文问题。
流程：随机（或指定）抽 N 页 → 调用 OCR 工作区 ``scripts/pdf_page_m1.py``
逐页精修 → 在输出目录生成 ``page-XXXX.png`` 渲染与 ``page-XXXX.md``，
并写 ``index.json`` 供逐页人工/视觉核对原 PDF。

示例（本机）：
    python scripts/sample_audit.py --pdf 验证/实用射频测试和测量.pdf \
        --count 6 --seed 20261207 --out output/sample-20261207

环境变量默认值已按本机 OCR 工作区设置，可用参数覆盖：
    FORMATDESK_OCR_WORKSPACE 或 --workspace <dir>
"""
from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path


def default_workspace() -> Path:
    """与 FormatDesk 的 find_ocr_workspace 保持同样的候选顺序。"""
    candidates = [
        os.environ.get("FORMATDESK_OCR_WORKSPACE"),
        os.environ.get("FORMATDESK_OCR_SUPPORT"),
        os.environ.get("LOCALAPPDATA") and str(Path(os.environ["LOCALAPPDATA"]) / "FormatDesk" / "ocr-support"),
        os.environ.get("LOCALAPPDATA") and str(Path(os.environ["LOCALAPPDATA"]) / "FormatDesk" / "OCR_test"),
        str(Path.cwd() / "ocr-support"),
    ]
    for candidate in candidates:
        if not candidate:
            continue
        workspace = Path(candidate)
        if (workspace / "scripts" / "pdf_page_m1.py").is_file():
            return workspace
    raise SystemExit("找不到 OCR 工作区：请用 --workspace 指定（需含 scripts/pdf_page_m1.py）")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pdf", required=True, help="被抽样的 PDF 路径")
    parser.add_argument("--count", type=int, default=6, help="抽样页数（默认 6）")
    parser.add_argument("--seed", type=int, default=20261207, help="随机种子（同种子可复现）")
    parser.add_argument("--pages", default="", help="显式页号（1-based，逗号分隔），给出时忽略 count/seed")
    parser.add_argument("--out", required=True, help="输出目录")
    parser.add_argument("--workspace", default="", help="OCR 工作区（默认自动查找）")
    parser.add_argument("--dpi", type=int, default=180)
    parser.add_argument("--formula-engine", default="ppformulanet-plus-m")
    parser.add_argument("--sr", default="espcn_x3")
    parser.add_argument("--force", action="store_true", default=True, help="忽略缓存（默认开）")
    args = parser.parse_args()

    pdf = Path(args.pdf).resolve()
    if not pdf.is_file():
        raise SystemExit(f"PDF 不存在：{pdf}")
    workspace = Path(args.workspace).resolve() if args.workspace else default_workspace()
    python = workspace / "envs" / "paddle" / "Scripts" / "python.exe"
    script = workspace / "scripts" / "pdf_page_m1.py"
    if not python.is_file() or not script.is_file():
        raise SystemExit(f"工作区缺少 paddle python 或 pdf_page_m1.py：{workspace}")

    sys.path.insert(0, str(pdf.parent))
    import fitz  # PyMuPDF

    with fitz.open(pdf) as document:
        total = document.page_count
    if args.pages:
        pages = [int(value) for value in args.pages.replace("，", ",").split(",") if value.strip()]
    else:
        count = max(1, min(args.count, total))
        pages = sorted(random.Random(args.seed).sample(range(1, total + 1), count))

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env["PYTHONPATH"] = str(workspace / "src")
    env["PADDLE_PDX_CACHE_HOME"] = str(workspace / "models" / "paddlex")
    env["PADDLE_PDX_MODEL_SOURCE"] = "bos"
    env["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"

    index = []
    for page in pages:
        page_dir = out_dir / f"p{page:04d}"
        page_dir.mkdir(parents=True, exist_ok=True)
        started = time.perf_counter()
        command = [
            str(python),
            str(script),
            "--pdf", str(pdf),
            "--page", str(page),
            "--dpi", str(args.dpi),
            "--formula-engine", args.formula_engine,
            "--sr", args.sr,
            "--out", str(page_dir),
            "--pages-dir", str(page_dir / "pages"),
        ]
        if args.force:
            command.append("--force")
        result = subprocess.run(
            command,
            cwd=str(workspace),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        seconds = round(time.perf_counter() - started, 1)
        md = next(page_dir.glob("*.md"), None)
        png = page_dir / "pages" / f"page-{page:04d}.png"
        index.append(
            {
                "page": page,
                "exit": result.returncode,
                "seconds": seconds,
                "md": str(md) if md else "",
                "png": str(png) if png.is_file() else "",
                "stderr_tail": (result.stderr or "").strip().splitlines()[-3:],
            }
        )
        print(f"[sample] page {page}: exit={result.returncode} {seconds}s -> {md}", flush=True)

    (out_dir / "index.json").write_text(
        json.dumps({"pdf": str(pdf), "seed": args.seed, "pages": pages, "items": index}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"[sample] 完成：{out_dir / 'index.json'}")
    return 0 if all(item["exit"] == 0 for item in index) else 1


if __name__ == "__main__":
    raise SystemExit(main())
