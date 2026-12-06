# FormatDesk 文档转换台

Windows 桌面文档转换工具，统一处理五条路线：

- EPUB → Markdown
- Markdown → PDF（Pandoc；PDF 输出需 XeLaTeX + ctex）
- EPUB → PDF（系统 Microsoft Edge）
- PDF → Markdown（文字层优先，扫描页走 RapidOCR；可填页码范围，如 `15-25`，留空为全书；扫描页不输出整页图）
- Word → Markdown（Pandoc，支持 `.docx`；旧式 `.doc` 需先转存）

扫描 PDF 只输出识别文本、不输出整页位图；需要公式与表格时选「精修」档（程序自动查找本机 OCR 工作区，标准位置 `%LOCALAPPDATA%\FormatDesk\ocr-support`；精修会先做 MFD 行内公式检测，再回填行内公式 LaTeX（如 `ε_r`、`P_r`、`P_i`），仍未检出者保留原文）。只转换部分页时，结果文件名带 `-p15-25` 后缀（单页 `-p19`，多段 `-p3-5_7-9`）。

## 当前版本

`v0.1.4` 是表格倾斜校正基线：在 `v0.1.3` 精修 OCR 发行版基础上，修复扫描页小角度倾斜导致的整表漏失（第 17 页表 1.1、第 25 页表 1.4 已恢复），并回归第 24 页表头下标回填。公式质量仍沿用候选验收（整书 33 页 51 式，端到端正确 16 条=31.4%，未达 95% 门槛），因此仍是候选版、不是质量通过版；当前状态与哈希见 [docs/HANDOFF.md](docs/HANDOFF.md)。

详细状态、已知限制和下一轮计划见 [docs/HANDOFF.md](docs/HANDOFF.md)、[docs/验收记录.md](docs/验收记录.md) 和 [docs/v0.1.2-公式逐式验收.md](docs/v0.1.2-公式逐式验收.md)。

本仓库只包含源码、测试和工程文档；**不包含**模型权重、构建产物、样书 PDF 和转换输出。

## 安装版

从 [Releases](https://github.com/acemilee/formatdesk/releases) 下载 `FormatDesk-0.1.4-setup.exe`（约 125 MiB，安装后约 390 MB），双击安装。安装程序按当前用户安装，不需要管理员权限。安装包不内置 Paddle 公式模型；精修档使用本机 OCR 工作区（脚本、环境与模型约 2.3 GB，自动查找 `%LOCALAPPDATA%\FormatDesk\ocr-support`），详见 [docs/HANDOFF.md](docs/HANDOFF.md#复验入口)。

## 从源码运行

需要 Python 3.13（项目在本机以 3.13 验证）及 `PySide6`、`PyMuPDF`、`rapidocr`、`onnxruntime` 等运行依赖。

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
python -m formatdesk.main
```

按路线还需要本机外部工具：

- Markdown / Word → PDF：Pandoc；PDF 输出另需 XeLaTeX（ctex）
- EPUB → PDF：系统 Microsoft Edge
- 扫描 PDF 精修：自动查找 `%LOCALAPPDATA%\FormatDesk\ocr-support`（脚本 + ocr_hub + tools/paddle/rapidocr 环境 + paddlex/sr 模型，约 2.3 GB）；不随安装包或仓库提供

## 测试

复验入口、环境变量和整书命令见 [docs/HANDOFF.md](docs/HANDOFF.md#复验入口)。常用命令：

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
python -m pytest -q tests
```

## 构建

在项目根执行：

```powershell
pyinstaller packaging/formatdesk.spec
```

构建需要本机已安装 PyInstaller、PySide6、RapidOCR 及其模型文件。构建产物位于 `build/`，已被 `.gitignore` 排除。

## 许可

本项目以 AGPL-3.0 发布，见 [packaging/LICENSE](packaging/LICENSE)。复用组件的许可见 [packaging/THIRD_PARTY_NOTICES.md](packaging/THIRD_PARTY_NOTICES.md)。
