# FormatDesk v0.1.5 发行说明（2026-12-09）

v0.1.5 基于 `v0.1.4` 的本地迭代线，不引入上游新功能，重点是在真实样书上做随机抽样、逐项归因并修复 PDF→Markdown（R4 精修）链路的结构性缺陷，同时补齐可复验的抽样/耗时/烟测工具。

- 版本号：`0.1.5`（`src/formatdesk/__init__.py`、`packaging/formatdesk.nsi`）
- 代码：`main` 分支（tag `v0.1.5`）
- 本机安装：`F:\formatdesk\FormatDesk.exe`（原 v0.1.4 版已备份为 `F:\formatdesk\backups\exe\FormatDesk.exe.prev-0.1.4-150261E7`）

## 一、产物与校验

| 产物 | 大小 | SHA-256 |
| --- | --- | --- |
| `FormatDesk-0.1.5-setup.exe`（自包含安装包：应用 + `_internal` + 精修 OCR 工作区） | 1,320,446,764 B | `F89480BFE7369AE29890884816A1CA8F028A0AB8DB0BF42E918569800DD66969` |

发布目录：`F:\formatdesk\releases\v0.1.5\`（仅 setup.exe + 本说明）。GitHub Release 只上传该 setup.exe，不再提供裸 exe、便携 zip 或校验文件。

构建（两段）：
1. 应用：`E:\python313\python.exe -m PyInstaller --noconfirm --clean --distpath build\package\v0.1.5\dist --workpath build\package\v0.1.5\build packaging\formatdesk.spec`（需 `PYTHONPATH` 指向 `.venv\Lib\site-packages`）。
2. 载荷：把 `build\package\v0.1.5\dist\FormatDesk\*` 与 `%LOCALAPPDATA%\FormatDesk\ocr-support` 放入同一 staging，用 7-Zip 压成 `payload.7z`。
3. 安装器：`makensis /V2 packaging\formatdesk-setup-full.nsi`（脚本内嵌 `payload.7z` + `7z.exe`/`7z.dll`，安装时解压后自删）。

## 二、安装与运行

1. 双击 `FormatDesk-0.1.5-setup.exe`，默认安装到 `%LOCALAPPDATA%\Programs\FormatDesk`，安装完成可直接启动；卸载用安装目录下 `Uninstall.exe`。
2. 安装包已内置 `_internal/` 与 `ocr-support/`（脚本、环境、模型约 2.3 GB）：安装后 R4 速读与精修均不再依赖任何外部工作区，程序优先使用 exe 同目录的 `ocr-support`。
3. 五条转换路线不变：R1 EPUB→MD、R2 MD→PDF、R3 EPUB→PDF、R4 PDF→MD、R5 Word→MD；R4 支持页码（`15-25`、`3,5,7-9`、`1-`、`-25`）与速读/精修两档。R1/R4 完全自带；R3 调用系统 Edge，R2/R5 调用系统 Pandoc/XeLaTeX（安装包未内置，需自备）。

## 三、相对 v0.1.4 的主要变化

### R4 精修质量
- 第 17 页表内公式回填（表 1.1 单元格内公式进入单元格，`ε_r`、`k_s`、`F_bd` 等不再丢失）。
- 第 152/153/154 页：无编号公式兜底输出；图 7.22 图块与可见图题；表 7.2 多行表头逐行识别、单位值定向复核（`25 dB`/`40 dB`）；行内单字符 D/I/C 恢复。
- 第 155–157 页：几何优先的公式路由（无编号/独立行公式不再被行内清洗丢弃）、多行公式簇按墨迹行切分、图表/参考文献等标签集扩展、表格边界补齐、公式后孤立 `0/O/o` 过滤。
- 多子图归组与图题：并排/上下子图归并为一个图区、子图题随图输出、主图题只出一次；章封面装饰图跳过；图号间隔号归一（`图 1·29`→`图 1-29`）；合并图块内全部子图题保留（p80/p183 等）。
- 行内公式位置对齐：存在公式时对未涂白页再次 OCR 并用 difflib 对齐，修正切点左偏（第 168 页等）。
- 标题与文字：章标题去重与空格、`第$f$章`→`第6章`、`6.211`→`6.2`、标题内多余公式清理（p166）、字母后紧跟中文误识复核（p101 的 H）、结论类结尾标题提升。
- 合并图块底部子图题找回（p42/p94/p167/p179/p216/p229 等），并裁掉题字避免把图题画进裁图。

### 表格
- 跨页续表标签归一（`纯表`/`続表`→`续表`）；页首无表头续表补空表头行、保留数据行；多行合并表头按文本行识别；首列换行合并；单元格数字区间粘连修复（`+2.41-3.3` 类）；合并表头单位值定向复核。

### 工具与工程
- `scripts/sample_audit.py`：随机抽样（seed 可复现）+ 每页产物与 index.json。
- `scripts/perf_report.py`：抽样耗时台账（基线取最早 5 轮，输出每轮倍率与超标告警）。
- `scripts/worker_smoke.py`：冻结 exe 的 worker 烟测（真实 stage/request 契约；自动定位内置 OCR 模型目录；模式名归一）。
- `packaging/check_upstream_alignment.py` + `packaging/upstream_local_patches.json`：上游对齐与本地补丁白名单（改动可见、可回退）。
- 目录规范：仓库 `output/` 仅保留最近轮次，历史归档到 `output/archive/{rounds,debug,frozen}`；安装根不新增过程文件。

## 四、验证

- 随机抽样第 57–59 轮（seq 20270140/20270141/20270142）连续三轮无新增明显问题；本轮之前的历史问题均归入模型级（D4）或已修复。
- 抽样耗时：最近 5 轮均值 44 s/页，约 1.06× 基线（41.6 s/页），无耗时爆炸。
- 冻结烟测（v0.1.5 安装 exe）：速读 p25 exit 0/6.3 s/2,380 B；精修 p215 exit 0/55.6 s/2,086 B；精修 p101 exit 0/22.6 s/1,728 B。

## 五、已知限制（D4，人工兜底）

- 模型级误识别：繁体字（如「射頻」）、`P_r/P_t`、`100fit`（应为 `100ft`）、表格单元内纯符号与单位、极少数标题/图题字误识。
- 复杂表头：跨行跨列的二级表头、组表头（markdown 无 rowspan）；跨页续表无表头时只能补空表头行。
- 合并图块只做「一个图区 + 多子图题」表达，不能还原为多个独立图块；图内嵌文字（如仪器截图标签）可能被当成正文段落。
- 页眉/页脚仅标记不剔除；跨页段落不合并；R5 冻结版未验。

## 六、回退

- 安装 exe 回退：`Copy-Item F:\formatdesk\backups\exe\FormatDesk.exe.prev-0.1.4-150261E7 F:\formatdesk\FormatDesk.exe -Force`
- 源码回退：`git checkout v0.1.4`（本地补丁历史见 `docs/HANDOFF.md` 与 `packaging/upstream_local_patches.json`）。

## 七、v0.1.5 GUI 修正（2026-12-09）

- 页码输入框展示完整语法：`15-25、3,5,7-9、1-、-25`（留空=全书），并加清空按钮与完整提示。
- 保留已导入 PDF 再次转换：已完成/完成，有警告/失败/已取消的 R4 任务，在修改页码范围或识别档位后自动回到“待转换”，无需重新导入；旧结果路径清空，重新生成覆盖同名产物。
- 验证：源码级 headless 断言通过；E2E p10 速读→完成、改 p12→待转换；安装版 --worker 烟测 p25 exit0 5.0s；随机抽样 4 页（14/35/110/153）正常。
- 产物：exe 13,224,521 B `04EA7663E84172FC59EEFF1E4734F72237D3D0E58C1525AC912A8F6D097C3C8D`。
