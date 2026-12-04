"""把 PDF 的指定页渲染为 PNG（在 envs/tools 环境运行，依赖 pypdfium2）。

用法示例：
    envs\\tools\\Scripts\\python.exe scripts\\render_pdf_pages.py \
        --pdf 实用射频测试和测量.pdf --pages 15-25 --dpi 180 --out outputs/pages

页号从 1 开始，支持 "15-25" 与 "3,5,7-9" 两种写法。
输出文件名固定为 page-0015.png，方便与 OCR 结果一一对应。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def parse_pages(spec: str, total_pages: int) -> list[int]:
    """解析 "15-25" / "3,5,7-9" 形式的页码范围，返回升序去重的 1 基页号。"""
    pages: set[int] = set()
    for chunk in spec.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "-" in chunk:
            first, _, last = chunk.partition("-")
            start, end = int(first), int(last)
        else:
            start = end = int(chunk)
        if start < 1 or end > total_pages or start > end:
            raise SystemExit(f"页码范围非法: {chunk}（PDF 共 {total_pages} 页）")
        pages.update(range(start, end + 1))
    if not pages:
        raise SystemExit(f"未解析出任何页码: {spec!r}")
    return sorted(pages)


def main() -> int:
    parser = argparse.ArgumentParser(description="Render PDF pages to PNG with pypdfium2")
    parser.add_argument("--pdf", required=True, help="PDF 路径")
    parser.add_argument("--pages", default="1", help='页码范围，如 "15-25" 或 "3,5,7-9"')
    parser.add_argument("--dpi", type=int, default=180, help="渲染分辨率（默认 180 DPI）")
    parser.add_argument("--out", required=True, help="输出目录")
    args = parser.parse_args()

    try:
        import pypdfium2 as pdfium
    except ImportError:  # pragma: no cover - 环境问题
        print("缺少 pypdfium2，请在 envs/tools 环境运行", file=sys.stderr)
        return 2

    pdf_path = Path(args.pdf)
    if not pdf_path.is_file():
        print(f"PDF 不存在: {pdf_path}", file=sys.stderr)
        return 2

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    scale = args.dpi / 72.0

    doc = pdfium.PdfDocument(str(pdf_path))
    pages = parse_pages(args.pages, len(doc))
    rendered = []
    for page_no in pages:
        page = doc[page_no - 1]
        image = page.render(scale=scale).to_pil().convert("RGB")
        target = out_dir / f"page-{page_no:04d}.png"
        image.save(target)
        rendered.append({"page": page_no, "path": str(target), "size": list(image.size)})

    print(json.dumps({"pdf": str(pdf_path), "dpi": args.dpi, "pages": rendered}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
