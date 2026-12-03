"""Run the project-local pix2tex deployment. Use python -I -B -S."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import site
import socket
import sys
import sysconfig
import time


def main():
    p = argparse.ArgumentParser()
    p.add_argument("images", type=Path, nargs="+")
    p.add_argument("--jsonl", type=Path)
    args = p.parse_args()
    images = [v.resolve(strict=True) for v in args.images]
    root = Path(__file__).resolve().parents[2]
    out = args.jsonl.resolve() if args.jsonl else None
    if out and not out.is_relative_to(root):
        p.error("结果须位于当前项目")
    dep = root / "build" / "pix2tex"
    sys.path[:0] = [str(dep / "site"), sysconfig.get_paths()["purelib"], site.getusersitepackages()]
    cache = str(dep / "cache")
    os.environ.update(HF_HOME=cache, TORCH_HOME=cache, HF_HUB_OFFLINE="1",
                      MPLCONFIGDIR=cache, XDG_CACHE_HOME=cache, NO_ALBUMENTATIONS_UPDATE="1",
                      TORCH_FORCE_WEIGHTS_ONLY_LOAD="1", TOKENIZERS_PARALLELISM="false",
                      TMP=str(dep/"tmp"), TEMP=str(dep/"tmp"), HOME=cache, USERPROFILE=cache)

    def offline(*args, **kwargs):
        raise RuntimeError("本地推理不连接网络")
    socket.socket.connect = socket.socket.connect_ex = socket.create_connection = offline
    start = time.perf_counter()
    import numpy as np
    import torch
    from munch import Munch
    from PIL import Image
    from pix2tex import cli
    cli.clipboard.copy = lambda _: None  # Batch inference must not replace the user's clipboard.
    torch.set_num_threads(4)
    model = cli.LatexOCR(Munch(config=str(dep/"site/pix2tex/model/settings/config.yaml"),
                               checkpoint=str(dep/"weights/weights.pth"), no_cuda=True, no_resize=False))
    print(f"CPU ready in {time.perf_counter()-start:.2f}s", file=sys.stderr, flush=True)
    stream = out.open("x", encoding="utf8") if out else None
    try:
        for path in images:
            random.seed(42)
            np.random.seed(42)
            torch.manual_seed(42)
            start = time.perf_counter()
            with Image.open(path) as img:
                latex = model(img.convert("RGB"))
            row = dict(image=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                       seconds=time.perf_counter()-start, latex=latex)
            if stream:
                print(json.dumps(row, ensure_ascii=True), file=stream, flush=True)
            else:
                print(latex, flush=True)
    finally:
        if stream:
            stream.close()


if __name__ == "__main__":
    main()
