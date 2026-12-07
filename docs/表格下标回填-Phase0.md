# 表格下标回填（Phase 0 → 生产）

日期：2026-12-06

## 背景

第 24 页表 1.2/1.3 的表头 `温度系数 F_t`、`高度系数 F_a（平均值/峰值）` 在 Markdown 里只剩 `温度系数F`、`高度系数F`。表格线框和数值单元格都正确，问题在单元格 OCR：`table_ocr` 只用 `PP-OCRv6_medium_rec` 做纯文本识别，不建模下标。

## 结论

不用 PP-FormulaNet 整格识别。对表头做连通域分析，取底数字母右下方的下标小连通域，直接用表格链路已加载的 PP-OCRv6 识别单字，再拼成 `$F_{t}$` / `$F_{a}$`。

## 生产改动

- `packaging/ocr_chain/src/ocr_hub/adapters/table_ocr.py`
  - 新增 `_header_math_parts`、`_glyph_components`、`_math_pair`、`_glyph_crop`、`_backfill_header_math`。
  - `recognize_table(..., math_backfill=False)`，只处理表头行、中文前缀 + 单拉丁字母 + 可选括号后缀、每页最多 12 个。
  - 底数先单字 OCR 校验，下标只接受单个 ASCII 字母；失败保留原文，不做无声替换。
  - 结果写入 `math_backfill` 统计。
- `packaging/ocr_chain/scripts/pdf_page_m1.py`
  - `TABLE_MATH_BACKFILL = True`，向适配器传 `--opt math_backfill=1`。
  - `TABLE_CACHE_SCHEMA = 2`；旧 `.tables.json` 无 schema 或版本不符时重算，避免旧缓存掩盖新结果。

## 第 24 页验收

输出：

```markdown
| 温度/℃ | 温度系数$F_{t}$ |
| 高度/m | 高度系数$F_{a}$（平均值） | 高度系数$F_{a}$（峰值） |
```

- 表头下标：3/3 进入 LaTeX。
- 数值单元格：35/35 与基线逐字一致，零回归。
- 表格结构：8×2、8×3 不变。

## 时间

同一进程、模型已加载，只跑两张表：

| 模式 | 第 1 次 | 第 2 次 |
|---|---:|---:|
| 不回填 | 12.595 s | 12.316 s |
| 回填 | 16.236 s | 15.548 s |

增量约 3.2–3.6 s（+26%–29%），对应 3 个表头、每格 4 个变体裁图。整页墙钟会受公式模型/CPU 波动影响：基线 74.29 s、回填后 63.82 s；单次整页差值不可作为开销结论，以上表同进程对比为准。

## 测试

- `tests/test_table_math.py`：3 passed（表头解析、非数学表头拒绝、合成图底数/下标定位）。
- `tests/test_inline_assembly.py`：4 passed。
- `tests/test_refine.py`（外部链路，p19）：2 passed，63.60 s。
- 打包冒烟：`tests/test_packaged.py` 前 3 项通过；`test_packaged_pdf_layout_options_and_clear_bad_input` 在 SVG A4 页面尺寸断言失败（444×666），与本改动无关，属已有环境/用例问题。

## 当前状态

- 仓库改动未提交（按要求暂不提交 Git）。
- OCR 支持目录已同步 `table_ocr.py` / `pdf_page_m1.py`：`C:\Users\broccoli\AppData\Local\FormatDesk\ocr-support`。
- 本地 EXE 已重建：`build/package/v0.1.3-02/dist/FormatDesk/FormatDesk.exe`，SHA-256 `5D262070F6FCAFEB083BF558A7FC7DD78947C44823AB760E0814EF361E52C460`。
- `table_ocr` 是外部 OCR 链路，不在 EXE 内；EXE 的 GUI 通过支持目录调用新逻辑。
