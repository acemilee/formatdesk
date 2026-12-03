"""Standalone offline Paddle helper launched by a FormatDesk worker."""
import contextlib
import json
import os
from pathlib import Path
import site
import sys
import sysconfig


def main():
    model_path = Path(sys.argv[1])
    scratch = Path(sys.argv[2])
    sys.path.extend([sysconfig.get_paths()["purelib"], site.getusersitepackages()])
    sys.path.insert(0, str(model_path.parent / "site"))
    os.environ.update(PADDLE_PDX_CACHE_HOME=str(scratch / "pdx"), HF_HOME=str(scratch / "hf"),
                      HF_HUB_OFFLINE="1", PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="True",
                      MPLCONFIGDIR=str(scratch / "mpl"), XDG_CACHE_HOME=str(scratch / "cache"),
                      HOME=str(scratch), USERPROFILE=str(scratch), TEMP=str(scratch), TMP=str(scratch))
    wire = sys.stdout
    with contextlib.redirect_stdout(sys.stderr):
        from paddleocr import LayoutDetection, FormulaRecognition
        import cv2
        import numpy as np

        layout = model_path.name.startswith("PP-DocLayout")
        model = (LayoutDetection if layout else FormulaRecognition)(
            model_dir=str(model_path), model_name=model_path.name, device="cpu",
            cpu_threads=4, enable_mkldnn=False)
        from importlib.metadata import version
        print(json.dumps([sys.version, version("paddleocr"), version("paddlepaddle"), version("paddlex")]),
              file=wire, flush=True)
        for line in sys.stdin.buffer:
            filename = json.loads(line)
            data = cv2.imdecode(np.fromfile(filename, dtype=np.uint8), cv2.IMREAD_COLOR)
            res = next(iter(model.predict(data)))
            if layout:
                value = res["boxes"]
            else:
                from latex2mathml.converter import convert
                from latex2mathml import exceptions
                latex = res["rec_formula"].strip()
                reason = ""
                if latex:
                    try:
                        convert(latex)
                    except tuple(c for c in vars(exceptions).values()
                                 if isinstance(c, type) and issubclass(c, Exception)):
                        reason = "数学表达式无法解析"
                else:
                    reason = "未返回公式"
                value = dict(latex=latex, reason=reason, engine=version("paddleocr"))
            print(json.dumps(value, ensure_ascii=True, default=lambda a: a.tolist()),
                  file=wire, flush=True)


if __name__ == "__main__":
    main()
