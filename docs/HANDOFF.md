# HANDOFF

## 当前状态（2026-11-19 · v0.1.1 候选）

- **基线与成品**：从 `v0.1.0-baseline` 实施 [v0.1.1 计划](施工计划-v0.1.1.md) 的 P0/P1。候选 #01 [FormatDesk.exe](<../build/package/v0.1.1-01/dist/FormatDesk/FormatDesk.exe>)，运行时保留同目录 `_internal`，EXE SHA-256 为 `BE766AB6EAF2538659E7211CCAC327FC31E9D9C4EF0D9FB1D5617498B51EB5A4`。
- **已实现**：空队列可直接添加文件，EPUB 明示两个格式；先选目录，再开始。队列解释缺少的工具；结果区显示实际路径和两个打开入口。批次进度不随选中行变化；分别取消当前、批次或未运行的所选项。错误给出已知的下一步，重试只重新排队。拖放区支持点击、Enter 和 Space，任务明细可滚动。保留五条原转换路线和 B 款图标。GUI 入口为 `formatdesk.main` / `formatdesk.ui.main_window.MainWindow`，分发仍是 `formatdesk.worker.run_job`。
- **已验证**：源码界面 10 项，队列和进程 4 项；成品专项 11 项、五路线联网短批 8 项、联网完整批次 11 项（含两份 321 页 PDF）通过。候选 EXE 原生 Word 流程完成，Windows 默认应用打开 Markdown，资源管理器打开实际结果目录。[验收记录](验收记录.md)区分成品与未验证条件。
- **依赖与限制**：Markdown → PDF 用本机 Pandoc、XeLaTeX（含 ctex）；EPUB → PDF 用系统 Edge；Word → Markdown 用 Pandoc，旧版 `.doc` 需先转存 `.docx`。RapidOCR 权重随包。扫描页叠加可选页眉可能漏掉图中文字，仍挡公开发布；小米 OCR 的两页 CPU 耗时超过用户给出的上限，未采用。[修补实测与 RAG 评估](OCR修补与RAG质量评估.md)
- **下一步**：补候选 #01 完整断网 F1–F6，以及 Windows 实际 100% / 150% 缩放和资源管理器跨窗拖放的人工验证；通过后方可打 `v0.1.1`。断网预检本机仍能连外网，未改网络配置。新人验证和已知 OCR 缺陷留作公开发布门槛。[本轮 TDD](TDD-v0.1.1.md)与[基线 TDD](TDD.md)分别说明交互和转换验证。

### 复验入口

从项目根 PowerShell 启动，验收输出选择全新的编号。

```powershell
$env:PYTHONPATH = Join-Path $PWD 'src'
$env:FORMATDESK_QA_EXE = (Resolve-Path 'build/package/v0.1.1-01/dist/FormatDesk/FormatDesk.exe').Path
& F:\python313\python.exe -B -m pytest -q -p no:cacheprovider --basetemp build/qa/v011-packaged-recheck tests/test_packaged.py
& F:\python313\python.exe -B tests/acceptance.py --exe $env:FORMATDESK_QA_EXE --run build/qa/v011-full-recheck
# 实际断开外网后：
& .\tests\run_offline_acceptance.cmd $env:FORMATDESK_QA_EXE
```

原始 EPUB 转 Markdown 源码的 SHA-256 与项目副本相同。MD2PDF 和 EPUB2PDF 原目录的代码与 HEAD 复核一致，真实扫描样本只读。初次复核使用的普通 `git status` 刷新了 MD2PDF 的 `.git/index` 缓存；后续核对使用 `--no-optional-locks`。历史 Qt DLL 故障和成品调试见 [经验记录](lessons.md)。
