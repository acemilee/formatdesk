"""Behavioral checks for the two published R4 Markdown formats."""
import hashlib
import json
import os
import re
import time
from pathlib import Path

import pymupdf
import pytest

from formatdesk import formulas
from formatdesk.pdf_markdown import pdf_to_markdown, default_model_dir


ROOT = Path(__file__).resolve().parents[1]
BOOK = ROOT / "验证" / "实用射频测试和测量.pdf"


def make_columns(path):
    from PIL import Image, ImageDraw, ImageFont
    import io
    font = ImageFont.truetype("C:/Windows/Fonts/times.ttf", 33)
    im = Image.new("RGB", (1200, 1000), "white")
    draw = ImageDraw.Draw(im)
    for left, title, sub in [(45, "Left", "1"), (645, "Right", "2")]:
        for i, y in enumerate([140, 190, 240, 550, 600, 650]):
            draw.text((left, y), f"{title} paragraph {i+1} for the reader.", font=font, fill="black")
        draw.text((left+85, 385), "F =", font=font, fill="black")
        draw.text((left+160, 355), "a + b", font=font, fill="black")
        draw.line((left+155, 397, left+247, 397), fill="black", width=2)
        draw.text((left+165, 399), "c + "+sub, font=font, fill="black")
        draw.text((left+410, 385), "("+sub+")", font=font, fill="black")
    with pymupdf.open() as doc:
        page = doc.new_page(width=600,height=500)
        buf=io.BytesIO()
        im.save(buf,format="PNG")
        page.insert_image(page.rect,stream=buf.getvalue())
        # The rotation metadata restores an upright presentation from a rotated bitmap.
        second=doc.new_page(width=500,height=600)
        buf=io.BytesIO()
        im.transpose(Image.Transpose.ROTATE_90).save(buf,format="PNG")
        second.insert_image(second.rect, stream=buf.getvalue())
        second.set_rotation(90)
        doc.new_page()
        doc.save(path)


def test_layout_real_two_columns_rotation_and_blank(tmp_path):
    source=tmp_path/"columns.pdf"
    make_columns(source)
    result=tmp_path/"book"
    result.mkdir()
    target=result/"columns.md"
    pdf_to_markdown(source,target,default_model_dir(),lambda *_: None,
                    formula_tools=(Path("F:/python313/python.exe"), ROOT/"build/v012-models"))
    items=json.loads((result/formulas.MANIFEST).read_text("utf8"))["items"]
    assert [i["page"] for i in items]==[1,1,2,2]
    md=target.read_text("utf8")
    assert "<!-- page 3 blank -->" in md
    for a,b in (items[:2],items[2:]):
        body=md.split(f"<!-- page {a['page']} ocr -->")[1].split("<!-- page ")[0]
        assert body.index("Left paragraph 1")<body.index(a["anchor"])<body.index("Left paragraph 6")
        assert body.index("Left paragraph 6")<body.index("Right paragraph 1")<body.index(b["anchor"])
        assert body.index(b["anchor"])<body.index("Right paragraph 6")


def test_image_markdown_first_pass_places_formula_between_paragraphs(tmp_path):
    with pymupdf.open(BOOK) as doc, pymupdf.open() as one:
        one.insert_pdf(doc, from_page=24, to_page=24)
        one.save(tmp_path / "scan.pdf")
    result = tmp_path / "result"
    result.mkdir()
    target = result / "scan.md"
    pdf_to_markdown(tmp_path / "scan.pdf", target, default_model_dir(), lambda *_: None,
                    formula_tools=(Path("F:/python313/python.exe"), ROOT / "build/v012-models"))
    md = target.read_text("utf8")
    manifest = json.loads((result / formulas.MANIFEST).read_text("utf8"))
    assert len(manifest["items"]) == 1
    item = manifest["items"][0]
    assert md.index("反比关系") < md.index(item["image"]) < md.index("由式")
    assert md.count(item["anchor"]) == 1 and item["page"] == 1
    assert hashlib.sha256((result / item["image"]).read_bytes()).hexdigest() == item["sha256"]
    assert manifest["md_sha256"] == hashlib.sha256(target.read_bytes()).hexdigest()


def test_recognize_and_resume_real_crops(tmp_path):
    from formatdesk.tasks import JobError
    from shutil import move
    tools=(Path("F:/python313/python.exe"), ROOT/"build/v012-models")
    source=tmp_path/"分式.pdf"
    make_columns(source)
    first=tmp_path/"first"
    first.mkdir()
    pdf_to_markdown(source,first/"book.md",default_model_dir(),lambda *_:None,formula_tools=tools)
    moved=Path(move(str(first),str(tmp_path/"移动后")))
    md=moved/"book.md"
    before=md.read_bytes()
    second=tmp_path/"second"
    second.mkdir()
    def stop(label, _):
        if "3/4" in label:
            raise InterruptedError()
    with pytest.raises(InterruptedError):
        formulas.convert_image_edition(md,second/md.name,tools,tmp_path,stop)
    assert not (second/md.name).exists() and md.read_bytes()==before
    warnings=formulas.convert_image_edition(md,second/md.name,tools,tmp_path,lambda *_:None)
    res=json.loads((second/"formula-results.json").read_text("utf8"))
    assert res["records"][0]["reused"] and res["records"][1]["reused"]
    assert all(r["sha256"]==formulas.fingerprint(second/r["image"]) for r in res["records"])
    assert not warnings
    body=(second/md.name).read_text("utf8")
    assert body.count("$$")==8
    for v,r in zip(["1","2","1","2"],res["records"]):
        assert r["latex"] in body and v in r["latex"] and "frac" in r["latex"]
    md.write_text("用户的改稿","utf8")
    with pytest.raises(JobError,match="正文或清单已变更"):
        formulas.read_image_edition(md)


@pytest.mark.parametrize("damage", ["missing", "duplicate", "empty-model-dir"])
def test_resume_errors_keep_image_edition(tmp_path, damage):
    from formatdesk.tasks import JobError
    first=tmp_path/"first"
    first.mkdir()
    target=first/"scan.md"
    f=first/"formulas/page-1-crop-1.png"
    f.parent.mkdir()
    f.write_bytes(b"sample")
    item=dict(id="p0001-f01",anchor="formula p0001-f01",page=1,image="formulas/"+f.name,
              sha256=formulas.fingerprint(f),bbox=[0,0,20,10])
    block=formulas.anchor_block(item)
    target.write_text(block*(2 if damage=="duplicate" else 1),"utf8")
    data=dict(version=1,md=target.name,md_sha256=formulas.fingerprint(target),items=[item])
    (first/formulas.MANIFEST).write_text(json.dumps(data),"utf8")
    if damage=="missing":
        f.unlink()
    dest=tmp_path/"stage"
    dest.mkdir()
    with pytest.raises(JobError,match="含图版|缺少本地模型"):
        formulas.convert_image_edition(target,dest/target.name,(Path("F:/python313/python.exe"),tmp_path),
                                      tmp_path,lambda *_:None)
    assert not (dest/target.name).exists() and formulas.fingerprint(target)==data["md_sha256"]


def test_recognize_changed_subscript_from_pixels(tmp_path):
    from PIL import Image, ImageDraw, ImageFont
    tools=(Path("F:/python313/python.exe"),ROOT/"build/v012-models")
    with formulas.Inference(tools,"PP-FormulaNet_plus-M",tmp_path) as model:
        for digit in ("1","2"):
            im=Image.new("RGB",(216,64),"white")
            draw=ImageDraw.Draw(im)
            font=ImageFont.truetype("C:/Windows/Fonts/timesi.ttf",38)
            draw.text((8,6),"Z",font=font,fill="black")
            draw.text((32,34),digit,font=ImageFont.truetype("C:/Windows/Fonts/times.ttf",21),fill="black")
            draw.text((52,6),"= a + b",font=font,fill="black")
            image=tmp_path/f"variant-{digit}.png"
            im.save(image)
            result=model.predict(image)
            # An extra empty nucleus lowers the digit a second time, but it is still a
            # subscript of Z. Require the actual index and all surrounding operators.
            latex=re.sub(r"_\{_\{?(\d)\}?\}",r"_{\1}",result["latex"])
            compact=re.sub(r"\\(?:mathrm|mathbf|mathit)|[{}\s~]","",latex)
            assert compact=="Z_"+digit+"=a+b",result


@pytest.mark.parametrize("answer", [
    {"latex":"","reason":"未返回公式"},
    {"latex":r"\frac{1}{","reason":"数学表达式无法解析"},
    {"latex":r"\begin{matrix}a&b\\c&d\end{matrix}","reason":""},
])
def test_recognize_uncertain_keeps_image_and_warning(tmp_path,monkeypatch,answer):
    # Isolate the external predictor; exercise actual validation, cache and Markdown writer.
    root=tmp_path/"first"
    (root/"formulas").mkdir(parents=True)
    img=root/"formulas/page-1-crop-1.png"
    from PIL import Image
    Image.new("RGB",(16,16),"white").save(img)
    item=dict(page=1,id="p0001-f01",anchor="formula p0001-f01",image="formulas/"+img.name,
              sha256=formulas.fingerprint(img),bbox=[1,2,3,4])
    md=root/"book.md"
    md.write_text(formulas.anchor_block(item),"utf8",newline="\n")
    (root/formulas.MANIFEST).write_text(json.dumps(dict(version=1,md=md.name,md_sha256=formulas.fingerprint(md),
                                                         items=[item])),"utf8")
    class Predictor:
        def __init__(self,*_):
            from types import SimpleNamespace
            self.identity=["isolated-test"]
            self.proc=SimpleNamespace(args=[None]*4+[__file__])
        def __enter__(self): return self
        def __exit__(self,*_): pass
        def predict(self,path):
            assert formulas.fingerprint(path)==item["sha256"]
            return answer
    monkeypatch.setattr(formulas,"Inference",Predictor)
    result=tmp_path/"second"
    result.mkdir()
    warn=formulas.convert_image_edition(md,result/md.name,(tmp_path,tmp_path),tmp_path,lambda *_:None)
    assert len(warn)==1 and "第 1 页" in warn[0]
    assert (result/md.name).read_bytes()==md.read_bytes()
    assert formulas.fingerprint(result/item["image"])==item["sha256"]


def test_final_score_counts_misses_fallback_and_extra_block(tmp_path):
    from score_formula_output import evaluate, sha
    pic=tmp_path/"source.png"
    pic.write_bytes(b"scoring fixture")
    records=[]
    expected=[]
    decisions=[]
    text="<!-- page 1 ocr -->\n\n"
    for i,status in enumerate(("C","W","F","M"),1):
        key=f"p0001-f{i:02d}"
        expected.append(dict(page=1,ordinal=i,latex=f"a_{i}"))
        decisions.append(dict(original=[1,i],id=None if status=="M" else key,status=status,
                              crop_complete_in_place=status!="M",reason="fixture"))
        if status=="M": continue
        emitted="z" if status=="W" else f"a_{i}"
        payload=f"$$\n{emitted}\n$$" if status!="F" else f"![公式 {key}](source.png)"
        text+=f"<!-- formula {key} -->\n\n{payload}\n\n"
        records.append(dict(id=key,page=1,latex=emitted,reason="存疑" if status=="F" else "",
                            image=pic.name,sha256=sha(pic)))
    md=tmp_path/"book.md"
    md.write_text(text+"$$\nx+y\n$$\n\n```tex\n$$\nignored\n$$\n```\n<!--\n$$\nignored\n$$\n-->\n","utf8")
    (tmp_path/"formula-results.json").write_text(json.dumps(dict(source_sha256="src",final_sha256=sha(md),
                                                                  records=records)),"utf8")
    ref=tmp_path/"gold.json"
    ref.write_text(json.dumps(dict(rows=expected,pages=[1],source_sha256="src")),"utf8")
    v=tmp_path/"review.json"
    v.write_text(json.dumps(dict(rows=decisions,reference_sha256=sha(ref),final_sha256=sha(md))),"utf8")
    assert evaluate(md,ref,v)["marks"]==dict(N=4,C=1,W=1,F=1,M=1,U=1,D=3)


@pytest.mark.skipif(not os.getenv("FORMATDESK_QA_EXE") or not os.getenv("FORMATDESK_FORMULA_BOOK"),
                    reason="requires packaged EXE, local book and optional component")
def test_final_book(tmp_path):
    from acceptance import launch
    exe=Path(os.environ["FORMATDESK_QA_EXE"])
    pdf=Path(os.environ["FORMATDESK_FORMULA_BOOK"])
    output=tmp_path/"output"
    output.mkdir()
    spec={"output":str(output), "tools":{"paddle_python":"F:/python313/python.exe"}}
    edition=None
    receipt={"exe":formulas.fingerprint(exe),"pdf":formulas.fingerprint(pdf),"stages":[]}
    for stage in ("crops","latex"):
        source=pdf if edition is None else edition
        file={"source":str(source),("formula_images" if edition is None else "formula_edition"): True}
        start=time.monotonic()
        rows,_=launch(exe,spec|{"files":[file]},tmp_path,name=stage,timeout=4800)
        assert len(rows)==1 and rows[0]["status"] in ("已完成","完成，有警告"), rows
        edition=Path(rows[0]["result"])
        md=edition.read_text("utf8")
        receipt["stages"].append(dict(path=str(edition),hash=formulas.fingerprint(edition),seconds=time.monotonic()-start))
        (tmp_path/"final-book.json").write_text(json.dumps(receipt,indent=2,ensure_ascii=False),"utf8")
        assert list(map(int,re.findall(r"(?m)^<!-- page (\d+) (?:ocr|native|blank) -->$",md)))==list(range(1,245))
    records=json.loads((edition.parent/"formula-results.json").read_text("utf8"))["records"]
    assert records
    for r in records:
        assert formulas.fingerprint(edition.parent/r["image"])==r["sha256"]
        if not r["reason"]:
            assert f"<!-- formula {r['id']} -->\n\n$$\n{r['latex']}\n$$" in md
