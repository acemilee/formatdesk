"""Workspace-only download for the disposable Xiaomi-OCR-0 feasibility probe."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE / "xiaomi-assets"
MODEL = ROOT / "model"
RANGES = ROOT / "parts"
MODEL_BASE = "https://www.modelscope.cn/models/SeerRay-Lab/Xiaomi-OCR-0/resolve/master/"
MODEL_BYTES = 1746937856
MODEL_HASH = "d4551e9f6127ac9e35cff7b4f7a72a90410e03e6c8676a36f0e2b7eaeb5d5348"
TV_NAME = "torchvision-0.28.0+cpu-cp313-cp313-win_amd64.whl"
TV_URL = "https://download-r2.pytorch.org/whl/cpu/torchvision-0.28.0%2Bcpu-cp313-cp313-win_amd64.whl"
TV_HASH = "d63eae114b4d1fca2b294d300cea3f0d6c71b6d132641e0c4cab1aa06a467b0d"
CURL = Path(os.environ["SystemRoot"]) / "System32" / "curl.exe"

def fetch(url, dst, limit, selector=None):
    args = [str(CURL), "--connect-timeout", "7", "--max-time", "26", "-fsSL",
            "--max-filesize", str(limit), "-o", str(dst), "-w",
            "%{http_code}|%header{content-range}|%{size_download}"]
    if selector:
        args += ["-r", selector]
    for attempt in (1, 2):
        proc = subprocess.run(args + [url], capture_output=True, text=True, timeout=29)
        if proc.returncode == 0:
            status, content_range, received = proc.stdout.strip().split("|")
            if selector:
                assert status == "206" and content_range == f"bytes {selector}/{MODEL_BYTES}", proc.stdout
                assert int(received) == limit and dst.stat().st_size == limit, proc.stdout
            else:
                assert status == "200" and dst.stat().st_size == int(received), proc.stdout
            return
        err = proc.stderr.strip().splitlines()
        print(f"{dst.name} attempt={attempt} rc={proc.returncode} {err[-1] if err else ''}", flush=True)
    raise RuntimeError(f"Download failed after one retry: {dst.name}")

def verify_hash(file, digest):
    with file.open("rb") as f:
        observed = hashlib.file_digest(f, "sha256").hexdigest()
    assert observed == digest, (file.name, observed)
    return observed

def model_chunk(job):
    n, start, end = job
    dst = RANGES / f"{n:03}.part"
    fetch(MODEL_BASE + "model.safetensors", dst, end-start+1, f"{start}-{end}")
    return dst

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--torchvision":
        ROOT.mkdir(exist_ok=True)
        wheel = ROOT / TV_NAME
        fetch(TV_URL,wheel,16 << 20)
        print(f"torchvision wheel: {wheel.stat().st_size} bytes {verify_hash(wheel, TV_HASH)}", flush=True)
        scan = re.compile(r"^(torchvision[\\\/]|torchvision-0\.28\.0\+cpu\.dist-info[\\\/])")
        from zipfile import ZipFile
        dest = ROOT / "python-overlay"
        with ZipFile(wheel) as z:
            for name in z.namelist():
                if scan.match(name):
                    p = (dest / name).resolve()
                    assert p.is_relative_to(dest)
                    if not name.endswith("/"):
                        p.parent.mkdir(parents=True, exist_ok=True)
                        with p.open("xb") as f:
                            f.write(z.read(name))
        print("Verified CPU torchvision unpacked to project overlay", flush=True)
        raise SystemExit(0)
    MODEL.mkdir(exist_ok=False, parents=True)
    RANGES.mkdir()
    meta = ("config.json","processor_config.json","tokenizer.json","tokenizer_config.json","chat_template.jinja")
    cut = 64 << 20
    jobs = [(i, p, min(p + cut, MODEL_BYTES) - 1) for i,p in enumerate(range(0,MODEL_BYTES,cut))]
    with ThreadPoolExecutor(max_workers=6) as pool:
        small = [pool.submit(fetch, MODEL_BASE+m, MODEL/m, 48<<20) for m in meta]
        parts = [pool.submit(model_chunk, job) for job in jobs]
        for f in as_completed(small):
            f.result()
        n = 0
        for f in as_completed(parts):
            f.result()
            n += 1
            if n % 5 == 0 or n == len(jobs):
                print(f"Weight slices: {n}/{len(jobs)}", flush=True)
    dest = MODEL / "model.safetensors"
    with dest.open("xb") as f:
        for n,*_ in jobs:
            with (RANGES / f"{n:03}.part").open("rb") as part:
                while block := part.read(8<<20):
                    f.write(block)
    assert dest.stat().st_size == MODEL_BYTES
    print(f"Xiaomi weight verified SHA256={verify_hash(dest,MODEL_HASH)}",flush=True)
    for n,*_ in jobs:
        (RANGES / f"{n:03}.part").unlink()
    RANGES.rmdir()
