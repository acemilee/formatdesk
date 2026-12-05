# ocr_chain —— 精修档链路脚本快照

精修档（R4 + 识别档位「精修」）不在 exe 内，而是由 `src/formatdesk/refine.py` 以外部进程调用
OCR 支持目录（默认查找顺序：设置 → `FORMATDESK_OCR_WORKSPACE` → 程序同级的 `ocr-support` / `OCR_test`）。
本目录是该支持目录中**版本受控的那部分源码**，用于在另一台机器上重建支持目录。

## 目标路径映射

| 本目录 | 放到支持目录后 |
|---|---|
| `scripts/pdf_page_m1.py` | `<support>/scripts/pdf_page_m1.py` |
| `scripts/inline_detect.py` | `<support>/scripts/inline_detect.py` |
| `scripts/mask_formulas.py` | `<support>/scripts/mask_formulas.py` |
| `scripts/render_pdf_pages.py` | `<support>/scripts/render_pdf_pages.py` |
| `scripts/prepare_crops.py` | `<support>/scripts/prepare_crops.py` |
| `src/ocr_hub/` | `<support>/src/ocr_hub/` |

`dependencies/bootstrap-ocr-support.ps1` 会自动完成上述复制，并建 `envs/{tools,paddle,rapidocr}`、下载 MFD 模型。

## 版本（与提交 c3f33bd 对应）

| 文件 | 字节 | SHA-256（前 24 位） |
|---|---|---|
| scripts/pdf_page_m1.py | 38,563 | 510F91E9CAC9528C3A206875 |
| scripts/inline_detect.py | 5,613 | B70BCAEDC35D2452C9C116B8 |
| scripts/mask_formulas.py | 4,231 | C2EA2E44034F1865 |
| scripts/render_pdf_pages.py | 2,786 | C20AB52574E36C60 |
| scripts/prepare_crops.py | 1,978 | 6C163A327231FC3B |
| src/ocr_hub/** | 16 个 .py，75,951 B | 见 `Get-FileHash` |

完整 SHA-256 用 `Get-FileHash -Algorithm SHA256` 对单个文件核对；运行版（本机 `<support>`）与快照应一致。
若本机支持目录被手工改过，exe 会按新脚本运行，界面上看不出版本差异——交接时以哈希为准。

## 链路说明

`pdf_page_m1.py` 是页面编排（由 `refine.py` 逐页调用，单页一个子进程）：

1. 渲染（150/180 dpi，`render_pdf_pages.py`，pypdfium2）
2. 版面 `PP-DocLayout_plus-L`（paddle env，`ocr_hub` adapters/layout_blocks）
3. **MFD 行内公式检测**（`inline_detect.py`，纯 onnxruntime，只取 `embedding` 类，score/尺寸/与版面框去重过滤）
4. 涂白行间公式与已纳入的行内公式（`mask_formulas.py`，读取 `<stem>.layout.json`）
5. 正文 OCR：RapidOCR（rapidocr env）
6. 公式编号识别：裁图 + RapidOCR
7. 行间公式 + 行内公式裁剪：`prepare_crops.py`（白边/放大）→ `PP-FormulaNet_plus-M` + `espcn_x3`（paddle env）
8. 表格（可选）：`table_ocr`
9. 组装：编号映射、阅读序、视觉行交织回填 `$latex$`（阶段 A + MFD）、输出 `page-####.md` / `blocks.jsonl` / `stats.json`

## 来源与许可

脚本与 `ocr_hub` 复用自本机 `E:\Task26-11\OCR_test` 工作区（只读参考，未修改上游），
精修链路新增修改仅在本快照与支持目录中：阶段 A 视觉行回填、MFD 检测接入、`_sanitize_inline_math`。
`ocr_hub` 上游无 LICENSE 声明；脚本内引用的模型许可见 `dependencies/models.txt`。
