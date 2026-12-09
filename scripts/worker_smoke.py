"""冻结 exe 的 worker 烟测：构造 stage 目录、request.json 与 start 文件并执行。

用法：
    python scripts/worker_smoke.py --exe F:\\formatdesk\\FormatDesk.exe \
        --pdf 验证\\实用射频测试和测量.pdf --page 25 --out output/frozen-round50-p25

生成的 stage 目录下包含 work/（request、中间文件）、result/、转换产物与 worker.log。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", required=True)
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--page", type=int, required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--mode", default="精修")
    parser.add_argument("--format", default="md")
    parser.add_argument(
        "--model-dir",
        default="",
        help="OCR 模型目录；缺省时自动找 exe 旁的 _internal/rapidocr/models",
    )
    args = parser.parse_args()

    model_dir = args.model_dir or os.environ.get("FORMATDESK_OCR_MODEL_DIR", "")
    if not model_dir:
        bundled = Path(args.exe).resolve().parent / "_internal" / "rapidocr" / "models"
        if bundled.is_dir():
            model_dir = str(bundled)

    mode = {
        "refine": "精修",
        "fast": "速读",
        "精修": "精修",
        "速读": "速读",
    }.get(args.mode, args.mode)

    stage = Path(args.out).resolve()
    if stage.exists():
        import shutil
        shutil.rmtree(stage)
    work = stage / "work"
    work.mkdir(parents=True)
    (stage / "result").mkdir()

    pdf = Path(args.pdf).resolve()
    workspace = os.environ.get(
        "FORMATDESK_OCR_WORKSPACE",
        str(Path(os.environ["LOCALAPPDATA"]) / "FormatDesk" / "ocr-support"),
    )
    request = {
        "source": str(pdf),
        "route": "R4",
        "toc": False,
        "page_size": "A4",
        "page_range": [[args.page, args.page]],
        "ocr_mode": mode,
        "tools": {
            "pandoc": "",
            "xelatex": "",
            "edge": "",
            "ocr_model_dir": model_dir,
            "ocr_workspace": workspace,
        },
    }
    (stage / "request.json").write_text(
        json.dumps(request, ensure_ascii=False), encoding="utf-8"
    )
    (stage / "start").write_text("", encoding="utf-8")

    started = time.time()
    proc = subprocess.run(  # noqa: S603 - local smoke test
        [args.exe, "--worker", str(stage)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=900,
    )
    elapsed = time.time() - started
    (stage / "worker.log").write_text(
        proc.stdout + "\n--- stderr ---\n" + proc.stderr, encoding="utf-8"
    )

    print(f"exit={proc.returncode} elapsed={elapsed:.1f}s")
    result_file = stage / "result.json"
    if result_file.exists():
        print(result_file.read_text(encoding="utf-8")[:500])
    for md in stage.rglob("*.md"):
        print(f"{md.relative_to(stage)}  {md.stat().st_size}B")
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
