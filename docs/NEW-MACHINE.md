# 新机器接管说明（给空上下文 agent）

本文件是"换一台机器继续开发"的唯一入口。先读它，再读 [HANDOFF](HANDOFF.md)，最后按需查 `docs/` 下对应专题。
代码与运行产物以本仓库当前提交为准；包内不包含任何模型、venv、exe 或大体积二进制。

## 0. 当前进度（截至 commit `c3f33bd`，2026-12-04）

- **五条转换路线可用**：R1 EPUB→Markdown、R2 Markdown→PDF（Pandoc+XeLaTeX+ctex）、R3 EPUB→PDF（Edge 渲染）、R4 PDF→Markdown、R5 Word→Markdown。
- **R4 有两档**：`速读`（生产默认，扫描页 RapidOCR 150 dpi，无版面/公式）与 `精修`（外部 OCR 链路，见第 2 节）。
  三档下拉里的"自定义"暂未接独立实现，保持与旧含图版等价的占位语义。
- **页码选择**：仅 R4，语法 `15-25` / `3,5,7-9` / `1-` / `-25`，留空全书；子集产物文件名带 `-p15-25` 后缀。
- **进度与日志**：进度条按页内阶段推进；进度条下"显示日志"默认隐藏，点开看 `[m1]` 链路日志。
- **已删除**：含图版、应用内公式替换（R4T）、公式裁图复选框、Paddle 单进程后端及对应设置项。
- **本机分发版**：`FormatDesk.exe` 13,222,954 B，SHA-256 `795F733236839BAF74DA689E9B88507FE2F2558DDD2F0B4A058BC89807D81835`（含 MFD 行内公式检测）。安装包（NSIS）未重打，需时再构建。
- **质量现状**：第 19 页盲测基准 `F:\formatdesk\output\p019_ppformulanet-plus-m.md`（人工复核 100%）。
  当前精修可回填 `ε_r`、`P_r`、`P_i` 与 7 个行间公式；已知仍会丢：版面与 MFD 都未检出的行内符号（如括号内单字符）、图中公式、表格内公式、跨页段落与页眉页脚剔除（后者只标记不剔除）。

## 1. 目录与文件地图

```
formatdesk/                    源码仓库（本文件所在）
├─ src/formatdesk/             主程序
│  ├─ main.py, worker.py       入口 / Worker 子进程
│  ├─ process.py               QProcess + Job Object 调度
│  ├─ tasks.py                 任务队列、路由、页码解析、OCR 工作区自动发现
│  ├─ pdf_markdown.py          R4 速读；精修分派
│  ├─ refine.py                R4 精修编排（外部进程 + 进度/日志映射）
│  ├─ resources.py             输入边界、Markdown/DOCX 预检、HTML 封样
│  └─ ui/                      主窗口、样式、拖放
├─ src/epub2md.py              R1
├─ src/md2pdf/                 R2
├─ src/epub2pdf/               R3
├─ packaging/
│  ├─ formatdesk.spec          PyInstaller（含 pikepdf.libs、RapidOCR 模型；不含 ocr_chain）
│  ├─ ocr_chain/               精修链路源码快照（scripts + src/ocr_hub + README）
│  └─ formatdesk.nsi           NSIS 安装脚本（未随本轮重打）
├─ dependencies/               接管用依赖与构建说明（本目录）
│  ├─ requirements-*.txt       四个环境的依赖清单
│  ├─ versions.txt             实测版本
│  ├─ models.txt               模型清单、SHA-256、下载方式
│  ├─ BUILD.md                 构建/测试命令
│  └─ bootstrap-ocr-support.ps1 重建 OCR 支持目录
├─ docs/                       全部过程文档（HANDOFF、SPEC、TDD、验收、基线、本文件、OCR 模式定义…）
├─ tests/                      pytest；`test_refine.py` 需 OCR 支持目录（默认仓库旁 ocr-support 或
│                              环境变量 FORMATDESK_TEST_OCR_WORKSPACE）
└─ 验证/                       样书与历史验证产物（样书 PDF 随包但不入 git）
```

OCR 支持目录（**不在仓库内**，默认 `F:\formatdesk\ocr-support`，约 2.3 GB）：

```
ocr-support/
├─ scripts/     pdf_page_m1.py / inline_detect.py / mask_formulas.py /
│               render_pdf_pages.py / prepare_crops.py …（与 packaging/ocr_chain/scripts 同源）
├─ src/ocr_hub/ 版面/公式/表格/OCR 适配器与 runner（与 packaging/ocr_chain/src/ocr_hub 同源）
├─ envs/        tools / paddle / rapidocr 三个 uv venv（Python 3.12，不可直接复制到别的机器）
└─ models/
   ├─ paddlex/official_models/  PP-DocLayout_plus-L、PP-FormulaNet_plus-M/S、PP-OCRv6_medium_det/rec、
   │                            PP-LCNet_x1_0_doc_ori、UVDoc（约 1.1 GB，首次运行按需从 BOS 下载）
   ├─ pix2text-mfd-1.5/         MFD 行内公式检测 ONNX（80.3 MB）
   └─ sr/                       espcn_x3 等 OpenCV 超分模型（0.2 MB）
```

## 2. OCR 方案（这是本项目的核心，不要重新发明）

### 2.1 数据流

```
PDF 页 → 渲染 180 dpi（精修；速读 150 dpi）
       → PP-DocLayout_plus-L 全页块（text / paragraph_title / formula / formula_number / table / header / number）
       → Pix2Text MFD 只检行内公式（embedding 类），去重 + 过滤（score、尺寸、与版面框 IoU）
       → 涂白行间公式区与行内公式区（保留其他像素）
       → RapidOCR 读正文（涂白后的整页）
       → 编号裁图 OCR（rapidocr）
       → 行间公式 + 行内公式裁图 → PP-FormulaNet_plus-M（+ espcn_x3 超分）→ LaTeX
       → 组装：编号映射、阅读序、按视觉行交错回填行内 `$latex$`、表格（可选）→ Markdown
```

### 2.2 两档差异

| | 速读 | 精修 |
|---|---|---|
| 实现 | `pdf_markdown.py`：PyMuPDF 原生文本；扫描页 RapidOCR | `refine.py` → 外部 `pdf_page_m1.py` |
| 版面 | 无 | plus-L |
| 行内公式 | 无（按普通字符读） | MFD 检测 + plus-M 识别 + 回填 |
| 行间公式 | 无（乱码碎片） | plus-M，带 `\tag{}` 编号 |
| 表格 | 无 | T1（有线框规则表） |
| 单页耗时 | 约 3 s | 约 65–70 s（含各模型加载） |
| 依赖 | 随包 | 需要 OCR 支持目录（envs + 模型 + 脚本） |

### 2.3 模型与许可（不随包，按 `dependencies/models.txt` 下载）

| 模型 | 用途 | 体积 | 许可 |
|---|---|---|---|
| PP-DocLayout_plus-L | 版面 | 124.4 MB | Apache-2.0 |
| PP-FormulaNet_plus-M | 行间公式识别 | 591.7 MB | Apache-2.0 |
| PP-OCRv6_medium_det/rec | 低置信复核/表格 | 59.4 + 73.3 MB | Apache-2.0 |
| PP-LCNet_x1_0_doc_ori / UVDoc | 方向/去扭曲 | 6.6 / 30.8 MB | Apache-2.0 |
| Pix2Text MFD-1.5 | 行内公式检测 | 80.3 MB | 模型卡 MIT；权重派生自 AGPL-3.0 上游，对外分发前需复核 |
| RapidOCR 三模型 | 正文/编号 | 30.3 MB | Apache-2.0（随 exe） |
| espcn_x3 等 | 超分 | 0.2 MB | OpenCV contrib 公开模型 |

### 2.4 已知边界（不要假装能覆盖）

- 行内符号：只有"版面或 MFD 检出 + 识别正确 + 清洗通过"才回填；括号内单字符、纯符号（如 `（C）`）常漏检或误检（当前有 score≥0.35、宽≥28 px、IoU 去重过滤，会误伤少量真符号）。
- MFD 对行间公式是块级合并（4 个 isolated 覆盖 7 个编号公式），所以只取 embedding，不能替代 plus-L。
- 公式识别仍可能错下标/字体（如 `P_r`→`P_t`），无逐式人工校验；质量门见 `docs/v0.1.2-公式逐式验收.md`。
- 表格仅有线框规则网格（T1），合并单元格/跨页/无线框不支持；表格内公式不识别。
- 页眉页脚只标记不剔除；跨页段落不合并；图中公式、图注公式不处理。
- 整书 244 页精修预计 30–60 分钟量级；页段先用 `range` 验证。
- `自定义` 档尚未有独立实现；R5 依赖本机 Pandoc，冻结版未验证；NSIS 安装包未重打。
- 外部工具：Edge 158（R3）、Pandoc 3.10（R2/R5）、XeLaTeX TeX Live 2026（R2），本机在 `E:\Task26-11\MCP server\.kp-tools`，新机器需自备或改 `resolve_tools` 候选路径。

## 3. 接管步骤（新机器）

```powershell
git clone https://github.com/acemilee/formatdesk.git
cd formatdesk
# 1) 项目环境
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -r dependencies\requirements-project.txt
# 2) OCR 支持目录（约 20–30 分钟，含下载）
pwsh -File dependencies\bootstrap-ocr-support.ps1 -SupportDir <盘>:\ocr-support -RepoRoot <仓库路径>
#    可选：已有机器上复制 models\sr；首次精修自动下载 paddlex 模型
# 3) 指定支持目录（或放在程序/exe 同级目录）
$env:FORMATDESK_OCR_SUPPORT = '<盘>:\ocr-support'
# 4) 跑起来
$env:PYTHONPATH = 'src'
.venv\Scripts\python -m formatdesk.main
# 5) 定向测试
.venv\Scripts\python -m pytest -q -p no:cacheprovider tests\test_tasks.py tests\test_routes.py tests\test_ocr_workspace.py
```

接管后**第一件事**：跑第 19 页精修对照，确认与本文第 5 节的数字一致，再看 HANDOFF 的"当前计划"。

## 4. 验证清单（按顺序，全部通过才算接管成功）

1. `pytest tests\test_tasks.py tests\test_routes.py tests\test_ocr_workspace.py`：应全绿（约 20 秒）。
2. `pytest tests\test_refine.py`（需支持目录与样书）：`FORMATDESK_TEST_EXTERNAL=1`、`FORMATDESK_TEST_OCR_WORKSPACE=<support>`；第 19 页约 70 秒，产物含 `\tag{` 与 `$P_{\mathbf{r}}$`。
3. 手工 GUI：把 `验证\实用射频测试和测量.pdf` 拖入 → 页码 `19` → 档位 `精修` → 输出目录自选 → 开始。预期状态依次出现"精修第 19 / 1 页：版面与公式"、日志可见 `[m1]` 行、完成后产物 `<stem>-p19/<stem>-p19.md`。
4. 对照绝对基准：`output\p019_ppformulanet-plus-m.md`（随本机 output，不随包；若缺失可只按第 19 页肉眼比对 `ε_r`/`P_r`/`P_i` 与 7 个行间公式）。
5. 互操作：速读同页应快速完成且只输出正文；`pdf-small.pdf` 第 2 页应只产 `page-2.png` 边界情况不适用（当前已不输出扫描整页图）。

## 5. 关键实测数字（本机 2026-12-04，作为回归基线）

- 冻结基线（第 15–25 页，速读/r4）：11 页 31.1 s（仅 OCR）；含公式时代码已删除，不再适用。详见 `docs/基线-第15-25页-2026-12-04.md`。
- 精修第 19 页：约 65.8–68.5 s；产物 1,816 B；`ε_r` 回填为 `(\varepsilon_{r})`；`$P_{\mathbf{r}}$`/`$P_{\mathbf{i}}$`；7 个行间公式与 `\tag{1.5}–(1.11)`。
- MFD 检测：4 个 embedding（含 2 个误检 `(L)`/`1.C`，被过滤），`infer_ms≈612`；plus-M 单页 7 式。
- 速读第 2 页：3.11 s、62 B。
- exe：13,222,954 B，SHA-256 `795F733236839BAF74DA689E9B88507FE2F2558DDD2F0B4A058BC89807D81835`。

## 6. 已知坑与排查

- `ResolvedTools.__init__() got an unexpected keyword 'pandoc_path'`：tools JSON 的键是 `pandoc/xelatex/edge/ocr_model_dir/ocr_workspace`（不是 `_path` 后缀）。
- 精修报"引擎 rapidocr 的虚拟环境不存在"：支持目录 `envs/rapidocr` 缺失或被删，重跑 bootstrap。
- 精修报 `ModuleNotFoundError: ocr_hub`：支持目录 `src/ocr_hub` 缺失，从 `packaging/ocr_chain/src/ocr_hub` 复制。
- 精修报 `pikepdf's extension library failed to import`：只在重新构建 exe 时出现，检查 spec 的 `pikepdf.libs` 收集。
- 页码 JSON：手工冒烟时 `page_range` 必须是 `[[a,b],…]`，PowerShell `ConvertTo-Json` 会拍平单元素嵌套数组。
- 进度条/日志：日志默认隐藏；如果进度只到 99 不完成，多为外部链路超时被 kill（看日志尾部）。
- 模型放错位置：支持目录结构必须严格是 `envs/`、`models/paddlex/official_models`、`models/pix2text-mfd-1.5`、`models/sr`、`scripts/`、`src/ocr_hub`。

## 7. 交接后的下一步（未完成事项）

- 用新样书/新页段复核精修行内公式召回与误检（当前只验证了第 19 页）。
- 表格 T1 与基准逐格比对；跨页/合并表处理。
- `自定义` 档独立实现；R5 冻结版验证；NSIS 安装包重打（需授权）。
- 行内公式质量门（逐式误差统计），以及 `P_r`→`P_t` 这类识别错误的清洗规则。
