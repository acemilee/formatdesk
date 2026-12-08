# HANDOFF

## 当前状态（2026-12-08 · v0.1.4 开发基线 + 第 155–157 页公式路由/多行簇 + 图表/参考文献/表格边界 + 多子图归组/并排子图合并 + 行内公式位置对齐 + 随机抽样机制；D2/B/C 实验已移除）

> **本机接管（2026-12-05）**：handover-827cca1 的源码已同步并通过本机验证；旧公式图片链路已删除。OCR 支持已部署到 `%LOCALAPPDATA%\FormatDesk\ocr-support`，`find_ocr_workspace()` 自动发现，不再依赖 `F:\formatdesk`。v0.1.4 分发 EXE：`build/package/v0.1.4-01/dist/FormatDesk/FormatDesk.exe`（13,929,408 B，SHA-256 `5C33B563...5BC8`）；安装包 `build/installer/FormatDesk-0.1.4-setup.exe`（130,511,552 B，SHA-256 `EA5F3617...DA55`）。下文 `F:\formatdesk` 路径是 handover 来源机器的历史记录。

- **代码基线**：`main` 已包含 handover-827cca1 的精修 OCR 架构、自动发现修复和表格倾斜校正，`tag v0.1.4` 指向本次发行提交；远端 `https://github.com/acemilee/formatdesk.git`。
- **本机分发版（历史接手机，v0.1.4-01）**：`build/package/v0.1.4-01/dist/FormatDesk/FormatDesk.exe` 13,929,408 B，SHA-256 `5C33B563948EE8C41F4A3B87C0BBBD775A3C09AD969340F26DD98C14D0515BC8`（PyInstaller 6.20.0，`_internal` 397 文件，约 389 MB；不含公式模型）。当前本机安装版见 `本机记录` 一节。构建/测试命令见 `dependencies/BUILD.md`。
- **五条路线**：R1 EPUB→MD、R2 MD→PDF（Pandoc+XeLaTeX+ctex）、R3 EPUB→PDF（Edge）、R4 PDF→MD、R5 Word→MD。R4 仅两档：**速读**（生产默认，扫描页 RapidOCR 150 dpi）与**精修**（外部 OCR 链路）。三档下拉中的“自定义”暂无独立实现。
- **页码**：仅 R4，`15-25`/`3,5,7-9`/`1-`/`-25`，留空全书；子集产物带 `-p15-25` 后缀（单页 `-p19`，多段 `-p3-5_7-9`）。
- **进度与日志**：按页内阶段推进（渲染→版面→涂白→正文→编号→公式→表格→完成）；“显示日志”默认隐藏，点开显示 `[m1]` 链路日志。
- **精修链路**：`src/formatdesk/refine.py` 外部调用 OCR 工作区 `scripts/pdf_page_m1.py`：180 dpi → PP-DocLayout_plus-L → **MFD 行内公式检测（仅 embedding，过滤/去重）** → 涂白行间与行内公式 → RapidOCR 正文 → 编号 OCR → PP-FormulaNet_plus-M（+espcn_x3）→ 组装，行内公式按视觉行回填 `$latex$`。表格链路（`ocr_hub/adapters/table_ocr.py`）先做 ±1.5° 小角度倾斜校正，再检测格线，失败时用 0.35 阈值 + 3 行 band 兜底；表头单元格下标回填 `$F_t$`/`$F_a$`。工作区自动查找：设置 → `FORMATDESK_OCR_WORKSPACE`/`FORMATDESK_OCR_SUPPORT` → 程序目录旁或 `%LOCALAPPDATA%\FormatDesk` 下的 `ocr-support`/`OCR_test`，全部留空可自动发现；缺失时精修就地「待就绪」。
- **OCR 支持目录**（不随安装包，本机 `%LOCALAPPDATA%\FormatDesk\ocr-support`，约 2.3 GB）：`scripts/`、`src/ocr_hub/`、`envs/{tools,paddle,rapidocr}`、`models/{paddlex,pix2text-mfd-1.5,sr}`。版本受控部分在 `packaging/ocr_chain/`，重建见 `dependencies/bootstrap-ocr-support.ps1`。**新机器接管先读 [NEW-MACHINE.md](NEW-MACHINE.md)**。
- **已删除（2026-12-04）**：含图版、应用内公式替换（R4T）、公式裁图、Paddle 单进程后端及「打开含图版/识别公式/公式裁图」控件；`src/formatdesk/formulas.py`、`formula_engine.py` 及相关测试已移除。
- **输出策略**：扫描页只输出识别文本，不输出整页位图；文字页正文插图仍导出；精修行内公式在检出且识别通过时回填，未检出者保持原文。
- **表内公式回填（2026-12-07 起）**：`pdf_page_m1.py` 的 `assemble` 会把 layout 中落在表格框内的公式（如第 17 页表 1.1 的 Z0/k_s/F_bd/d_f/V_p 及备注列公式）按单元格仿射映射回填为 `$latex$`；表格倾斜时用正向矩阵 `dst=M·src` 换算（`_table_point`），匹配允许最近格心兜底。**表内公式裁图不使用超分**（`ε_r` 等符号在 sr=none 下正确），页级公式仍按 `--sr`。工作区运行副本 `%LOCALAPPDATA%\FormatDesk\ocr-support\scripts\pdf_page_m1.py` 已同步（原文件备份 `.official.bak`）。
- **第 152/153 页修复（2026-12-07 起，默认生效）**：①无编号公式与含中文公式不再被行内公式清洗（长度 >80/含中文即清空）丢弃，而按 `display_formula` 输出，中文包 `\text{}`（第 152 页“总的不确定度”与第二条 RSS 公式随之恢复）；②`image` 块与相邻 `figure_title` 配对，按页面原像素裁图输出 `![图题](images/page-XXXX-fig-NN.png)`（图 7.22 已恢复，图题不再单独成段）；③表格单元格先按文本行切分再逐行识别（`PP-OCRv6_medium_rec` 是单行识别器，整格多行会乱码），按行带检测竖直格线处理合并表头（「指」+「标」→「指标」），多行单元格展开为多个子行并返回 `row_map` 供表内公式回填定位；表头数学回填结果不再被行切分覆盖。运行副本 `scripts/pdf_page_m1.py`（SHA-256 `0BCB7903…`）与 `src/ocr_hub/adapters/table_ocr.py`（SHA-256 `55294C46…`）已同步。
- **图题与子表头修复（2026-12-07 起，默认生效）**：①图块输出改为“图片 + 可见图题行”：`build_markdown` 在 `![图题](image)` 后另起一行输出图题（Markdown 不渲染 alt，此前表现为“有图无题”），并用 `_normalize_caption` 把 `图7.22…` 规范为 `图 7.22 …`；②表 7.2 的 `25 dB/40 dB` 子表头被识别成 `25DB/400B`：根因是 `_prepare_cell` 给整格加 8 px 白边，宽扁格（494×44）被识别器按约 11:1 压扁；现保留原预处理，只对匹配 `^\d+[A-Z]{1,3}$` 的疑似单位值单元格用 `_tight_cell` 收紧到墨迹复核，结果匹配 `^\d+\s+[A-Za-z]…$` 才替换——其他单元格行为不变（避免第 17 页「举例 1」→「I」等回归）。运行副本已同步（`pdf_page_m1.py` SHA-256 `9B1B40F4…`、`table_ocr.py` SHA-256 `B18F2F4C…`）。
- **行内公式小符号修复（2026-12-07 起，默认生效）**：①放宽 MFD 行内小框入口——落在文本行内、宽 ≥12 px@150、高在行高 0.45–1.15 倍的检测框也纳入行内公式（此前 28 px 阈值把 `I` 漏掉，退化成正文文字）；②新增 `_recheck_single_letter_inline`：把 plus-M 结果为单字母的候选裁图竖排成一张图，用正文同款 RapidOCR 复核一次（只起一个子进程），同字母时采用复核大小写，并把 `\pmb{I}` 这类带样式结果归一为裸字母；只标记 `single_letter_recheck` 的候选才允许绕过“单字符一律丢弃”清洗。第 154 页验收：`式中，$D$为方向性，$I$为隔离度，$C$为耦合度`。回归（p152–p154 + p17/19/24 + 抽样 p30/100/200）：p19/p24/p152/p153 行内公式与旧输出完全一致；p154 新增 `$D$/$I$/$C$`；p17 新增 `$d$`（“内导体外径d”，正文变量，语义正确）；p30 `1.29\sim1.64`、p200 `909\sim915MHz`/`(2\times931MHz-959MHz=903MHz)`/`2f_{1}` 均为合理范围/表达式，未发现伪注入。运行副本 `pdf_page_m1.py` SHA-256 `652345A0…`。

- **第 155–157 页与抽样修复（2026-12-07 起，默认生效）**：①无编号公式路由改为几何优先——中心落在文本行内才按行内输出，独立成行的一律按 `display_formula` 保留（此前“能否通过行内清洗”决定去留，超 80 字符/含中文/独立行均被静默丢弃）；②多行公式簇先按水平投影切分（最多 4 段，`_split_formula_clusters`）再逐段识别，第 157 页四个 `P_r` 与 `P_dr` 分条输出；③图块标签扩为 `chart/figure/diagram/flowchart`（`FIGURE_LABELS`），正文标签补 `reference/footnote/aside_text/abstract/table_caption/figure_caption`——第 18 页两张 chart、第 49 页参考文献恢复；④表格最右/最下边界线因残余倾斜漏检时补齐首尾线并二次多带检测（`_complete_edges`/`detect_grid_bad_verticals`），第 36 页表 1.6 恢复第三列“推荐力矩”；⑤参考文献按 `[n]` 条目逐行输出，不合并成一段；⑥孤立低分单字符 `0/O/o`（`score<0.75`、宽 <20 px）丢弃，修 `$Z=50\Omega$0`。验收：p155 `V=\sqrt{0.8\mathrm{~W}\times50\Omega}=6.3\mathrm{~V}`、p156 `V_{\min}/V_{\max}` 数值式、p157 四条公式、p153 表头 `| 项目 | 指标 |`；回归 p152/p153/p154/p17/p19/p24 类型计数与关键内容不回退。运行副本 `scripts/pdf_page_m1.py` SHA-256 `FB05F1C0…`、`src/ocr_hub/adapters/table_ocr.py` SHA-256 `F4104AE3…`。

- **多子图归组与章标题规范化（2026-12-07 起，默认生效）**：抽样（p33 图 1.13、p235 图 12.3）发现同一图区的多个子图被拆成多个 figure、子图题重复成段、主图题错位。修复：`assemble()` 先按“同一行横向间隙 ≤240 px / 上下纵向间隙 ≤90 px 且横向重叠 >30%”把 `image/chart` 聚成图区，图区主图题取下方匹配 `^图\s*[0-9]` 的 `figure_title`（否则取最长题块），区域内/下沿 330 px 内的图题（含 `(a)/(b)` 子图题）一并消费；figure 块改 `images` 列表，`build_markdown` 连续输出 `![]()` 后只写一行可见图题，`main()` 按 `images` 逐张裁图。另修 `_join_lines` 拼接处重复字与 `^第N章` 规范化。验收：p33 图 1.13 三子图 + 一行“图 1.13 典型的有极性射频连接器结构”，p235 图 12.3 两子图 + 一行图题，p88 `## 第4章 滤波器`，p97/p28 单图图题不变。运行副本 `scripts/pdf_page_m1.py` SHA-256 `504651E2…`。本轮提交 `03fdbbf`（代码 + HANDOFF + 施工计划 + `scripts/sample_audit.py`）、`d03da6d`（白名单回填补丁提交号）。
- **第二轮随机抽样（2026-12-07，seed 指定页 12/57/96/132/168/205，`F:\formatdesk\output\sample8`）**：结构核对 p57 图 2.9（两子图 + 一行图题）、p96 图 4.10、p132 图 7.4、p12/p205 正文均正常；**p168 发现新问题**：密集行内公式的插入位置可能偏移一词（原文“大信号 S22 和 S12 参数”输出为“大$S_{22}$信号$S_{12}$和参数”），属行内公式回填的排序/片段切分问题，已列为下一轮 T10（根因待用 `sample8/p0168/work` 工件定位）。其余抽样页未见缺公式/缺图/缺列/整段丢失。

- **行内公式插入位置与未涂白对齐（2026-12-08 起，默认生效）**：p168 抽样发现密集行内公式被插到错误词位（原文“大信号 S22 和 S12 参数” → “大$S_{22}$信号$S_{12}$和参数”）。根因有二：① `_split_text_by_formulas` 用“含公式洞的行框宽”做字符比例分母，切点左偏约 2 字；② 比例切点后的“标点吸附”允许回退 7 字，会把逗号后的词推到公式之后。修复：切点分母扣除公式洞宽、吸附距离降为 2；生产链路在存在公式块时对**未涂白页**再跑一次正文 OCR（缓存 `work/page-XXXX.text-unmasked.json`），用 `difflib` 对齐未涂白/涂白行文本得到精确切点（`_insert_sites_from_raw`/`_aligned_cuts`/`_raw_line_text`），并过滤以汉字开头的行间残影、公式落在行首“（”后时左移切点。验收：p168 的 8 个问题位置全对（“大信号$S_{22}$和$S_{12}$参数”“测量放大器$S_{22}$的可能的方法”“从$S$参数的原理看”“所以$S_{11}$测量没有问题”“所以$S_{21}$测量也没有问题”“而不是$S$参数中定义的”“放大器的$S_{22}$是随着输出功率而变化的”“负载的$S_{11}$(输入 VSWR)”），`inline_formulas_raw_aligned=10`、`raw_failed=1`。回归 p155/156/157/152/153/154/17/19/24 均 exit 0 且关键内容不变（p157 四条 `P_{\mathrm{r}}` + `P_{\mathrm{dr}}`、p19 7 条行间公式、p17 表内公式回填）。运行副本 `%LOCALAPPDATA%\FormatDesk\ocr-support\scripts\pdf_page_m1.py` SHA-256 `FD5F74FE…61E4`（与仓库一致）。

- **第三轮随机抽样（2026-12-08，seed 20261208）**：页 18/52/140/147/182/224（`output\sample9`，16–53 s/页）。逐页对照原 PDF：无缺公式、缺图、缺表或整段丢失；p18 图 1.3/1.4、式（1.4）、行内 P_max/E_m/D/d 与原文一致；p147 显示公式与“推荐的测试方法”标题正确；p224 图 11.14 两图可见。残留为 OCR 级：p18 `2.9×104` 应为 `2.9×10⁴`（上标丢失）、脚注标记 `[1]` 混入公式；p224 子图题作为单图 caption（不影响内容）。
- **D2/B/C 实验（2026-12-07 结束，代码已移除）**：为修 (1.3) 的 token 错与表头/符号问题，曾验证三条实验分支：D2 双通道融合在页 17 可同时修正结构与 token（`100ft`/`d_f`，结构不变）；表头放大让「备注」→「注」、Ω 归一为 `$\Omega$`。**但回归失败**：第 19 页 `\mathbf{VSWR}`→`\mathbf{VSNR}`（融合误替换）、第 24 页 `温度/℃`→`温度/C` 且 `$F_{t}$`/`$F_{a}$` 下标丢失、第 17 页表内「举例 1」→「11」、「固态屏蔽」→「同态屏蔽」。额外墙钟：页 19 `85.7→168.3 s`（+82.6 s）、页 24 `144.0→176.9 s`（+32.9 s），用户判定不可接受。**相关开关与代码已全部删除**，仓库恢复「v0.1.4 + 表内公式回填」；证据不保留在代码中，保留为 `F:\formatdesk\output\{p017,p019,p024}-{default,exp}\` 下的 MD 与 `.log`（含上述数字），HANDOFF 本节即为结论与取舍记录。公式 token 错按 **D4 人工兜底**。

## 验收与已知边界

- **第 19 页精修实测**（对照 `F:\formatdesk\output\p019_ppformulanet-plus-m.md`，人工复核 100%）：冻结 `--worker` 68.5 s、1,816 B；`ε_r` → `(\varepsilon_{r})`；`$P_{\mathbf{r}}$`/`$P_{\mathbf{i}}$` 回填；7 个行间公式与 `\tag{1.5}–(1.11)` 保留。速读同页 3.11 s/62 B。
- **第 17 页表格实测（2026-12-07）**：表 1.1 的 `$Z_{0}(\Omega)=…\varepsilon_{\mathrm{r}}…$`、`$\mathbf{Z}_{0}$`、`$k_{s}$`、`$F_{\mathsf{b d}}$`、`$d_{\mathrm{f}}$`、`$V_{\mathsf{p}}$` 已回填入格（`F:\formatdesk\output\p017-fix-test\page-0017.md`）。剩余为纯 OCR 错误：表头「备注」→「备洋」、α/Ω→`a`、Z0 单位 `a`、F 行备注多出 `7`。行间公式 (1.3) 的 `100fit`/`d_t`：D2 融合在页 17 可同时修正结构与 token，但第 19 页 VSWR→VSNR、第 24 页表头回归，属模型 token 级不稳定；D2 融合因回归与耗时否决、代码已移除，按 **D4 人工兜底**。
- **第 152 页实测（2026-12-07，验收样例）**：`F:\formatdesk\output\p152-accept`，23.4 s；`\text{总的不确定度} =\pm(2.7\%+1.75\%+1.5\%+1.2\%)=\pm7.15\%` 与 `\mathrm{RSS}=\pm\sqrt{\left(2.7\%\right)^{2}+\left(3.0\%\right)^{2}+\left(1.5\%\right)^{2}+\left(1.2\%\right)^{2}}=\pm4.47\%` 两条无编号公式恢复；`![图7.22驻波比的测量精度取决于功率计的方向性](images/page-0152-fig-01.png)`（98,013 B）输出，图题不再单独成段。**冻结 exe 复验（2026-12-07）**：`build/qa/frozen-p152-fix2`，55.7 s，MD 1,713 B，`result/images/page-0152-fig-01.png` 98,068 B（`refine.py` 已把每页 `work/<page>/images` 的图块复制到产物目录）。
- **第 153 页实测（2026-12-07，验收样例）**：`F:\formatdesk\output\p153-fix3b`，56.1 s（缓存热）；表 7.2 由 5 行乱码恢复为 11 行 × 3 列，表头「指标」跨两列合并，数据块内多行子项逐行对应；子表头 `25 dB/40 dB` 已修正（`p153-header` 复验）。残留为纯 OCR 级错误（`L_t≈` 下标丢失、个别形近字如「天线→犬线」、GFM 无 colspan 导致表头末尾一个空列）。
- **图题与子表头复验（2026-12-07）**：第 152 页 `F:\formatdesk\output\p152-caption` 输出 `![图 7.22 驻波比的测量精度取决于功率计的方向性](images/page-0152-fig-01.png)` 且下一行为同一可见图题；第 153 页 `p153-header` 表头为 `| 功率计的方向性 | 25 dB | 40 dB |`；回归第 17 页 `p017-regress3`（84 s，表 1.1 六个表内公式回填与「举例 1」保留）、第 24 页 `p024-regress3`（两张表与 `$F_t$/$F_a$` 不变）。
- **第 155–157 页验收（2026-12-07，验收样例）**：第 155 页 `final-p155` 行间公式 `P=V^{2}/Z`/`V=\sqrt{P\times Z}` 与 `V=\sqrt{0.8\mathrm{~W}\times50\Omega}=6.3\mathrm{~V}` 恢复；第 156 页 `final-p156` 6 条行间公式含 `V_{\min}=6.3 V-2 V=4.3 V,\ V_{\max}=…=8.3 V`；第 157 页 `t678b-p157` 四条 `P_r` 分条 + `P_{dr}`，`系统阻抗：$Z=50\Omega$`（句号不再变 0）。回归 `final-p152/154/17/19/24`：p152 display 4/图 1、p154 `$D$/$I$/$C$` 与 display 5、p17 表 10×5（`\varepsilon_{\mathrm{r}}`/`k_s` 回填）、p19 display 7、p24 两表 8×2/8×3 与 `$F_t$` 表头均正常。残留：`VSWR`→`VSNR` 等模型 token 错、多行簇的数值式仍可能合并为一条、图题 `图7.22` 的 blocks 文本未规范化（MD 渲染已规范）。
- **图表/参考文献验证（2026-12-07）**：第 18 页 `t678b-p18` 两张 chart 输出 `![图 1.3 …](images/page-0018-fig-01.png)`/`图 1.4`；第 49 页 `t678b-p49` 折线图输出、`## 参考文献` 下 `[1]/[2]/[3]` 各占一行；第 36 页 `t345-p36` 表 1.6 恢复“推荐力矩”列（残留 `25~30N·M` 等纯 OCR 误字）。
- **随机抽样机制（2026-12-07 起）**：新增 `scripts/sample_audit.py`（随机/指定页 → 调外部 `pdf_page_m1.py` 精修 → 每页输出 `page-XXXX.png` 渲染 + `page-XXXX.md` + `index.json`，供逐字/逐公式对照原 PDF）。示例：`python scripts/sample_audit.py --pdf 验证/实用射频测试和测量.pdf --count 6 --seed 20261207 --out output/sample-20261207`。工作区可 `--workspace` 指定，默认同 FormatDesk `find_ocr_workspace()` 顺序。每轮“回归已知问题页 + 随机抽样核对”作为固定验证流程。
- **抽样边界**：图表内文字、纯符号/孤立下标、页眉页脚、跨页段落仍不处理；表格仅规则线框表（非规则表/无线表会走兜底或失败）；单元格正文与 α/Ω 等符号 OCR 仍不稳，按 D4 人工兜底。
- **回归（2026-12-07）**：第 17 页 `p017-regress2` 84.9 s，表 1.1 11 行与 6 个表内公式回填保留；第 24 页 `p024-regress2` 88.5 s，两张表与 `$F_t$/$F_a$` 表头回填不受影响；第 19 页 `p019-regress` 55.5 s，7 个行间公式与行内 `$P_{\mathbf{r}}$/$P_{\mathbf{i}}$` 不变。
- **抽样迭代（2026-12-08 第 1 轮，新目标轮）**：抽样页 56/124/173/174/192/193 并复验 197/181。修复：p124 图 6.13 子图题随图输出（`(a) 多载频环境下的功率放大器`、`(b) 多路发射机的合成` + 主图题）；p174 章头装饰图（无图题且单图高 >0.55 最大 y）跳过；p193/p197 行内公式前/尾伪 token（`\cdot f_{1}`、`i f_{2}`、`^{\prime}f_{1}`、`.f_{2}`）由 `_strip_inline_artifacts` 清理；公式后多余 `0/O/o` 由 `_join_pieces` 剔除；p181 标题编号后补空格（`9.4 天馈系统…`）。回归 11 页：10 PASS，p157 为断言误报（内容正确）。残留：p197 局部语序与 `\mathbf{VSNR}` 模型误识、p192 上标 `10^15`/`dBc` 丢失；p173 空白页输出空内容正确。运行副本 `pdf_page_m1.py` SHA-256 `EB62E4EB…21ACF`（第 2 轮已更新为 `A99CDF96…599D3`，见下条），本机 exe 为 HEAD `4f419c4` 构建（本轮无 src/spec 变更，无需重打；冻结 exe `--worker` 精修第 124 页冒烟 64.7 s、exit 0、MD 1,828 B、两张子图与子图题齐全（`(a) 多载频环境下的功率放大器`/`(b) 多路发射机的合成`）；下轮随脚本更新统一重打并烟测）。
- **抽样迭代（2026-12-08 第 2 轮，新目标轮）**：抽样页（seed 20261209）74/96/108/181/197/238。修复：p74 行内公式前导逗号（`,N`→`N`；根因是裁图带进左侧“成”字笔画残影，模型输出逗号前缀）——`_strip_inline_artifacts` 增加前/尾标点清理，剥后剩余单字母时按真实行内变量保留；p181 `\mathbf{VSNR}`（实为 `VSWR`）——新增页级缩写一致性校正 `_correct_latex_acronyms`（同页正文出现目标词≥2 次、仅差一个易混字符、误识词全文不出现才替换），避免凭空改字。提交 `d4f9f7e`，白名单 `692f761`。验收：p74“可以被做成`$N$`路”、p181“`$\mathbf{VSWR}=1.18$`”；回归 p124（`(a)/(b)` 子图题）与 p168（`$S_{11}$/$S_{22}$/$a_{2}$/$b_{2}$` 等八项）无变化；p108/p238 无新问题。残留：p96 左侧图 4.11「双工器的应用」版面未检出、图题被吞，目前只输出右侧图 4.12（正文引用“图 4.11”缺图），拟下轮加“图题锚定补图”（遗留图题→上方无文本区图形密度检查→补裁图）；p197“图10.12（a）…图10.11中 f₁/f₂ 通路”行内公式站点错位并丢字（raw OCR 丢下标时 difflib 对齐失败），拟下轮改“公式框 x + 行级字符框”定位。本轮另按“每两轮”规则重打并安装本机 exe（见下），冻结烟测见本机记录。
- **抽样迭代（2026-12-08 第 3 轮，新目标轮）**：抽样页 78/124/142/214（seed 20261210，34.3/48.2/15.3/47.4 s；p78 三图三题、p124 子图题、p142 两图正常）。p214 三张表（11.2(a)/(b)、11.3）的两级表头解析错乱：组表头下方横线只画在部分列带上，`detect_grid` 仍当整行分隔线，竖跨表头格被横切成残片（「系统制式」→空、「发射频段」→AL）。修复（`table_ocr.py`）：①`_vertical_merge_spans` 逐列检查每条内部横线在列带内的真实着墨（缺线判据 0.45），竖跨格裁整高再识别；②`_with_header_lines` 对明显高于常规行（≥1.6 倍）的表头行，按“最长连续着墨段 ≥30% 表宽”补检漏掉的局部横线；③跨列横线区段改为整段 union OCR；④单位值前导 `I` 归一为 `1`（`IMHz`→`1 MHz`）。另：`pdf_page_m1.py` 同图题下 ≥2 图块按子图题拆分（第 96 页补出图 4.11/4.12，subcaptions 随图）。验收：p214 表 11.2(a)/(b) 与 11.3 表头/行列正确（`系统制式`、`发射频段`、`接收频段/杂散辐射上限/测试带宽` 齐全，11.3 组表头跨列正确），42.1 s（`output/round3-t214e`）；残留均为模型级：`发射氛段`(频)、`CDMA121`、`47dBm` 缺负号、`1MHZ` 大小写、部分单位空格。回归：p235 与基线逐字相同（diff 0）；p17 表 1.1（公式回填保留）、p36 表 1.6（三列）、p153 表 7.2（11×3）结构不变；p96 回归 `round3-fix2` 与基线仅预期变化。本地提交 `17946c8`，白名单 reason/commit 同步；本轮 exe 无 src/spec 变更（本机 exe 仍 `3C6AB721…B913`），以冻结 exe 精修 p214 烟测验证外部脚本：53.5 s、exit 0、MD 2,025 B，表 11.2(a)/(b)/11.3 结构与上文一致（`build/qa/frozen-p214-round3`）。
- **抽样迭代（2026-12-08 第 4 轮，新目标轮）**：抽样页 27/38/75/103/124/187（seed 20261211，42.3/34.2/41.6/59.1/46.4/37.3 s）。p27 图 1.10 左右并排两张子图被版面切成两个图区：居中主图题只挂到左图并夹在两图之间，(b) 子图题重复输出。修复（`pdf_page_m1.py`）：新增 `_x_overlap_ratio` 与图区合并循环——左右相邻、纵向重叠 >60%、间隙 ≤400 px，且其下恰有一个与合并区横向重叠 ≥60% 的主图题时才合并；另在图题与子图题同文时清空图题，杜绝重复。p75/p124 正常；p38 行内 `$\mathbf{\nabla}^{1}\mathbf{N}$`（应 N）与 p103 三元行内公式插入错位（“和参$S_{33}$数”，应“和$S_{33}$参数”）记入下轮 T11（行内公式用未涂白行文本对齐定位）；p187 `$f_{1M3}$`（应 `f_{IM3}`）为模型误识。验收 `output/round4-figfix`：p27 主图题一次且在两图之后、两个子图题各一次；p96/p124/p33/p235 与基线 diff 0。冻结 exe 精修 p27 40.4 s、MD 2,539 B（`build/qa/frozen-round4-p27-figfix`）。本轮 exe 已按“每两轮”规则重打并安装（见下），外部脚本 `pdf_page_m1.py` 已同步运行副本 `D6FDB855…`，提交 `795141f`。
- **抽样迭代（2026-12-08 第 5 轮）**：抽样页 73/74/91/135/225/226（seed 20261213，49.9/52.3/59.6/46.4/50.0/27.5 s）。p135 图 7.6 与图 7.7 两张左右并排、各自带主图题的独立插图被并成一个图区：主图题只挂第一张，图 7.6 标题丢失、第二张无题。修复（`pdf_page_m1.py`）：新增“并排独立插图按图挂题”后处理——多图图区若无子图题、且每张图正下方各有且只有一个横向重叠 ≥60% 的主图题（图题数=图数）时，拆成逐图图区各自挂题；存在 (a)/(b) 子图题或只有 1 个共享主图题时保持原行为。验收 `output/round5-figfix`：p135 两图各带“图 7.6 量热式功率计”“图 7.7 量热式功率计的工作原理”；回归 `output/round5-regress`：p27/p33/p96/p124/p235 与基线 diff 0。p225 表 11.5/11.6 结构正确但 OCR 残差（“频”缺“带”、“间隔”→“问隔”、“9KHZ~S0MHZ”、“HTS 型”、子表头拆行）为模型级，记下轮；p73/74/91 的 `\mathbf` 局部加粗、`|f_c` 残影等为模型级噪声。本轮 exe 无 src/spec 变更（外部脚本更新，二进制不变），安装版仍 `057EC6A9…0B50`；提交 `f22b889`，运行副本 `pdf_page_m1.py` 哈希 `8C74502F…`。
- **抽样迭代（2026-12-08 第 6 轮）**：抽样页 31/69/92/125/132/135（seed 20261215，30.7/14.5/57.0/53.2/26.8/45.4 s）。p125 表 6.3 的组表头两行（“当·个器件故障时输出功率的变化 /（假设无故障时的输出功率为 100W）”）在合并表头重识别时被整块压成乱码“……设不数的出功为”，下级子表头被拆成假数据行；p225 表 11.5/11.6 上轮结构问题仍在。修复（`table_ocr.py`）：① 表头多列同时多行、且所有续行都以括号开头时，按同格换行用 `<br>` 合并为一行，不再展开成假数据行（p225 表 11.6）；② 竖跨/横跨合并表头重新识别时按文本行切开逐行识别，不把多行块喂给单行识别器（p125 表 6.3）。验收 `output/round6-t125`：p125 组表头恢复为“当个器件故障时输出功率的变化<br>（假设无故障时的输出功率为100W）”并按两行表头结构输出，p225 表 11.5/11.6 结构正确；回归 `output/round6-regress2`：p17/p33/p96/p153/p214/p235 与基线 diff 0。残留（模型级，记下轮）：p125 “当·个”间隔号丢失、“-2.50DB”大小写、p225 字符错（“频”缺“带”、“问隔”、“9KHZ~S0MHZ”、“HTS 型”）、p31 子标题“够用原则”被截成“## 用”。本轮按“每两轮”规则重打并安装 exe（见下），提交 `9236b6b`、`d7f60cd`，运行副本 `table_ocr.py` 同步为 `7C01BFAC…`。

- **边界**：版面与 MFD 都未检出的行内符号仍丢失（括号内单字符、纯符号）；MFD 对行间是块级合并，只取 embedding；公式识别仍有错下标（如 `P_r→P_t`）；表格支持小角度倾斜校正与表内公式回填，但仍仅 T1 有线框规则表；单元格正文与 α/Ω 等纯符号 OCR 仍不稳；页眉页脚只标记不剔除、跨页段落不合并；图中公式/表格内公式不处理；行内公式位置已按未涂白 OCR 对齐修正（p168）；残留仅模型级样式（如 `\mathbf` 加粗、个别下标/括号形近误识）；整书精修 30–60 分钟量级；R5 冻结版未验；v0.1.4 安装包已重打。
- **许可**：整包 AGPL-3.0-or-later（EbookLib + PyMuPDF）；`packaging/THIRD_PARTY_NOTICES.md` 仍漏列 PyMuPDF/RapidOCR/onnxruntime/OpenCV/numpy 等，对外分发前补齐。MFD 模型卡 MIT，但权重派生自 AGPL-3.0 上游，需复核。
- **冻结基线（历史）**：`docs/基线-第15-25页-2026-12-04.md` 记录的是“R4 正文 OCR + 可选公式层 + R4T”旧架构的五维指标（11 页 31.1 s 仅 OCR；31/39/40.9 s 等）。其中公式层/R4T 已删除，该目录 `build/qa/baseline-current/` 保留作历史对照，**不得覆盖**；速读正文部分仍可作回归参考。

## 复验入口（本机）

```powershell
$py = 'F:\formatdesk\.venv\Scripts\python.exe'
$env:PYTHONPATH = (Resolve-Path src).Path
# 0) 上游对齐（0 漂移应通过；安装钩子后每次提交自动检查）
& $py -B packaging/check_upstream_alignment.py --strict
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

## 本机记录（2026-12-07，本地未推送）

- **本机分发版（2026-12-08 第 6 轮重建，当前）**：`F:\formatdesk\FormatDesk.exe` 13,224,031 B，SHA-256 `EBA20951AA299CC5415B2DD79725FEEED39525FA47D37A0B4530E8AA122FBC07`；来源 `build/package/v0.1.4-final/dist`，PyInstaller 6.22.3，46.8 s，构建于 HEAD `d7f60cd`。安装前备份 `FormatDesk.exe.prev-20261208d`（13,224,031 B，`057EC6A9…0B50`，HEAD 第 4 轮构建）。`_internal` 460 文件 / 504,964,541 B 与上一版一致，未重拷。冻结 `--worker` 冒烟：精修第 225 页 49.1 s、MD 1,867 B（表 11.5/11.6 正确）；精修第 125 页 54.9 s、MD 1,584 B（表 6.3 组表头 `<br>` 两行、子表头行正确）；速读第 125 页 3.6 s、MD 1,429 B（表格按纯文本行输出，未生成 GFM 表），均 exit 0、无警告。速读需要 OCR 的页面须在 `tools.ocr_model_dir` 指定模型目录，否则报“第 N 页需要 OCR，未找到全部模型”。


- **事故与回退**：会话中曾新增上游 v0.1.4 不存在的“图表精确切割”本地补丁（`a6d110b`：`detect_chart_regions.py`、`pdf_page_m1.py` 图表分支、表格改为 `figures/` 裁图引用），用户指出后已 `git revert a6d110b` → `567c4d7`，恢复官方行为：表格由 `table_ocr` 线框+单元格 OCR 重建为 GFM Markdown，不输出裁图。
- **同时回退**：`git revert 9ea6c20` → `2b0b5ef`（移除 `refine.py` 的图片复制与 `test_refine_refs.py`）；支持目录 `C:\Users\xywu\AppData\Local\FormatDesk\ocr-support` 的 `scripts/pdf_page_m1.py` 已恢复官方版本（45,905 B，SHA-256 `E4A50581…`，与官方 zip 差异仅 CRLF）。
- **冻结验证**：第 24 页精修 74.2 s、MD 1,647 B、GFM 表格（`| 温度/℃ | 温度系数$F_{t}$ |`），无 `![`/`figures/`/`<!-- chart`。

## 上游对齐机制（2026-12-07 起）

- **一句话**：`packaging/upstream_baseline.json` 冻结官方 v0.1.4 全部受控文件（77 个，LF 归一化 SHA-256）；任何未在 `packaging/upstream_local_patches.json` 登记的偏离都会被 `packaging/check_upstream_alignment.py --strict` 判为失败，并被 `.githooks/pre-commit` 阻止提交。
- **启用**：`powershell -ExecutionPolicy Bypass -File scripts/install-git-hooks.ps1 -Apply`（设置 `core.hooksPath=.githooks`；默认只打印命令）。
- **规则与提案模板**：`docs/UPSTREAM-POLICY.md`。
- **测试**：`tests/test_upstream_alignment.py`（基线一致、覆盖核心文件、白名单可追溯、官方脚本不含裁图标记）。
- **升级上游**：`python -B packaging/check_upstream_alignment.py --write-baseline --upstream-dir <解包目录> --version vX.Y.Z --source-zip <zip SHA-256>`，并在 HANDOFF 记录。



