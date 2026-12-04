from pathlib import Path
from importlib.util import find_spec

from PyInstaller.utils.hooks import collect_data_files, copy_metadata


root = Path(SPECPATH).parent
src = root / "src"
app_icon = src / "formatdesk" / "assets" / "formatdesk.ico"
ocr = Path(find_spec("rapidocr").origin).parent
resources = src / "md2pdf" / "resources"
datas = [(str(item), "resources") for item in resources.iterdir() if item.is_file()]
datas += collect_data_files("rapidocr", includes=["*.yaml"])
datas += [(str(ocr / "models" / name), "rapidocr/models") for name in (
    "PP-OCRv6_det_small.onnx",
    "PP-OCRv6_rec_small.onnx",
    "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
)]
datas += copy_metadata("rapidocr")
datas.append((str(app_icon), "assets"))
datas += [(str(root / "packaging" / name), "licenses/epub2pdf") for name in ("LICENSE", "THIRD_PARTY_NOTICES.md")]
# pikepdf's Windows wheel keeps qpdf/msvcp DLLs in a sibling `pikepdf.libs`
# directory and `pikepdf/__init__.py` registers it through add_dll_directory()
# relative to the package's parent. PyInstaller does not collect that sibling
# directory, so _core.pyd fails with "DLL load failed"; copy the DLLs to the
# same relative place in the bundle (_internal/pikepdf.libs).
pikepdf_libs = Path(find_spec("pikepdf").origin).parent.parent / "pikepdf.libs"
binaries = [(str(item), "pikepdf.libs") for item in pikepdf_libs.glob("*.dll")] if pikepdf_libs.is_dir() else []
excluded = [
    "PyQt6", "PyQt5", "PySide2", "tkinter", "torch", "torchvision", "paddle", "paddleocr",
    "tensorflow", "keras", "matplotlib", "IPython", "notebook", "jupyter", "sympy", "scipy",
    "pandas", "pytest", "transformers", "accelerate", "gradio", "huggingface_hub",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
]
a = Analysis([str(src / "formatdesk" / "main.py")], pathex=[str(src)], binaries=binaries, datas=datas,
             hiddenimports=["rapidocr.main", "onnxruntime", "pymupdf"], excludes=excluded)
# The OCR input is a PNG from PyMuPDF. OpenCV's separately loaded video I/O
# backend is never used by that path.
a.binaries = [entry for entry in a.binaries
              if not Path(entry[0]).name.lower().startswith("opencv_videoio_ffmpeg")]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="FormatDesk",
          icon=str(app_icon), debug=False, strip=False, upx=False, console=False, disable_windowed_traceback=True)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="FormatDesk")
