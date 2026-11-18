# HANDOFF

## 当前状态（2026-11-18 · MVP v0.1.0 本机基线）

- **代码基线**为 Git `main` 上的 `v0.1.0-baseline`。构建 #05 的入口在 [FormatDesk.exe](<../build/package/mvp-0.1.0-05/dist/FormatDesk/FormatDesk.exe>)，同目录的 `_internal` 随包使用。目录实测 383.1 MiB，EXE 的 SHA-256 为 `957FF02A4833633BE5F5101BA8E16F726DC46E0E1C8796B39888FB90D749094A`。
- **已实现**五条转换路径、队列优先窗口、拖放、串行调度、同名另存、任务取消和重试。入口为 `formatdesk.main`，窗口为 `formatdesk.ui.main_window.MainWindow`，真实分发入口为 `formatdesk.worker.run_job`。R1 原样复用，R2 和 R3 复用原排版核心并加资源边界，R5 调用 Pandoc，R4 按页取文字或调用 RapidOCR CPU。
- **已验证** #05 的五路线短批次 8 项、打包回归 9 项。用户选定的 B 款图标已用于 EXE 和窗口。EXE 的 10 个图标尺寸与批准的 ICO 字节一致，Windows 窗口的 24 和 48 像素图标也与资源一致。两份 321 页 PDF、EPUB 长书和真实科学书 6 页抽查是 #04 的证据。[验收记录](验收记录.md)
- **依赖与限制**。Markdown → PDF 用当前电脑的 Pandoc 与 XeLaTeX（含 ctex），EPUB → PDF 用系统 Edge，Word → Markdown 只用 Pandoc。OCR 权重随包。Markdown → PDF 内嵌图按常见栅格格式处理，原始 HTML、TeX 和复杂数学指令按提示保留源码。老式 Word 文件需先另存为 `.docx`。
- **OCR 修补评估（2026-11-18 · v0.1.0）**。小米两页 CPU 用时约为 RapidOCR 的 41 倍，超过用户给出的 10 倍上限，已退出方案。RapidOCR 裁行补回第 229 页正文，约 0.02 秒。已安装的 PaddleOCR medium 裁行识别出第 237 页生僻字，预热后约 0.34 秒。修补仍处于验证阶段。[修补实测与 RAG 评估](OCR修补与RAG质量评估.md)
- **当前计划**为 [施工计划 v0.2](施工计划.md)，基线 [PRD v0.4](PRD.md)、[SPEC v0.2](SPEC.md) 与 [TDD v0.2](TDD.md)。P0–P6 已接入并分段通过。P7 成品已产出，联网套件通过，完整断外网回执待补。在最终门槛过关前，状态为本机候选。
- **下一动作**。使用 [断网验收脚本](../tests/run_offline_acceptance.cmd) 对当前构建 #05 完整执行 F1–F6。脚本将回执写在 `build/qa/offline-*/acceptance.json`。核对成品哈希、两份 321 页结果和断网前后自检后，再签收 P7。各项待补人工覆盖见验收记录。公开分发属 P8。

### 复验入口

从项目根 PowerShell 启动，验收输出选择全新的编号。

```powershell
$env:PYTHONPATH = Join-Path $PWD 'src'
$env:FORMATDESK_QA_EXE = (Resolve-Path 'build/package/mvp-0.1.0-05/dist/FormatDesk/FormatDesk.exe').Path
& F:\python313\python.exe -B -m pytest -q -p no:cacheprovider --basetemp build/qa/packaged-recheck tests/test_packaged.py
& F:\python313\python.exe -B tests/acceptance.py --exe $env:FORMATDESK_QA_EXE --run build/qa/mvp-full-recheck
```

原始 EPUB 转 Markdown 源码的 SHA-256 与项目副本相同。MD2PDF 和 EPUB2PDF 原目录的代码与 HEAD 复核一致，真实扫描样本只读。初次复核使用的普通 `git status` 刷新了 MD2PDF 的 `.git/index` 缓存；后续核对使用 `--no-optional-locks`。历史 Qt DLL 故障和成品调试见 [经验记录](lessons.md)。
