"""Offline official-weight OCR probe for synthetic cases or a local sample PDF."""
import argparse
import ctypes as ct
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import statistics
import sys
import time

here = Path(__file__).resolve().parent
site = Path(r"F:\python313\Lib\site-packages")
asset = here / "xiaomi-assets"
p = argparse.ArgumentParser()
p.add_argument("device", choices=("cpu", "cuda"))
p.add_argument("output_name")
p.add_argument("--threads", type=int, default=8)
p.add_argument("--max-new-tokens", type=int, default=320)
p.add_argument("--complex", action="store_true")
p.add_argument("--python-overlay", type=Path)
p.add_argument("--pdf", type=Path, help="Local two-page sample under xiaomi-evaluations")
a = p.parse_args()
if a.pdf:
    a.pdf = a.pdf.resolve(strict=True)
    assert a.pdf.is_relative_to(here / "xiaomi-evaluations")
    assert not a.complex
output_dir = a.pdf.parent if a.pdf else here
out = (output_dir / a.output_name).resolve()
assert out.parent == output_dir and out.suffix == ".json" and not out.exists()
sys.path.extend((str(a.python_overlay or asset / "python-overlay"), str(site)))
os.environ.update({
    "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1",
    "CUDA_CACHE_DISABLE": "1", "OMP_NUM_THREADS": str(a.threads), "MKL_NUM_THREADS": str(a.threads),
    "TOKENIZERS_PARALLELISM": "false",
})
if a.pdf:
    cache = output_dir / "cache"
    cache.mkdir(exist_ok=True)
    os.environ.update({key: str(cache) for key in ("HF_HOME", "TORCH_HOME", "TEMP", "TMP")})
attempts = []
def block(*args, **kwargs):
    attempts.append(1)
    raise RuntimeError("Python sockets are blocked for the local OCR probe")
socket.socket.connect = block
socket.socket.connect_ex = block
socket.create_connection = block
socket.getaddrinfo = block

from PIL import Image
import pymupdf as fitz
import torch
import torchvision
import transformers
from transformers import AutoModelForImageTextToText, AutoProcessor

torch.set_num_threads(a.threads)
torch.set_num_interop_threads(1)
if a.device == "cuda":
    assert torch.cuda.is_available(), f"This Torch runtime has no working CUDA: {torch.__version__}"
    free0, total = torch.cuda.mem_get_info()
    torch.cuda.reset_peak_memory_stats()
dtype = torch.float32 if a.device == "cpu" else torch.float16
model_dir = asset / "model"
weight_sha256 = "d4551e9f6127ac9e35cff7b4f7a72a90410e03e6c8676a36f0e2b7eaeb5d5348"
if a.pdf:
    with (model_dir / "model.safetensors").open("rb") as weight:
        assert hashlib.file_digest(weight, "sha256").hexdigest() == weight_sha256
starts = time.perf_counter()
print(f"Loading verified local weights with {torch.__version__}, {torchvision.__version__}, {transformers.__version__} on {a.device}/{dtype}", flush=True)
processor = AutoProcessor.from_pretrained(str(model_dir), local_files_only=True, trust_remote_code=False)
model = AutoModelForImageTextToText.from_pretrained(
    str(model_dir), dtype=dtype, local_files_only=True, trust_remote_code=False
).to(a.device).eval()
if a.device == "cuda":
    torch.cuda.synchronize()
load_s = time.perf_counter() - starts
print(f"Model loaded: {load_s:.2f}s", flush=True)

prompt = (
    "Extract all information from the main body of the document image and represent it "
    "in markdown format, ignoring headers and footers. Tables should be expressed in OTSL "
    "format, formulas in the document should be represented using LATEX format, and the "
    "parsing should be organized according to the reading order."
)
book = a.pdf or here / "run-321-all-scan" / "mixed_321.pdf"
cases = []
with fitz.open(book) as doc:
    if a.pdf:
        assert 1 <= len(doc) <= 2, "Use a one- or two-page sample PDF"
    for n in (range(1, len(doc) + 1) if a.pdf else (3, 301, 321)):
        page = doc[n - 1]
        assert not page.get_text().strip()
        pix = page.get_pixmap(dpi=150, alpha=False)
        expected = [] if a.pdf else [f"PROBE{n:03}", "\u7edf\u4e00\u683c\u5f0f\u8f6c\u6362\u5de5\u5177", "PDFTOMARKDOWN"]
        cases.append((f"{'page' if a.pdf else 'scan'}-{n}",
                      Image.frombytes("RGB", (pix.width, pix.height), pix.samples), expected))
if a.complex:
    # Compact test target: Chinese text, two blocks with a ground-truth order,
    # a ruled table and one simple formula. The probe uses a rendered page only.
    with fitz.open() as doc:
        page = doc.new_page(width=595, height=842)
        page.insert_text((55, 76), "\u626b\u63cf\u8bc6\u522b\u6d4b\u8bd5", fontname="china-s", fontsize=23)
        page.insert_text((55, 130), "LEFT FIRST 274", fontsize=16)
        page.insert_text((320, 130), "RIGHT SECOND 893", fontsize=16)
        page.insert_text((55, 213), "Measure", fontsize=15)
        page.insert_text((245, 213), "Value", fontsize=15)
        page.insert_text((55, 253), "Alpha", fontsize=14)
        page.insert_text((245, 253), "17.25", fontsize=14)
        page.insert_text((55, 293), "Beta", fontsize=14)
        page.insert_text((245, 293), "64.50", fontsize=14)
        for x in (44, 235, 351):
            page.draw_line((x, 187), (x, 306), color=(0, 0, 0), width=1)
        for y in (187, 225, 265, 306):
            page.draw_line((44,y), (351,y), color=(0, 0, 0), width=1)
        page.insert_text((55, 358), "x = 2 + 3", fontsize=16)
        pix = page.get_pixmap(dpi=150, alpha=False)
        cases.append(("complex-1", Image.frombytes("RGB", (pix.width, pix.height), pix.samples),
                      ["LEFTFIRST274", "RIGHTSECOND893", "17.25", "64.50"]))

def working_set_peak_mib():
    class Mem(ct.Structure):
        _fields_ = [("cb", ct.c_uint32), ("fault", ct.c_uint32)] + [
            ("m"+str(i), ct.c_size_t) for i in range(8)]
    counts = Mem()
    counts.cb = ct.sizeof(counts)
    getpid = ct.WinDLL("kernel32").GetCurrentProcess
    getpid.restype = ct.c_void_p
    getmem = ct.WinDLL("psapi").GetProcessMemoryInfo
    getmem.argtypes = [ct.c_void_p, ct.POINTER(Mem), ct.c_uint32]
    assert getmem(getpid(), ct.byref(counts), counts.cb)
    return round(counts.m0/(1<<20),1)

rows = []
for name, image, expected in cases:
    if a.pdf:
        print(f"Recognizing {name} at {image.width} x {image.height}", flush=True)
    t0 = time.perf_counter()
    messages = [{"role":"user", "content":[{"type":"image","image":image},{"type":"text","text":prompt}]}]
    inputs = processor.apply_chat_template(
        messages, tokenize=True, add_generation_prompt=True, return_dict=True, return_tensors="pt",
        enable_thinking=False
    ).to(a.device)
    with torch.inference_mode():
        generated = model.generate(**inputs, max_new_tokens=a.max_new_tokens, do_sample=False)
    if a.device == "cuda":
        torch.cuda.synchronize()
    tokens = generated[:, inputs["input_ids"].shape[1]:]
    raw = processor.batch_decode(tokens, skip_special_tokens=True)[0]
    norm = re.sub(r"[\s*#_<>]", "", raw).upper()
    positions = [norm.find(check.upper()) for check in expected]
    truncated = tokens.shape[1] == a.max_new_tokens
    row = {
        "case":name, "dimensions":image.size, "input_tokens":int(inputs["input_ids"].shape[1]),
        "output_tokens":int(tokens.shape[1]), "elapsed_s":round(time.perf_counter()-t0,3),
        "expected_snippet_checks":[i>=0 for i in positions],
        "output_sha256":hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        "output_cap_reached":truncated,
    }
    if name == "complex-1":
        row["read_order_of_two_blocks"] = 0 <= positions[0] < positions[1]
        row["table_structure_present"] = bool(re.search(r"<(?:fcel|lcel|ucel|xcel|nl|ecel|table)>|\|[^|\n]+\|",raw))
        row["formula_content_present"] = bool(re.search(r"x\s*=\s*2\s*\+\s*3", raw))
    if a.pdf:
        raw_path = out.with_name(f"{out.stem}-{name}.md")
        with raw_path.open("x", encoding="utf-8", newline="\n") as f:
            f.write(raw)
        row["text_file"] = raw_path.name
    rows.append(row)
    print(json.dumps(row, ensure_ascii=True), flush=True)
    del inputs, generated, tokens

metrics = {
    "device":a.device, "dtype":str(dtype), "torch":torch.__version__, "torchvision":torchvision.__version__,
    "transformers":transformers.__version__, "torch_threads":a.threads, "model_load_s":round(load_s,3),
    "weight_revision_sha256":weight_sha256,
    "parameter_count":sum(p.numel() for p in model.parameters()),
    "peak_process_working_set_mib": working_set_peak_mib(),
    "blocked_python_network_attempts":len(attempts), "pages":rows,
}
if not a.pdf:
    metrics["median_simple_page_s"] = round(statistics.median(r["elapsed_s"] for r in rows if r["case"].startswith("scan-")), 3)
if a.device == "cuda":
    free, _ = torch.cuda.mem_get_info()
    metrics.update({
        "gpu":torch.cuda.get_device_name(0), "cuda_runtime":torch.version.cuda,
        "vram_total_mib": total//(1<<20), "vram_free_before_load_mib":free0//(1<<20),
        "vram_free_after_inference_mib":free//(1<<20),
        "torch_peak_gpu_allocated_mib":round(torch.cuda.max_memory_allocated()/(1<<20),1),
        "torch_peak_gpu_reserved_mib":round(torch.cuda.max_memory_reserved()/(1<<20),1),
    })
with out.open("x",encoding="utf-8") as f:
    f.write(json.dumps(metrics,indent=2,ensure_ascii=True)+"\n")
assert not attempts
assert all(all(r["expected_snippet_checks"]) and not r["output_cap_reached"] for r in rows if r["case"].startswith("scan-"))
