"""Temporary feasibility probe: create one synthetic mixed PDF and stream it to Markdown."""
import argparse
import ctypes as ct
import hashlib
import json
import os
import re
import socket
import statistics
import sys
import time
from pathlib import Path

root = Path(__file__).resolve().parent
site = Path(r"F:\python313\Lib\site-packages")
sys.path.append(str(site))
sys.path.append(str(Path(os.environ["APPDATA"]) / "Python" / "Python313" / "site-packages"))
parser = argparse.ArgumentParser()
parser.add_argument("run_dir", type=Path)
parser.add_argument("--native-sample", type=Path)
parser.add_argument("--all-scan", action="store_true")
args = parser.parse_args()
out = args.run_dir.resolve()
if not out.is_relative_to(root):
    raise ValueError("Probe output must stay under the workspace probe directory")
out.mkdir()
source_pdf = out / "mixed_321.pdf"
result_path = out / "mixed_321.md"
markers = {n: f"PROBE {n:03}" for n in range(1,322)}
scan_pages = set(markers) if args.all_scan else {3,18,57,94,141,181,222,266,299,300,301,321}
known_cn = "\u7edf\u4e00\u683c\u5f0f\u8f6c\u6362\u5de5\u5177"
web_attempts = []
def block_network(*args, **kwargs):
    web_attempts.append(1)
    raise RuntimeError("Python socket calls are disabled for this local probe")

socket.socket.connect = block_network
socket.socket.connect_ex = block_network
socket.create_connection = block_network
socket.getaddrinfo = block_network
import pymupdf as fitz
import onnxruntime as ort
from rapidocr import RapidOCR

def working_set_peak():
    class Counters(ct.Structure):
        _fields_ = [("cb", ct.c_uint32), ("PageFaultCount", ct.c_uint32)] + [
            (n, ct.c_size_t) for n in (
                "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage"
            )]
    counts = Counters()
    counts.cb = ct.sizeof(counts)
    get_current = ct.WinDLL("kernel32").GetCurrentProcess
    get_current.restype = ct.c_void_p
    get_memory = ct.WinDLL("psapi").GetProcessMemoryInfo
    get_memory.argtypes = [ct.c_void_p, ct.POINTER(Counters), ct.c_uint32]
    get_memory.restype = ct.c_int
    if not get_memory(get_current(), ct.byref(counts), counts.cb):
        raise RuntimeError("GetProcessMemoryInfo failed")
    return round(counts.PeakWorkingSetSize / (1<<20), 1)

def add_test_text(page, n):
    page.insert_text((72, 90), markers[n], fontsize=28)
    page.insert_text((72, 150), known_cn, fontsize=26, fontname="china-s")
    page.insert_text((72, 210), "PDF TO MARKDOWN", fontsize=22)

with fitz.open() as doc:
    for n in markers:
        page = doc.new_page(width=595, height=842)
        if n in scan_pages:
            with fitz.open() as raster:
                rpage = raster.new_page(width=595, height=842)
                add_test_text(rpage, n)
                png = rpage.get_pixmap(dpi=150, alpha=False).tobytes("png")
                page.insert_image(page.rect, stream=png)
        else:
            add_test_text(page, n)
    doc.save(source_pdf, deflate=True, garbage=3)

models = site / "rapidocr" / "models"
options = {
    "Global.log_level": "error",
    "Det.model_path": str(models / "PP-OCRv6_det_small.onnx"),
    "Cls.model_path": str(models / "ch_ppocr_mobile_v2.0_cls_mobile.onnx"),
    "Rec.model_path": str(models / "PP-OCRv6_rec_small.onnx"),
    "EngineConfig.onnxruntime.intra_op_num_threads": 4,
    "EngineConfig.onnxruntime.inter_op_num_threads": 1,
}
for k in ("Det.model_path", "Cls.model_path", "Rec.model_path"):
    assert Path(options[k]).is_file(), k
start = time.perf_counter()
engine = RapidOCR(params=options)
init_s = time.perf_counter()-start
scan_times = []
native_count = 0
scan_mismatches = []
start = time.perf_counter()
with source_pdf.open("rb") as f:
    before = hashlib.file_digest(f, "sha256").hexdigest()
with fitz.open(source_pdf) as doc, result_path.open("x", encoding="utf-8", newline="\n") as result:
    assert doc.page_count == 321
    for n, page in enumerate(doc, 1):
        text = page.get_text(sort=True).strip()
        if not text:
            t = time.perf_counter()
            png = page.get_pixmap(dpi=150, alpha=False).tobytes("png")
            recognized = engine(png)
            text = "\n".join(recognized.txts or ())
            scan_times.append((n, time.perf_counter()-t))
            del png, recognized
            compact = re.sub(r"\s+", "", text)
            if re.sub(r"\s+", "", markers[n]) not in compact or known_cn not in compact:
                scan_mismatches.append(n)
            method = "ocr"
        else:
            native_count += 1
            assert markers[n] in text and known_cn in text, f"Bad text layer on page {n}"
            method = "native"
        result.write(f"<!-- page {n} {method} -->\n\n{text}\n\n")
        if n % 50 == 0:
            print(f"Processed {n}/{doc.page_count}", flush=True)
total_s = time.perf_counter()-start
with source_pdf.open("rb") as f:
    unchanged = hashlib.file_digest(f, "sha256").hexdigest() == before
md = result_path.read_text(encoding="utf-8")
page_rows = [int(n) for n in re.findall(r"(?m)^<!-- page (\d+) (?:native|ocr) -->$", md)]
assert page_rows == list(markers) and unchanged
assert set(n for n,t in scan_times) == scan_pages
assert not web_attempts, web_attempts
metrics = {
    "page_count": len(page_rows), "native_pages": native_count,
    "ocr_pages_passed_exact_known_snippets": len(scan_times)-len(scan_mismatches),
    "ocr_mismatch_page_numbers": scan_mismatches,
    "ocr_pages": [n for n,t in scan_times], "ocr_page_count": len(scan_times),
    "ocr_engine_init_s": round(init_s,3), "conversion_elapsed_s":round(total_s,3),
    "ocr_page_p50_s":round(statistics.median(t for n,t in scan_times),3),
    "ocr_page_p95_s":round(statistics.quantiles([t for n,t in scan_times], n=20, method="inclusive")[-1],3),
    "peak_process_working_set_mib_including_fixture_generation": working_set_peak(),
    "input_pdf_bytes":source_pdf.stat().st_size,"markdown_bytes":result_path.stat().st_size,
    "input_pdf_sha256":before, "input_unchanged":unchanged,
    "pymupdf": fitz.VersionBind, "onnxruntime":ort.__version__,
    "providers": ort.get_available_providers(), "rapidocr":"3.9.2", "blocked_python_network_attempts":len(web_attempts),
}
if args.native_sample:
    t = time.perf_counter()
    with fitz.open(args.native_sample) as doc:
        nums = [len(page.get_text(sort=True).strip()) for page in doc]
    metrics["real_native_pdf_baseline"] = {
        "name": args.native_sample.name, "pages": len(nums), "with_text": sum(n>0 for n in nums),
        "pages_299_to_302_text_chars": nums[298:302], "last_page_text_chars": nums[-1],
        "elapsed_s": round(time.perf_counter()-t,3),
    }
report = json.dumps(metrics, indent=2, ensure_ascii=True)
(out / "metrics.json").write_text(report+"\n", encoding="utf-8")
print(report)
if scan_mismatches:
    sys.exit(2)
