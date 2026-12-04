# 构建与测试（Windows）

## 1. 项目 venv

```
git clone https://github.com/acemilee/formatdesk.git
cd formatdesk
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -U pip
.venv\Scripts\python -m pip install -r dependencies\requirements-project.txt
```

Python 最低 3.13（本项目用 3.13.17 验证）。PySide6 6.11 / PyMuPDF 2.2 / pikepdf 10.18 均为 wheel，无需编译。

## 2. OCR 支持目录（精修档）

推荐用脚本重建：

```
pwsh -File dependencies\bootstrap-ocr-support.ps1 `
  -SupportDir F:\formatdesk\ocr-support `
  -RepoRoot   F:\formatdesk\formatdesk
```

脚本会：用 uv 建 `envs/{tools,paddle,rapidocr}`（Python 3.12）→ 按 `dependencies/requirements-ocr-*.txt` 安装 → 复制 `packaging/ocr_chain/{scripts,src/ocr_hub}` 到支持目录 → 下载并校验 MFD ONNX。
PaddleX 模型（约 1.1 GB）在首次精修时自动下载；离线环境请先联网预热 `<support>/models/paddlex`，或从已有机器复制。详见 `models.txt`。

## 3. 测试

```
$env:PYTHONPATH = 'src'
.venv\Scripts\python -m pytest -q -p no:cacheprovider tests\test_tasks.py tests\test_routes.py tests\test_ocr_workspace.py
```

精修链路测试（需要支持目录与样书，约 1 分钟）：

```
$env:FORMATDESK_TEST_EXTERNAL='1'
$env:FORMATDESK_TEST_OCR_WORKSPACE='F:\formatdesk\ocr-support'
.venv\Scripts\python -m pytest -q -p no:cacheprovider tests\test_refine.py
```

## 4. 构建分发版（可选，仅 Windows）

需要 Python 3.13 + PyInstaller 6.22.3，可用项目 venv 或任意 3.13 环境：

```
$env:PYTHONPATH = 'F:\formatdesk\formatdesk\src;F:\formatdesk\.venv\Lib\site-packages'
E:\python313\python.exe -m PyInstaller --noconfirm --clean `
  --distpath build\package\dist --workpath build\package\work `
  packaging\formatdesk.spec
```

产物：`build\package\dist\FormatDesk\FormatDesk.exe` + `_internal`（约 400 MB）。

注意事项：
- spec 已收集 `pikepdf.libs`（msvcp140 / qpdf30 DLL）。漏掉时 R3（EPUB→PDF）会报 `pikepdf's extension library (pikepdf._core) failed to import`。
- spec 只打包 `src/` 与 RapidOCR 模型；精修脚本、`ocr_hub`、MFD/PaddleX 模型都在支持目录，**不随 exe**。替换 exe 不等于替换精修链路，两边版本要按 `docs/NEW-MACHINE.md` 的对应表核对。
- PySide6 6.11 的 Qt6 DLL 位于 `_internal` 根目录，插件在 `_internal\PySide6\plugins`。

## 5. 质量/验收入口

- 冻结基线（第 15–25 页五维指标）：`docs/基线-第15-25页-2026-12-04.md`，复测目录不得覆盖 `build/qa/baseline-current`。
- 精修第 19 页人工对照：`F:\formatdesk\output\p019_ppformulanet-plus-m.md`（绝对基准），比对 `ε_r`、`$P_r$`、`$P_i$` 与 7 个行间公式。
- 全量 UI/打包测试：`tests/test_ui.py`、`tests/test_packaged.py`、`tests/acceptance.py`（需要样书与外部工具，按 HANDOFF 的复验入口执行）。
