"""Formula crops, their Markdown anchors and offline inference."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import pymupdf

from formatdesk.tasks import JobError


MANIFEST = "formulas.json"


def fingerprint(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class Inference:
    def __init__(self, tools, model_name, scratch):
        python, model_root = tools
        if not python or not model_root or not python.is_file():
            raise JobError("请在工具设置中指定 Paddle Python 和本地公式模型目录。", "dependency")
        model = model_root / model_name
        files = [model / ("inference." + ext) for ext in ("json", "yml", "pdiparams")]
        if not all(p.is_file() for p in files):
            raise JobError(f"缺少本地模型 {model_name}，请检查公式模型目录。", "dependency")
        self.identity = [model_name, *(fingerprint(p) for p in files)]
        helper = (Path(sys._MEIPASS) / "formula_engine.py" if getattr(sys, "frozen", False)
                  else Path(__file__).with_name("formula_engine.py"))
        self.temp = TemporaryDirectory(dir=scratch)
        self.scratch = Path(self.temp.name)
        self.log = (self.scratch / "paddle.log").open("w+b")
        self.proc = subprocess.Popen([str(python), "-I", "-B", "-S", str(helper), str(model), str(self.scratch)],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log,
                                     creationflags=subprocess.CREATE_NO_WINDOW)

    def predict(self, path):
        try:
            self.proc.stdin.write((json.dumps(str(path)) + "\n").encode("ascii"))
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
        except BrokenPipeError:
            line = b""
        if not line:
            self.log.seek(0)
            detail = self.log.read().decode("utf8", "replace").strip().splitlines()
            raise JobError("本地 Paddle 推理停止：" + (detail[-1] if detail else "未收到结果。"), "engine")
        return json.loads(line)

    def __enter__(self):
        line = self.proc.stdout.readline()
        if not line:
            self.log.seek(0)
            errors = self.log.read().decode("utf8", "replace").splitlines()
            self.__exit__(None, None, None)
            raise JobError("Paddle 组件启动失败：" + (errors[-1] if errors else "未收到就绪消息"), "dependency")
        self.identity.extend(json.loads(line))
        return self

    def __exit__(self, *exc):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.proc.stdout.close()
        self.log.close()
        self.temp.cleanup()


def anchor_block(item):
    return f"<!-- {item['anchor']} -->\n\n![公式 {item['id']}]({item['image']})"


def locate(engine, page, png, root, number):
    import cv2
    import numpy as np

    frame = engine.scratch / "page.png"
    frame.write_bytes(png)
    layout = engine.predict(frame)
    pixels = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    h, w = pixels.shape[:2]
    lines = [pymupdf.Rect(b["coordinate"]) for b in layout if b["label"] == "text"]
    items = []
    for b in sorted(layout, key=lambda b: (b["coordinate"][1], b["coordinate"][0])):
        if b["label"] != "formula":
            continue
        rect = pymupdf.Rect(b["coordinate"])
        if rect.is_empty or any(rect in paragraph for paragraph in lines):
            continue
        x0, y0, x1, y1 = rect
        rect = pymupdf.Rect(max(0, x0-4), max(0, y0-4), min(w, x1+4), min(h, y1+4))
        pdf_box = rect * (pymupdf.Rect(0, 0, w, h).torect(page.rect))
        key = f"p{number:04d}-f{len(items)+1:02d}"
        image = f"formulas/page-{number}-crop-{len(items)+1}.png"
        path = root / image
        path.parent.mkdir(exist_ok=True)
        page.get_pixmap(dpi=220, clip=pdf_box, alpha=False).save(path)
        items.append(dict(id=key, anchor="formula "+key, page=number, image=image, sha256=fingerprint(path),
                          bbox=list(pdf_box), pixel_box=list(rect), dimensions=[w, h]))
        pixels[int(rect.y0):int(rect.y1+1), int(rect.x0):int(rect.x1+1)] = 255
    return items, cv2.imencode(".png", pixels)[1].tobytes() if items else png


def merge_lines(recognized, items):
    texts = list(recognized.txts or ())
    shapes = recognized.boxes if texts else []
    rows = [pymupdf.Rect(min(p[0] for p in pts), min(p[1] for p in pts),
                         max(p[0] for p in pts), max(p[1] for p in pts)) for pts in shapes]
    if items:
        width = items[0]["dimensions"][0]
        middle = width / 2
        body = [r for r in rows if r.width > width * .23]
        left = [r for r in body if r.x1 < middle]
        right = [r for r in body if r.x0 > middle]
        if len(left) >= 2 and len(right) >= 2 and len(body) == len(left) + len(right):
            # A clear gutter between overlapping paragraph columns defines reading order.
            if max(r.y1 for r in left) > min(r.y0 for r in right) and max(r.y1 for r in right) > min(r.y0 for r in left):
                order = sorted(range(len(rows)), key=lambda i: ((rows[i].x0+rows[i].x1)/2 > middle, rows[i].y0))
                texts = [texts[i] for i in order]
                rows = [rows[i] for i in order]
    insertions = {}
    for item in items:
        box = pymupdf.Rect(item["pixel_box"])
        candidates = [i for i, row in enumerate(rows)
                      if row.y1 <= box.y0 and min(row.x1, box.x1) > max(row.x0, box.x0)]
        following = [i for i, row in enumerate(rows)
                     if row.y0 >= box.y1 and min(row.x1, box.x1) > max(row.x0, box.x0)]
        index = (min(following, key=lambda i: rows[i].y0) if following else
                 max(candidates, key=lambda i: rows[i].y1)+1 if candidates else len(rows))
        # An equation number on the same baseline belongs immediately after the crop.
        numbers = [i for i,row in enumerate(rows) if box.y0 <= (row.y0+row.y1)/2 <= box.y1
                   and row.x0 >= box.x1 and texts[i].strip().startswith(("(", "（"))]
        if numbers:
            index = min(numbers, key=lambda i: rows[i].x0)
        insertions.setdefault(index, []).append(item)
    items[:] = [item for index in sorted(insertions) for item in insertions[index]]
    for ordinal, item in enumerate(items, 1):
        item["id"] = f"p{item['page']:04d}-f{ordinal:02d}"
        item["anchor"] = "formula " + item["id"]
    pieces = []
    for i in range(len(texts)+1):
        pieces.extend(anchor_block(item) for item in insertions.get(i, []))
        pieces.extend(texts[i:i+1])
    return "\n".join(pieces)


def read_image_edition(md):
    """Read the on-disk handoff before trusting any relative path or anchor."""
    root = md.parent
    try:
        data = json.loads((root / MANIFEST).read_text("utf8"))
        if (not isinstance(data, dict) or data.get("version") != 1 or data.get("md") != md.name
                or data.get("md_sha256") != fingerprint(md) or not isinstance(data.get("items"), list)):
            raise ValueError("含图版正文或清单已变更")
        body = md.read_text("utf8")
        ids = set()
        for item in data["items"]:
            key = item["id"]
            if (not re.fullmatch(r"p\d{4,}-f\d{2,}", key) or key in ids
                    or item["anchor"] != "formula "+key or type(item["page"]) is not int
                    or not re.fullmatch(r"formulas/page-\d+-crop-\d+\.png", item["image"])):
                raise ValueError("公式编号或图片路径无效")
            ids.add(key)
            path = (root / item["image"]).resolve(strict=True)
            if (not path.is_relative_to(root.resolve()) or fingerprint(path) != item["sha256"]
                    or body.count(f"<!-- {item['anchor']} -->") != 1 or body.count(anchor_block(item)) != 1):
                raise ValueError(f"第 {item['page']} 页裁图或锚点与含图版不符")
        if len(re.findall(r"(?m)^<!-- formula p\d+-f\d+ -->$", body)) != len(ids):
            raise ValueError("正文中存在未登记的公式")
    except (ValueError, OSError, TypeError, KeyError) as exc:
        raise JobError(f"无法继续公式识别，请选择原含图版：{exc}", "input") from exc
    return data, body


def convert_image_edition(md, target, tools, cache_root, emit):
    data, body = read_image_edition(md)
    # Only copy assets created for and referenced by this image edition.
    refs = set(re.findall(r"!\[[^\n\]]*\]\(((?:images|formulas)/[^)\n]+)\)", body))
    from urllib.parse import unquote
    for ref in refs:
        rel = Path(unquote(ref))
        src = (md.parent / rel).resolve()
        dst = (target.parent / rel).resolve()
        if not src.is_relative_to(md.parent.resolve()) or not dst.is_relative_to(target.parent.resolve()) or not src.is_file():
            raise JobError(f"图片引用无效：{ref}", "input")
        dst.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(src, dst)
    records, warnings = [], []
    if data["items"]:
        with Inference(tools, "PP-FormulaNet_plus-M", target.parent.parent) as engine:
            identity = json.dumps(["formula-cache-1", engine.identity,
                                   fingerprint(Path(engine.proc.args[4])),
                                   str(tools[0].resolve()), str(tools[1].resolve())])
            cache = cache_root / ".formatdesk-formula-cache" / hashlib.sha256(identity.encode()).hexdigest()
            cache.mkdir(exist_ok=True, parents=True)
            for i, item in enumerate(data["items"], 1):
                file = cache / (item["sha256"] + ".json")
                emit(f"识别公式 {i}/{len(data['items'])} · 第 {item['page']} 页", (i-1)*100//len(data["items"]))
                reused = file.is_file()
                if reused:
                    result = json.loads(file.read_text("utf8"))
                else:
                    result = engine.predict(target.parent / item["image"])
                    temp = file.with_suffix(f".{os.getpid()}.tmp")
                    temp.write_text(json.dumps(result), "utf8")
                    os.replace(temp, file)
                latex = result["latex"]
                reason = result["reason"]
                if (not reason and (re.search(r"\\(?:begin\{(?:[pbvBV]?matrix|array|aligned)|atop\b)", latex)
                                    or latex.count(r"\frac") > 1)):
                    reason = "复合公式待对照裁图"
                if not reason and (not latex or "$" in latex or latex.count("{") != latex.count("}")):
                    reason = "公式结构待复核"
                if reason:
                    warnings.append(f"第 {item['page']} 页 {item['id']}：{reason}")
                else:
                    body = body.replace(anchor_block(item), f"<!-- {item['anchor']} -->\n\n$$\n{latex}\n$$")
                records.append(dict(id=item["id"], page=item["page"], bbox=item["bbox"], image=item["image"],
                                    sha256=item["sha256"], latex=latex, reused=reused, reason=reason))
            data["recognizer"] = engine.identity
    target.write_text(body, encoding="utf8", newline="\n")
    data.update(records=records, final_sha256=fingerprint(target))
    (target.parent / "formula-results.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf8")
    return tuple(warnings)
