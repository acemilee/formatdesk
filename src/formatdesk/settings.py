"""应用独立的输出目录和本地工具设置。"""

from __future__ import annotations

import json
import os
from pathlib import Path

APP_DIR = Path(os.environ.get("FORMATDESK_CONFIG_DIR") or
               (Path(os.environ.get("APPDATA") or Path.home()) / "FormatDesk"))
SETTINGS_FILE = APP_DIR / "settings.json"

DEFAULTS: dict = {
    "output_dir": "",
    "pandoc_path": "",
    "xelatex_path": "",
    "edge_path": "",
    "ocr_model_dir": "",
    "paddle_python": "",
    "formula_models": "",
}


def load() -> dict:
    data = dict(DEFAULTS)
    try:
        with SETTINGS_FILE.open("r", encoding="utf-8") as fh:
            stored = json.load(fh)
        if isinstance(stored, dict):
            data.update({k: v for k, v in stored.items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return data


def save(data: dict) -> None:
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        payload = {key: data[key] for key in DEFAULTS if key in data}
        tmp = SETTINGS_FILE.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, SETTINGS_FILE)
    except OSError:
        # 设置保存失败不应影响转换主流程
        pass
