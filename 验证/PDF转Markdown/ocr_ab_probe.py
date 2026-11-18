"""One-off same-pixel PP-OCRv6 comparison without model downloads."""
import argparse
import json
import os
from pathlib import Path
import re
import socket
import statistics
import sys
import time
import unicodedata

P = argparse.ArgumentParser()
P.add_argument("engine", choices=("paddle-default", "paddle", "rapid"))
args = P.parse_args()
HERE = Path(__file__).resolve().parent
TARGET = HERE / "run-ocr-ab"
TARGET.mkdir(exist_ok=True)
out = TARGET / (args.engine + ".json")
assert not out.exists(), out
os.environ.update({
    "PADDLE_PDX_CACHE_HOME": str(TARGET / "paddlex-cache"),
    "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK": "True",
    "HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1",
    "MODELSCOPE_CACHE": str(TARGET / "modelscope-cache"),
    "XDG_CACHE_HOME": str(TARGET / "local-cache"),
    "TEMP": str(TARGET), "TMP": str(TARGET), "TMPDIR": str(TARGET),
    "OMP_NUM_THREADS": "4", "MKL_NUM_THREADS": "4",
    "OPENCV_LOG_LEVEL": "ERROR",
})
sys.path += [r"F:\python313\Lib\site-packages",
             str(Path(os.environ["APPDATA"]) / "Python" / "Python313" / "site-packages")]
attempts = []
def no_network(*a, **kw):
    attempts.append(1)
    raise RuntimeError("This OCR probe is local-only")
socket.socket.connect = socket.socket.connect_ex = socket.create_connection = socket.getaddrinfo = no_network

import cv2
import numpy as np
import pymupdf
from PIL import Image, ImageDraw, ImageFilter, ImageFont

cv2.setNumThreads(1)
paddle_models = Path(os.environ["USERPROFILE"]) / ".paddlex" / "official_models"
rapid_models = Path(r"F:\python313\Lib\site-packages\rapidocr\models")
start = time.perf_counter()
if args.engine.startswith("paddle"):
    from paddleocr import PaddleOCR
    import paddle
    det = paddle_models / "PP-OCRv6_medium_det"
    rec = paddle_models / "PP-OCRv6_medium_rec"
    for model in (det, rec):
        assert (model / "inference.pdiparams").is_file() and (model / "inference.json").is_file()
    settings = dict(device="cpu", cpu_threads=4, text_detection_model_name=det.name,
                    text_detection_model_dir=str(det), text_recognition_model_name=rec.name,
                    text_recognition_model_dir=str(rec), use_doc_orientation_classify=False,
                    use_doc_unwarping=False, use_textline_orientation=False,
                    text_rec_score_thresh=0.5)
    if args.engine == "paddle":
        settings["enable_mkldnn"] = False
    engine = PaddleOCR(**settings)
    runtime = {"paddle":paddle.__version__, "is_cuda_build":bool(paddle.device.is_compiled_with_cuda()),
               "oneDNN":settings.get("enable_mkldnn", "default")}

    def recognize(img):
        r = engine.predict(img)[0]
        return tuple(r["rec_texts"])
else:
    import onnxruntime
    from rapidocr import RapidOCR
    config = {
        "Global.log_level":"error", "Global.text_score":0.5,
        "Det.model_path":str(rapid_models / "PP-OCRv6_det_small.onnx"),
        "Rec.model_path":str(rapid_models / "PP-OCRv6_rec_small.onnx"),
        "Cls.model_path":str(rapid_models / "ch_ppocr_mobile_v2.0_cls_mobile.onnx"),
        "EngineConfig.onnxruntime.intra_op_num_threads":4,
        "EngineConfig.onnxruntime.inter_op_num_threads":1,
        "EngineConfig.onnxruntime.use_cuda":False,
    }
    assert all(Path(config[k]).is_file() for k in ("Det.model_path","Rec.model_path","Cls.model_path"))
    engine = RapidOCR(params=config)
    runtime = {"onnxruntime":onnxruntime.__version__, "is_cuda_enabled":False}

    def recognize(img):
        return tuple(engine(img, use_cls=False).txts or ())
init = time.perf_counter() - start

def from_pdf(page):
    pix = page.get_pixmap(dpi=150, alpha=False)
    return cv2.cvtColor(np.frombuffer(pix.samples, np.uint8).reshape(pix.height,pix.width,3), cv2.COLOR_RGB2BGR)

def norm(x):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC",x))

def distance(reference, observed):
    row=list(range(len(observed)+1))
    for i,a in enumerate(reference,1):
        next_row=[i]
        for j,b in enumerate(observed,1):
            next_row.append(min(row[j]+1,next_row[-1]+1,row[j-1]+(a!=b)))
        row=next_row
    return row[-1]

def timed(tag, img, known=None):
    t=time.perf_counter()
    lines=recognize(img)
    span=time.perf_counter()-t
    result={"case":tag,"size_px":[img.shape[1],img.shape[0]],"s":round(span,4),
            "lines":len(lines),"recognized_chars":sum(map(len,lines))}
    if known is not None:
        expected=norm(known)
        result.update({"reference_chars":len(expected),
                       "edit_distance":distance(expected,norm("".join(lines)))})
    print(json.dumps(result,ensure_ascii=True),flush=True)
    return result

baseline = HERE / "run-321-all-scan" / "mixed_321.pdf"
with pymupdf.open(baseline) as book:
    warm = timed("warmup",from_pdf(book[2]))
    if args.engine == "paddle-default":
        assert not attempts
        out.write_text(json.dumps({"runtime":runtime,"init_s":round(init,3),"warmup":warm},indent=2),encoding="utf-8")
        sys.exit(0)
    simple = []
    for n in (301,321):
        row=timed("scan-"+str(n), from_pdf(book[n-1]),
                  f"PROBE {n:03} \u7edf\u4e00\u683c\u5f0f\u8f6c\u6362\u5de5\u5177 PDF TO MARKDOWN")
        simple.append(row)

expected = (
    "扫描文档里应准确保留正文、数字和标点：第12章，第301页。",
    "角度校正与字符识别需要分开评估，单列正文保持原页顺序。",
    "额定电压 3.30 V，输入频率 2.4 GHz；序号 AX-0128。",
    "扉页与正文为不同版式；异体字、繁體字與少量英文同时出现。",
    "灰度背景、低对比度的小字，仍然必须辨认行首与行尾。",
    "检测到缺失内容时记录原页码，避免遗漏后误报转换完成。",
    "对照量为 0.0028 Ω，温度 31.75°C，误差不超过 0.5%。",
    "多语言样本混排：日本語の文書と中文，test case 2026。",
    "字体边缘发虚时应检查轮廓相近的字：未、末、士、土。",
    "End of OCR test. Reference marker: 321-BETA。",
)
fontfile=Path(os.environ["SystemRoot"]) / "Fonts" / "msyh.ttc"
challenge = []
for label,fontsize,ink,bg,blur,rotate in (
    ("clean",30,32,254,0,0),("small",18,56,241,0,0),
    ("faded-blur",20,148,232,0.9,0),("skewed",21,85,239,0.5,2),
):
    img=Image.new("RGB",(1240,1755),(bg,)*3)
    draw=ImageDraw.Draw(img)
    font=ImageFont.truetype(str(fontfile),fontsize)
    for i,line in enumerate(expected):
        draw.text((106,225+i*int(fontsize*1.68)),line,font=font,fill=(ink,)*3)
    if blur:
        img=img.filter(ImageFilter.GaussianBlur(blur))
    if rotate:
        img=img.rotate(rotate,resample=Image.Resampling.BICUBIC,fillcolor=(bg,)*3)
    array=cv2.cvtColor(np.array(img),cv2.COLOR_RGB2BGR)
    challenge.append(timed(label,array,"".join(expected)))

real = []
for p in sorted(Path(r"F:\MinerU\output").glob("*/*_origin.pdf")):
    if not 45 < p.stat().st_size/(1<<20) < 46:
        continue
    with pymupdf.open(p) as book:
        if len(book) != 199:
            continue
        for n in (8,45,88,135,170,195):
            assert not book[n-1].get_text().strip()
            real.append(timed(f"real-{n}",from_pdf(book[n-1])))
        break
if len(real) != 6:
    raise RuntimeError("Comparable local sample missing")
assert not attempts
stats = {"runtime":runtime, "init_s":round(init,3),"warmup":warm,
         "simple":simple,"challenge":challenge,"real":real,
         "real_page_median_s":round(statistics.median(r["s"] for r in real),4),
         "challenge_edit_distance":sum(r["edit_distance"] for r in challenge),
         "challenge_reference_chars":sum(r["reference_chars"] for r in challenge),
         "network_attempts":len(attempts)}
out.write_text(json.dumps(stats,indent=2)+"\n",encoding="utf-8")
