"""Fetch verified official Windows cu126 wheels with short requests and a bounded run."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import hashlib
from pathlib import Path
import subprocess
import time
from zipfile import ZipFile

WORK = Path(__file__).resolve().parent / "xiaomi-assets"
assert WORK.is_dir() and not WORK.is_symlink()
BASE = "https://download.pytorch.org/whl/cu126/"
ALT = "https://download-r2.pytorch.org/whl/cu126/"
CURL = r"C:\Windows\System32\curl.exe"
TIME_LIMIT = 260
CHUNK = 16 * (1 << 20)
FILES = (
    ("torch-2.14.0+cu126-cp313-cp313-win_amd64.whl", 2602775157,
     "00d7da8a47c184fbc36cd56dd89153b61b37fdc89cf46fc1a2824c7ac1d60a53"),
    ("torchvision-0.29.0+cu126-cp313-cp313-win_amd64.whl", None,
     "596f88228e7d4c04467cfeec0a3f216c49e86e244e9a210bacb5a3d58eaca235"),
)

def download(name, size, dest, start=None, stop=None):
    folder = "torchvision" if name.startswith("torchvision") else "torch"
    enc = name.replace("+","%2B")
    range_str = f"{start}-{stop}" if start is not None else None
    limit = stop - start + 1 if range_str else 32 * (1 << 20)
    expected = f"206|bytes {range_str}/{size}|{limit}" if range_str else None
    for attempt, url in enumerate((BASE + enc, ALT + enc), 1):
        remain = deadline - time.monotonic()
        if remain < 6:
            raise TimeoutError("CUDA wheel download budget expired")
        timeout = min(25, int(remain) - 1)
        cmd = [CURL,"-fLsS","--connect-timeout","6","--max-time",str(timeout),
               "--max-filesize",str(limit),"-w","%{http_code}|%header{content-range}|%{size_download}",
               "-o",str(dest)]
        if range_str:
            cmd += ["--range", range_str]
        r = subprocess.run(cmd+[url],capture_output=True,text=True,timeout=timeout+3)
        result = r.stdout.strip()
        if r.returncode == 0 and (result == expected if range_str else result.startswith("200|")):
            return dest
        print(f"download {folder}/{dest.name}: attempt={attempt} rc={r.returncode} {result}",flush=True)
    raise OSError(f"CUDA download failed after one retry for {dest.name}")

def verify(path, digest):
    with path.open("rb") as f:
        hexdigest = hashlib.file_digest(f, "sha256").hexdigest()
    if hexdigest != digest:
        raise ValueError(f"Published SHA256 did not match for {path.name}: {hexdigest}")
    print(f"Verified {path.name}; {path.stat().st_size} bytes; SHA256 {hexdigest}", flush=True)

if __name__ == "__main__":
    parts = WORK / "cu126-parts"
    parts.mkdir()
    torch, vision = FILES
    pending = {}
    deadline = time.monotonic()+TIME_LIMIT
    all_parts = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        itr = iter(enumerate(range(0,torch[1],CHUNK)))
        def submit_next():
            item = next(itr,None)
            if item is None:
                return
            n, start = item
            path = parts / f"{n:03}.part"
            all_parts.append(path)
            pending[pool.submit(download,torch[0],torch[1],path,start,min(start+CHUNK,torch[1])-1)] = "torch"
        tv_wheel = WORK / vision[0]
        pending[pool.submit(download,vision[0],None,tv_wheel)] = "vision"
        for _ in range(11):
            submit_next()
        n_done = 0
        while pending:
            finished,_ = wait(pending,timeout=max(0,deadline-time.monotonic()),return_when=FIRST_COMPLETED)
            if not finished:
                raise TimeoutError(f"CUDA wheel download budget ({TIME_LIMIT}s) expired at {n_done} torch parts")
            for f in finished:
                which = pending.pop(f)
                f.result()
                if which == "vision":
                    verify(tv_wheel,vision[2])
                else:
                    n_done += 1
                    if n_done % 10 == 0 or n_done == 156:
                        print(f"torch cu126: {n_done}/156 ranges ready",flush=True)
                submit_next()
    full = WORK / torch[0]
    with full.open("xb") as dest:
        for part in all_parts:
            with part.open("rb") as f:
                while buf:=f.read(4<<20):
                    dest.write(buf)
    verify(full,torch[2])
    overlay = WORK / "python-overlay-cuda"
    overlay.mkdir()
    for filename,prefix in ((full,"torch"),(tv_wheel,"torchvision")):
        with ZipFile(filename) as z:
            for item in z.infolist():
                pkg = item.filename.split("/")[0]
                if not (pkg == prefix or pkg.startswith(prefix+"-") and pkg.endswith(".dist-info")) or item.is_dir():
                    continue
                target=(overlay / item.filename).resolve()
                assert target.is_relative_to(overlay)
                target.parent.mkdir(parents=True,exist_ok=True)
                with z.open(item) as f,target.open("xb") as saved:
                    while chunk:=f.read(4<<20):
                        saved.write(chunk)
    print(f"Unpacked verified CUDA wheels to {overlay.name}",flush=True)
    for part in all_parts:
        part.unlink()
    parts.rmdir()
