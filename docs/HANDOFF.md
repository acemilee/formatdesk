# HANDOFF

## 当前状态（2026-12-01 · v0.1.2 候选 #02）

- **代码与成品**：v0.1.2 源码快照已提交并打 tag `v0.1.2`。候选 [FormatDesk.exe](../build/package/v0.1.2-02/dist/FormatDesk/FormatDesk.exe) 由该快照构建（本机构建，不随仓库发布），SHA-256 为 `13f56e0138df33a9274393394b3fcfb179701e8783542fbd70460d5a1dcc8855`。核心随附 `_internal`，可选本地 M 组件位于同目录 `formula-models`。[本机使用说明](公式识别本机试用.md)
- **当前功能**：保留五条原转换路线、队列与 B 款图标。扫描 PDF 可选含图版，RapidOCR 读取正文，PP-DocLayout-S 定位独立公式，原位裁图。之后可从应用打开含图版，以 PP-FormulaNet_plus-M 生成另存的数学版。续作记录按模型、配置和裁图哈希隔离。普通 MD 导入仍用于生成 PDF。
- **入口**：`formatdesk.main` → `ui.main_window.MainWindow` → `process.WorkerProcess` → `worker.run_job`。R4 首步在 `pdf_markdown.pdf_to_markdown`，续作在 `formulas.convert_image_edition`，外部 Python 只执行随包的 `formula_engine.py`。源工具目录只读。
- **依赖与限制**：原有 Markdown/Word 路线使用本机 Pandoc，Markdown → PDF 另需 XeLaTeX（ctex），EPUB → PDF 使用系统 Edge。RapidOCR 随核心包。独立公式增强需要本地 Paddle CPU 环境及可选权重。行内式、图中公式与表格数值均不在本版交付范围；原有扫描页叠加长可选页眉的误判仍是限制。
- **当前计划与证据**：[v0.1.2 计划](施工计划-v0.1.2.md)、[TDD](TDD-v0.1.2.md)、[验收记录](验收记录.md)。[源码及成品小样](../build/qa/v012-start/)；[#02 验收回执](../build/qa/v012-final/)。`build/`、`output/` 是本机证据，不随仓库发布。用户选择可选本地 M 模型、主机网络保持在线，F07 系统级断网待验。独立人工复核、真实 Windows 双档缩放全流程及资源管理器拖放仍待实测。
- **验收结论与下一动作**：F06 已运行并逐式评分，质量未通过。33 页 51 式中 16 条端到端正确（31.4%）；输出准确率 16/31，完整原位裁图 26/51。两阶段结果均可在 `output/` 的 v0.1.2 含图版和 LaTeX 版目录打开。[逐式错误清单](v0.1.2-公式逐式验收.md)。下一轮先用错例回归定位和段落顺序，再用新盲测集评价。v0.1.2 已作为源码候选发布 tag 与 Release，未宣称正式质量通过；断网、人审与正式发布仍待。

### 复验入口

2026-12-01 · 可选模型实验：已在项目内独立部署 pix2tex 0.1.4。26 张完整实际裁图的一次整式转写为 pix2tex 7/26、Paddle M 18/26。桌面程序仍用 M。[试用命令、对照组和评测明细](pix2tex本机部署与同图评测.md)。

从项目根 PowerShell 执行，每次使用新的工作目录。源测试依赖本机样书和已准备好的模型，系统级断网验收只在用户另行安排的隔离环境下运行。

```powershell
$py = 'F:\python313\python.exe'
$env:PYTHONPATH = (Resolve-Path src).Path
$env:FORMATDESK_QA_EXE = (Resolve-Path 'build/package/v0.1.2-02/dist/FormatDesk/FormatDesk.exe').Path
$env:FORMATDESK_FORMULA_BOOK = (Resolve-Path '验证/实用射频测试和测量.pdf').Path
$run = Join-Path $PWD ('build/qa/v012-check-' + [guid]::NewGuid().ToString('N'))
New-Item -Type Directory -Path "$run/temp" | Out-Null
$env:TMP = $env:TEMP = "$run/temp"
& $py -B -m pytest -q -p no:cacheprovider --basetemp "$run/formulas" tests/test_formula_output.py
& $py -B -m pytest -q -p no:cacheprovider --basetemp "$run/pkg" tests/test_packaged.py
& $py -B tests/acceptance.py --short --exe $env:FORMATDESK_QA_EXE --run "$run/short"
```

2026-11-20 · v0.1.1 候选 #02 修复 EPUB 菜单黑底和快速点击，保留[历史成品与实测](验收记录.md)；更早的 v0.1.0 基线与 Qt DLL 经验见[经验记录](lessons.md)。
