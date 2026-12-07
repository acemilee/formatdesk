# HANDOFF

## 当前状态（2026-12-06 · v0.1.4 表格倾斜校正基线）

> **本机接管（2026-12-05）**：handover-827cca1 的源码已同步并通过本机验证；旧公式图片链路已删除。OCR 支持已部署到 `%LOCALAPPDATA%\FormatDesk\ocr-support`，`find_ocr_workspace()` 自动发现，不再依赖 `F:\formatdesk`。v0.1.4 分发 EXE：`build/package/v0.1.4-01/dist/FormatDesk/FormatDesk.exe`（13,929,408 B，SHA-256 `5C33B563...5BC8`）；安装包 `build/installer/FormatDesk-0.1.4-setup.exe`（130,511,552 B，SHA-256 `EA5F3617...DA55`）。下文 `F:\formatdesk` 路径是 handover 来源机器的历史记录。

- **代码基线**：`main` 已包含 handover-827cca1 的精修 OCR 架构、自动发现修复和表格倾斜校正，`tag v0.1.4` 指向本次发行提交；远端 `https://github.com/acemilee/formatdesk.git`。
- **本机分发版**：`build/package/v0.1.4-01/dist/FormatDesk/FormatDesk.exe` 13,929,408 B，SHA-256 `5C33B563948EE8C41F4A3B87C0BBBD775A3C09AD969340F26DD98C14D0515BC8`（PyInstaller 6.20.0，`_internal` 397 文件，约 389 MB；不含公式模型）。v0.1.3-02 构建保留作回退。构建/测试命令见 `dependencies/BUILD.md`。
- **五条路线**：R1 EPUB→MD、R2 MD→PDF（Pandoc+XeLaTeX+ctex）、R3 EPUB→PDF（Edge）、R4 PDF→MD、R5 Word→MD。R4 仅两档：**速读**（生产默认，扫描页 RapidOCR 150 dpi）与**精修**（外部 OCR 链路）。三档下拉中的“自定义”暂无独立实现。
- **页码**：仅 R4，`15-25`/`3,5,7-9`/`1-`/`-25`，留空全书；子集产物带 `-p15-25` 后缀（单页 `-p19`，多段 `-p3-5_7-9`）。
- **进度与日志**：按页内阶段推进（渲染→版面→涂白→正文→编号→公式→表格→完成）；“显示日志”默认隐藏，点开显示 `[m1]` 链路日志。
- **精修链路**：`src/formatdesk/refine.py` 外部调用 OCR 工作区 `scripts/pdf_page_m1.py`：180 dpi → PP-DocLayout_plus-L → **MFD 行内公式检测（仅 embedding，过滤/去重）** → 涂白行间与行内公式 → RapidOCR 正文 → 编号 OCR → PP-FormulaNet_plus-M（+espcn_x3）→ 组装，行内公式按视觉行回填 `$latex$`。表格链路（`ocr_hub/adapters/table_ocr.py`）先做 ±1.5° 小角度倾斜校正，再检测格线，失败时用 0.35 阈值 + 3 行 band 兜底；表头单元格下标回填 `$F_t$`/`$F_a$`。工作区自动查找：设置 → `FORMATDESK_OCR_WORKSPACE`/`FORMATDESK_OCR_SUPPORT` → 程序目录旁或 `%LOCALAPPDATA%\FormatDesk` 下的 `ocr-support`/`OCR_test`，全部留空可自动发现；缺失时精修就地「待就绪」。
- **OCR 支持目录**（不随安装包，本机 `%LOCALAPPDATA%\FormatDesk\ocr-support`，约 2.3 GB）：`scripts/`、`src/ocr_hub/`、`envs/{tools,paddle,rapidocr}`、`models/{paddlex,pix2text-mfd-1.5,sr}`。版本受控部分在 `packaging/ocr_chain/`，重建见 `dependencies/bootstrap-ocr-support.ps1`。**新机器接管先读 [NEW-MACHINE.md](NEW-MACHINE.md)**。
- **已删除（2026-12-04）**：含图版、应用内公式替换（R4T）、公式裁图、Paddle 单进程后端及「打开含图版/识别公式/公式裁图」控件；`src/formatdesk/formulas.py`、`formula_engine.py` 及相关测试已移除。
- **输出策略**：扫描页只输出识别文本，不输出整页位图；文字页正文插图仍导出；精修行内公式在检出且识别通过时回填，未检出者保持原文。

## 验收与已知边界

- **第 19 页精修实测**（对照 `F:\formatdesk\output\p019_ppformulanet-plus-m.md`，人工复核 100%）：冻结 `--worker` 68.5 s、1,816 B；`ε_r` → `(\varepsilon_{r})`；`$P_{\mathbf{r}}$`/`$P_{\mathbf{i}}$` 回填；7 个行间公式与 `\tag{1.5}–(1.11)` 保留。速读同页 3.11 s/62 B。
- **边界**：版面与 MFD 都未检出的行内符号仍丢失（括号内单字符、纯符号）；MFD 对行间是块级合并，只取 embedding；公式识别仍有错下标（如 `P_r→P_t`）；表格支持小角度倾斜校正，但仍仅 T1 有线框规则表，表头下标可回填，单元格正文/公式质量有限；页眉页脚只标记不剔除、跨页段落不合并；图中公式/表格内公式不处理；整书精修 30–60 分钟量级；R5 冻结版未验；v0.1.4 安装包已重打。
- **许可**：整包 AGPL-3.0-or-later（EbookLib + PyMuPDF）；`packaging/THIRD_PARTY_NOTICES.md` 仍漏列 PyMuPDF/RapidOCR/onnxruntime/OpenCV/numpy 等，对外分发前补齐。MFD 模型卡 MIT，但权重派生自 AGPL-3.0 上游，需复核。
- **冻结基线（历史）**：`docs/基线-第15-25页-2026-12-04.md` 记录的是“R4 正文 OCR + 可选公式层 + R4T”旧架构的五维指标（11 页 31.1 s 仅 OCR；31/39/40.9 s 等）。其中公式层/R4T 已删除，该目录 `build/qa/baseline-current/` 保留作历史对照，**不得覆盖**；速读正文部分仍可作回归参考。

## L4 图表精确切割（2026-12-07，本地补丁，未入上游发布）

- **范围**：只做图表“区域框 + 裁图 + 位置信息 + 图片引用”，不做单元格/内容识别、不重建表格、不新增版面模型；用现有 table_ocr 线框检测精修表格边界。
- **改动**：`packaging/ocr_chain/scripts/pdf_page_m1.py` 增图表分支；新增 `packaging/ocr_chain/scripts/detect_chart_regions.py`（纯 cv2/numpy，运行于支持目录 `envs/rapidocr`）；支持目录 `C:\Users\xywu\AppData\Local\FormatDesk\ocr-support\scripts` 已同步同哈希。
- **输出**：`figures/p<page>-table-N.png|figure-N.png`、`<stem>.charts.json`、`.blocks.jsonl` 中表格块增 `image/image_box/image_refined`、图新增 `figure_image` 块；MD 输出 `![表格 …]`/`![图 …]` + `<!-- chart page= dpi= kind= box= refined= -->`，原 GFM 表格保留在 blocks.jsonl 作回退。
- **验收**：第 24 页 2 表（`p0024-table-1/2.png`，grid 9×3/9×4 线，caption b14/b16），源码 84 s / 冻结 exe 73.9 s、`chart_refs=4`；第 15 页 1 图（`p0015-figure-1.png`，ink，caption b10）27.8 s；第 19 页回归无图表、MD 不变。
- **边界**：仅认版面 `table/figure/image` 标签；无线框表退墨迹 bbox 再退版面框；caption 只按就近关联；`figures/` 为相对 MD 的引用；未重打 NSIS、未 push。
- **手工冻结验证坑**：`--worker` 请求的 tools 必须给 `ocr_model_dir`（速读）与 `ocr_workspace`（精修），否则分别报“未找到模型/未设置工作区”。
- **产物图片引用修复（2026-12-07）**：`src/formatdesk/refine.py` 在拼接多页后把页面 MD 引用的本地图片（`figures/`、`images/` 等）按原相对路径复制到产物目录；新增 `tests/test_refine_refs.py`（2 例：保留子目录、拒绝越界）。此前只写 MD 不复制图片，GUI 发布校验报“产物中的图片引用无效：figures/p0024-table-1.png”。本机 exe 已重建为 **13,224,883 B SHA-256 `10A24369F021EA0135E478D8CD7F5AA8075E35DC45B7511500FEAB7999439A5A`**（`.prev`=13,223,784/`F4FA724C…`）；冻结精修第 24 页 82 s、result 含 2 张 `figures/*.png`，`publish_result` 校验通过。

## 复验入口（本机）

```powershell
$py = 'F:\formatdesk\.venv\Scripts\python.exe'
$env:PYTHONPATH = (Resolve-Path src).Path
# 1) 定向单测（约 20 s，应全绿）
& $py -B -m pytest -q -p no:cacheprovider tests/test_tasks.py tests/test_routes.py tests/test_ocr_workspace.py
# 2) 精修外部链路（需支持目录与样书，约 70 s）
$env:FORMATDESK_TEST_EXTERNAL = '1'
$env:FORMATDESK_TEST_OCR_WORKSPACE = 'F:\formatdesk\ocr-support'
& $py -B -m pytest -q -p no:cacheprovider tests/test_refine.py
# 3) 冻结 exe 精修冒烟（stage 目录内写 request.json，tools 键为 pandoc/xelatex/edge/ocr_model_dir/ocr_workspace）
#    预期：~68 s、MD 1,816 B、含 (\varepsilon_{r}) 与 $P_{\mathbf{r}}$、events.jsonl 含 log 行
# 4) 迁移包自检
pwsh -File dependencies\bootstrap-ocr-support.ps1 -SupportDir F:\formatdesk\ocr-support -RepoRoot (Get-Location) -DryRun
```

## 历史与交接

- 新机器接管、OCR 方案、模型清单、接管步骤与排查：**[NEW-MACHINE.md](NEW-MACHINE.md)**。
- 迁移包依赖事实：`dependencies/versions.txt`、`models.txt`、`BUILD.md`、`requirements-*.txt`；链路源码快照：`packaging/ocr_chain/`。
- 更早版本与踩坑：`docs/验收记录.md`、`docs/lessons.md`；公式逐式验收：`docs/v0.1.2-公式逐式验收.md`；OCR 模式定义：`docs/OCR模式-定义与取舍.md`。
