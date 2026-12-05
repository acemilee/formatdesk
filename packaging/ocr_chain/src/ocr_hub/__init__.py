"""ocr_hub —— 多引擎 OCR 部署编排层（仅使用 Python 标准库）。

设计要点：
* 每个 OCR 引擎运行在独立的虚拟环境（``envs/<venv>``）里，推理依赖互不污染；
* 编排层通过子进程调用适配器（``ocr_hub.adapters.*``），适配器把结构化结果写入
  ``--result-json`` 指定的文件，避免第三方库日志污染标准输出；
* 适配器/引擎清单集中在 :mod:`ocr_hub.registry`，命令行入口见 :mod:`ocr_hub.cli`。

常用入口::

    python scripts/ocr.py list
    python scripts/ocr.py run --engine texo --image assets/samples/formula/upstream/upstream_single_line_1.png
    python scripts/ocr.py smoke
"""

__version__ = "1.5.0"
SCHEMA_VERSION = "1.0"
