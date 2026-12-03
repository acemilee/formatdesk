# FormatDesk 文档转换台

Windows 桌面文档转换工具，统一处理五条路线：

- EPUB → Markdown
- Markdown → PDF（Pandoc；PDF 输出需 XeLaTeX + ctex）
- EPUB → PDF（系统 Microsoft Edge）
- PDF → Markdown（文字层优先，扫描页走 RapidOCR）
- Word → Markdown（Pandoc，支持 `.docx`；旧式 `.doc` 需先转存）

扫描 PDF 还可以在 PDF → Markdown 路线中输出“正文 + 原位公式图片”的含图版，再从应用内替换为 LaTeX 公式版。

## 当前版本

`v0.1.2` 是公式图片替换候选版：扫描 PDF 先输出“正文 + 原位公式图片”，再从应用内把公式图片换成 LaTeX。整书验收为 33 页 51 式，端到端正确 16 条（31.4%），未达到项目建议的 95% 端到端门槛，因此这是**候选版，不是质量通过版**。

详细状态、已知限制和下一轮计划见 [docs/HANDOFF.md](docs/HANDOFF.md)、[docs/验收记录.md](docs/验收记录.md) 和 [docs/v0.1.2-公式逐式验收.md](docs/v0.1.2-公式逐式验收.md)。

本仓库只包含源码、测试和工程文档；**不包含**模型权重、构建产物、样书 PDF 和转换输出。

## 安装版

从 [Releases](https://github.com/acemilee/formatdesk/releases) 下载 `FormatDesk-0.1.2-setup.exe`（约 506 MB），双击安装。安装程序按当前用户安装，不需要管理员权限；安装包内含公式模型，公式图片替换仍需要本机 Paddle Python 环境，详见 [docs/HANDOFF.md](docs/HANDOFF.md#复验入口)。

## 从源码运行

需要 Python 3.13（项目在本机以 3.13 验证）及 `PySide6`、`PyMuPDF`、`rapidocr`、`onnxruntime` 等运行依赖。

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
python -m formatdesk.main
```

按路线还需要本机外部工具：

- Markdown / Word → PDF：Pandoc；PDF 输出另需 XeLaTeX（ctex）
- EPUB → PDF：系统 Microsoft Edge
- 扫描 PDF 公式增强：本机 Paddle CPU 环境 + 可选 PP-DocLayout-S / PP-FormulaNet_plus-M 权重；权重不随仓库提供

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
