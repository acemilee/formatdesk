"""仓库内路径常量。

所有路径都相对仓库根目录（``src/ocr_hub/paths.py`` 的上两级），
这样脚本从任意工作目录启动都能定位到同一套环境、模型和样本。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

ENVS_DIR = ROOT / "envs"
MODELS_DIR = ROOT / "models"
SRC_DIR = ROOT / "src"
SAMPLES_DIR = ROOT / "assets" / "samples"
DATA_DIR = ROOT / "data"
OUTPUTS_DIR = DATA_DIR / "outputs"


def resolve(*parts: str | Path) -> Path:
    """把相对仓库根的路径片段解析成绝对路径。"""
    return ROOT.joinpath(*[str(p) for p in parts])


def venv_python(venv: str) -> Path:
    """返回某个隔离环境的 Python 解释器路径（不检查是否存在）。"""
    if (ENVS_DIR / venv / "Scripts" / "python.exe").exists():
        return ENVS_DIR / venv / "Scripts" / "python.exe"
    return ENVS_DIR / venv / "bin" / "python"
