"""Score a published image-to-LaTeX edition using visually adjudicated matches."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def scoring_text(text):
    from markdown_it import MarkdownIt
    lines=text.splitlines(keepends=True)
    for token in MarkdownIt().parse(text):
        if token.type in ("fence","code_block") and token.map:
            for i in range(*token.map):
                lines[i]="\n" if lines[i].endswith("\n") else ""
    def comment(m):
        if re.fullmatch(r"<!-- (?:page \d+ (?:ocr|native|blank)|formula p\d+-f\d+) -->",m[0]):
            return m[0]
        return "\n"*m[0].count("\n")
    return re.sub(r"<!--.*?-->",comment,"".join(lines),flags=re.S)


def evaluate(md, reference, verdict):
    text = scoring_text(md.read_text("utf8"))
    truth = json.loads(reference.read_text("utf8"))
    review = json.loads(verdict.read_text("utf8"))
    report = json.loads((md.parent/"formula-results.json").read_text("utf8"))
    assert report["final_sha256"] == sha(md) == review["final_sha256"]
    assert sha(reference) == review["reference_sha256"]
    assert truth["source_sha256"] == report["source_sha256"]
    page_blocks = re.split(r"(?m)^<!-- page (\d+) (?:ocr|native|blank) -->$",text)
    pages = {int(page_blocks[i]):page_blocks[i+1] for i in range(1,len(page_blocks),2)}
    outputs = {r["id"]:r for r in report["records"] if r["page"] in truth["pages"]}
    used = set()
    rows = []
    counts = Counter()
    assert len(truth["rows"]) == len(review["rows"])
    for gt, decision in zip(truth["rows"], review["rows"]):
        key = decision.get("id")
        status = decision["status"]
        assert status in {"C","W","F","M"}
        assert [gt["page"],gt["ordinal"]] == decision["original"]
        row = dict(gt, expected_latex=gt["latex"], decision=status, reason=decision["reason"],
                   matched=key, crop_complete_in_place=decision["crop_complete_in_place"])
        row["latex"] = None
        if key:
            assert key not in used
            used.add(key)
            result = outputs[key]
            page = pages[result["page"]]
            assert result["page"]==gt["page"] or status=="W"
            anchor = f"<!-- formula {key} -->"
            assert page.count(anchor)==1 and sha(md.parent/result["image"])==result["sha256"]
            fragment = page.split(anchor,1)[1].lstrip()
            block = re.match(r"\$\$\n(.*?)\n\$\$(?:\n|$)",fragment,re.S)
            if block:
                assert status in {"C","W"} and block[1]==result["latex"]
            else:
                assert status in {"M","F"} and fragment.startswith(f"![公式 {key}]({result['image']})")
            row.update(line=text[:text.index(anchor)].count("\n")+1,latex=block[1] if block else None,
                       image=result["image"],crop_sha256=result["sha256"])
        else:
            assert status=="M" and not decision["crop_complete_in_place"]
        counts[status]+=1
        rows.append(row)
    assert all(k in pages for k in truth["pages"])
    extras=[]
    for n in truth["pages"]:
        # Published converter emits block delimiters on their own lines.
        total=len(re.findall(r"(?ms)^\$\$\n.*?\n\$\$$",pages[n]))
        matched=sum(1 for r in rows if r["matched"] and outputs[r["matched"]]["page"]==n and r["decision"] in {"W","C"})
        assert total>=matched
        counts["U"]+=total-matched
    for key,result in outputs.items():
        if key not in used:
            extras.append(dict(id=key,page=result["page"],latex=result["latex"],retained_image=bool(result["reason"])))
    n=len(rows)
    counts["D"]=sum(r["crop_complete_in_place"] for r in rows)
    counts["N"]=n
    return dict(reference_sha256=sha(reference),final_sha256=sha(md),marks={k:counts[k] for k in "NCWFMUD"},
                pages=truth["pages"],rows=rows,extras=extras)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("markdown","reference","verdict","output"):
        p.add_argument(arg,type=Path)
    a=p.parse_args()
    result=evaluate(a.markdown,a.reference,a.verdict)
    a.output.write_text(json.dumps(result,indent=2,ensure_ascii=False),"utf8")
    print(result["marks"])
