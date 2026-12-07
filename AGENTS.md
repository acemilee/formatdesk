# 项目规则

工程过程文档统一放在 `docs/`。接手先读 [当前交接](docs/HANDOFF.md)，实施遵守 [PRD 的复用规则](docs/PRD.md#复用优先施工计划和开工要求)。本项目引用的原工具目录保持只读。

## 开源提交与发布规范

提交、tag、GitHub Release 与 README 必须遵守 [开源提交与 README 规范](docs/开源提交与README规范.md)。硬性要求：

1. **不直接推 `main`。** 功能、修复、文档走短分支 + Pull Request；功能/修复 PR 用 squash merge，发布分支用 fast-forward merge。
2. **提交信息用 Conventional Commits。** 格式为 `<type>(<scope>): <subject>`，type 用英文，摘要用中文动词开头；一个提交只做一件事。
3. **版本用 SemVer。** 版本号同步 `src/formatdesk/__init__.py`、`packaging/formatdesk.nsi`、`README.md`、`docs/HANDOFF.md`；tag 用 annotated tag `vX.Y.Z`。
4. **Release 标题只写版本号。** 如 `FormatDesk vX.Y.Z`；禁止在标题后加“（功能名/基线/首个版本）”等括号副标题，版本定位写进正文。
5. **Release 必须写清定位、变更、验收、安装、已知边界。** 上传 `setup.exe` 与 `.sha256`；CI 未通过不发布。
6. **README 必须可执行、可核对。** 写清项目是什么、当前状态、安装/快速开始、外部依赖、构建测试、已知限制、许可；版本号/文件名/哈希必须与 Release 一致。
7. **不提交构建产物和敏感数据。** `build/`、`output/`、`*.exe`、模型权重、样书 PDF、交接 zip、token/密钥一律不进 Git。
8. **发布前逐条过清单。** 使用规范文件第 8 节的发布清单，并在交付说明中报告版本、tag、提交、CI 和资产哈希。

## UI 设计规则

设计、修改或评审桌面 UI 与网页原型时，先读并使用 [unslop](<C:/Users/broccoli/.cc-switch/skills/unslop/SKILL.md>)（Damir Sokolovsky，CC BY 4.0）。若技能的通用建议与下列规则冲突，以本规则为准。交付前对照实际界面逐条检查。

1. **控制配色。** 底色和文字使用中性色，靠明暗对比突出主要操作。不使用渐变或发光效果。
2. **统一间距与圆角档位。** 间距和圆角只从项目统一定义的固定档位中选取。同类控件统一，组内紧凑，组间留白。
3. **左边缘对齐。** 同一类元素使用相同的左侧基准线，例如同列的标签、列表条目或区块标题。
4. **删除多余装饰。** 全界面使用同一套线性图标，去掉表情符号、感叹号和装饰性徽章。保留传达状态或操作所需的信息。
5. **圆角使用连续曲率。** 凡使用圆角，采用连续曲率轮廓（squircle），尺寸仍从固定档位中选取。不得用普通圆弧圆角替代。
