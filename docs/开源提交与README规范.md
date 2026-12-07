# 开源提交与 README 规范

本文件是 FormatDesk 的提交、版本、Release 和 README 规范。`AGENTS.md` 只保留硬性规则，本文件保留完整清单、示例和依据。两者冲突时，以 `AGENTS.md` 为准。

适用范围：所有进入 `https://github.com/acemilee/formatdesk` 的提交、tag、GitHub Release，以及仓库根 `README.md` 和对外文档。

## 1. 分支与合并

- `main` 始终保持可构建、可发布；不把未验证的实验代码直接放进 `main`。
- 禁止直接向 `main` 推送。功能、修复、文档都走短分支 + Pull Request。
- 分支命名：
  - `feat/<short-name>`：新功能
  - `fix/<short-name>`：缺陷修复
  - `docs/<short-name>`：文档
  - `refactor/<short-name>`、`test/<short-name>`、`ci/<short-name>`
  - `release/vX.Y.Z`：版本冻结与发布
  - `hotfix/vX.Y.Z`：已发布版本的热修复
- 功能/修复 PR 使用 **squash merge**，PR 标题必须符合 Conventional Commits，合并后成为 `main` 上的一条干净提交。
- 发布分支使用 **fast-forward merge**，保留发布提交和 tag 指向；不要 squash 发布分支。
- 合并前必须满足：
  - 本地相关测试通过；
  - GitHub Actions 的 `unit` job 通过；
  - 没有把 `build/`、`output/`、模型、EXE、样书 PDF 或密钥带进提交；
  - 变更说明、测试结果和已知风险写在 PR 描述里。

## 2. Commit message

采用 [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/)：

```text
<type>(<scope>): <subject>

<body>

<footer>
```

### 2.1 类型

| type | 用途 | 对应 SemVer |
|---|---|---|
| `feat` | 新功能 | MINOR |
| `fix` | 修复缺陷 | PATCH |
| `docs` | 文档 | 不升版 |
| `refactor` | 不改变行为的重构 | 不升版 |
| `perf` | 性能优化 | PATCH 或 MINOR |
| `test` | 测试 | 不升版 |
| `build` | 构建系统/依赖 | 不升版 |
| `ci` | CI 配置 | 不升版 |
| `chore` | 杂项维护 | 不升版 |
| `revert` | 回滚 | 按被回滚变更 |

`BREAKING CHANGE:` footer 或 type 后的 `!` 表示不兼容变更，对应 MAJOR。

### 2.2 标题

- 格式：`type(scope): 中文摘要`；scope 可省略。
- 摘要用动词开头，说明“做了什么”，不要只写“更新”“修改”“优化一下”。
- 不超过 50 个字符；结尾不加句号。
- 同一提交只做一件事；不要把格式化、重构、功能、文档混在一起。
- 示例：
  - `fix(table): 校正扫描页表格倾斜`
  - `feat(ocr): 增加表头下标回填`
  - `docs: 固化开源提交与 README 规范`
  - `ci: 补齐 Windows 测试依赖`
- 反例：
  - `更新`
  - `修复一些问题`
  - `feat: 增加表格倾斜校正、修复公式、更新文档和 CI`

### 2.3 正文与 footer

- 标题与正文之间空一行。
- 正文说明 **为什么** 改、影响范围、验证方式；不要复述 diff。
- 每行建议不超过 72 个字符。
- 关联 issue：`Refs: #123` 或 `Closes: #123`。
- 不兼容变更：

```text
feat(api)!: 调整任务请求字段

BREAKING CHANGE: `formula_images` 字段已移除，改用 `ocr_mode`。
```

### 2.4 提交前检查

- [ ] 提交是原子的，能单独回滚。
- [ ] 提交信息符合 `<type>(<scope>): <subject>`。
- [ ] 没有密钥、token、个人路径、调试输出。
- [ ] 没有 `build/`、`output/`、`*.exe`、模型权重、样书 PDF、转换结果。
- [ ] 相关测试已运行，结果写进正文或 PR。

## 3. 版本与 tag

采用 [Semantic Versioning 2.0.0](https://semver.org/)：

- `MAJOR.MINOR.PATCH`；`0.y.z` 表示初始开发，公开接口不保证稳定。
- 修复缺陷升 PATCH；向后兼容的新功能升 MINOR；不兼容变更升 MAJOR。
- tag 名统一为 `vX.Y.Z`；`v` 是 Git tag 前缀，语义版本本身是 `X.Y.Z`。
- 发布 tag 必须是 **annotated tag**，指向发布提交；不要用 lightweight tag。
- 已发布的 tag 视为不可变：不移动、不覆盖、不删除后重建。发现发布内容错误时，发新的 PATCH 版本。
- 发布前同步版本号：
  - [ ] `src/formatdesk/__init__.py` 的 `__version__`
  - [ ] `packaging/formatdesk.nsi` 的 `APP_VERSION`、`VIProductVersion`、`File /r` 源目录
  - [ ] `README.md` 的当前版本、安装包文件名和大小
  - [ ] `docs/HANDOFF.md` 的版本、EXE/安装包哈希
  - [ ] Release 标题、tag、安装包文件名三者一致

## 4. GitHub Release

### 4.1 标题

- 标题只写版本号：`vX.Y.Z` 或 `FormatDesk vX.Y.Z`。
- **禁止**在标题里追加“（表格倾斜校正基线）”“— 首个公开版本”之类的副标题。
- 版本定位、变更摘要、验收结果全部写在正文里。

### 4.2 正文结构

按“用户能读懂”的顺序组织，推荐：

```markdown
本版是 <一句话定位>。在 <上一版> 基础上，<最重要的 1–2 个变化>。

## 修复
- ...

## 新增
- ...

## 验收
| 项目 | 结果 |
|---|---|

## 安装
- 安装包、大小、SHA-256
- 安装方式、依赖说明

## 已知边界
- ...
```

规则：

- 使用 [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/) 的分类思路：新增、变更、修复、移除、安全；没有内容的分类不要留空。
- 写“用户能看到/会遇到什么”，不要粘贴 commit log。
- 必须写清安装包大小、SHA-256、是否需要管理员权限、是否内置模型。
- 必须写已知限制，不能把候选版写成质量通过版。
- 正文中的版本号、文件名、哈希必须和 tag/资产一致。
- 发布前确认 GitHub Actions 通过；不发布 CI 红的版本。

### 4.3 资产

- 二进制发布必须提供 `setup.exe` 和对应 `.sha256`。
- `.sha256` 内容格式：`<SHA256>  <文件名>`。
- 资产上传后核对 `size`、`digest`、`state=uploaded`。
- 不把构建中间产物、调试符号、模型权重作为 Release 资产，除非明确需要。

### 4.4 发布检查

- [ ] tag 是 annotated tag，指向预期的发布提交。
- [ ] CI 在 `main` 和 tag 上通过。
- [ ] Release 标题只有版本号。
- [ ] 正文有定位、变更、验收、安装、已知边界。
- [ ] 安装包与 `.sha256` 已上传，哈希一致。
- [ ] 本机安装/启动/卸载冒烟通过。
- [ ] Release 不是 draft，不是 prerelease，按需设为 latest。

## 5. README

README 要回答四个问题：**这是什么、为什么有用、怎么开始、去哪里求助**。参考 [Open Source Guides](https://opensource.guide/starting-a-project/) 和 [Make a README](https://www.makeareadme.com/)。

### 5.1 推荐结构

1. **项目名 + 一句话描述**：说明平台、核心能力和目标用户。
2. **状态提示**：当前版本、是否候选版、是否生产可用；候选版必须显眼标注。
3. **截图或演示**：桌面应用优先放一张真实界面图；没有截图时不要放假图。
4. **功能**：按用户任务列 3–7 条，不按代码模块列。
5. **环境要求**：操作系统、Python/运行时版本、外部工具、可选模型。
6. **安装**：Release 安装包路径、大小、校验方式；源码安装给出可复制命令。
7. **快速开始**：最短一条命令/一次操作，让新用户跑通。
8. **使用说明**：输入格式、输出格式、页码范围、精修/速读等关键选项。
9. **构建与测试**：可复制命令、测试前置条件、CI 状态。
10. **架构/目录**：只给理解项目所需的最小说明，详细内容链接 `docs/`。
11. **已知限制**：候选版、未支持格式、外部依赖、性能边界。
12. **贡献、安全、许可**：链接 `CONTRIBUTING.md`、`SECURITY.md`、`LICENSE`；没有的文件不要写死链接。

### 5.2 写作规则

- 命令必须可复制、可执行；写清工作目录和环境变量。
- 版本号、文件名、哈希、体积必须与当前 Release 一致。
- 中文为主；代码、路径、命令保持原文。
- 不写“很简单”“一键搞定”这类无法验证的话。
- 不堆徽章；只保留真实可用的 CI/Release 徽章。
- 不把长日志、完整变更记录塞进 README；链接到 `docs/` 或 Release。
- 候选版必须写“未达质量门槛”的具体数字，不只写“还在优化”。

### 5.3 README 检查

- [ ] 首屏能看懂项目做什么、当前能不能用。
- [ ] 有真实截图或明确的“暂无截图”。
- [ ] 安装命令和快速开始能直接跑。
- [ ] 外部依赖写全（Pandoc、XeLaTeX、Edge、OCR 工作区）。
- [ ] 当前版本、安装包名、哈希与 Release 一致。
- [ ] 已知限制和候选版状态写清楚。
- [ ] 许可、贡献、安全入口有效。

## 6. 仓库卫生

公开仓库至少具备：

- `LICENSE`：当前为 AGPL-3.0。
- `README.md`：按第 5 节。
- `CONTRIBUTING.md`：如何提 issue、PR、跑测试；没有时在 README 说明“暂不接受外部贡献”。
- `CODE_OF_CONDUCT.md`：采用 Contributor Covenant 或明确社区行为准则。
- `SECURITY.md`：漏洞报告方式，不要要求公开贴漏洞细节。
- `.github/ISSUE_TEMPLATE/`、`.github/pull_request_template.md`：降低沟通成本。
- `.github/workflows/`：至少一个可在 PR 上运行的测试 workflow。
- `.gitignore`：排除构建产物、输出、模型、EXE、样书 PDF、密钥。
- `CHANGELOG.md` 可选；若不建，GitHub Release + `docs/验收记录.md` 必须承担变更记录职责。

安全底线：

- 不提交 token、密码、私钥、个人绝对路径。
- 不在 issue/PR/日志里粘贴密钥或用户隐私数据。
- 发布前检查 `git status`、`git diff --cached`、Release 资产列表。

## 7. 本项目固定规则

- 工程过程文档统一放 `docs/`；接手先读 `docs/HANDOFF.md`。
- `AGENTS.md` 是代理必须遵守的硬规则；本文件是细化说明。
- Release 标题固定为 `FormatDesk vX.Y.Z`，只保留版本号。
- 安装包必须同时上传 `.sha256`；安装包不内置 Paddle 模型，精修依赖本机 `%LOCALAPPDATA%\FormatDesk\ocr-support`。
- 版本号必须同时改：`src/formatdesk/__init__.py`、`packaging/formatdesk.nsi`、`README.md`、`docs/HANDOFF.md`。
- 发布分支先推 `release/vX.Y.Z` 和 tag，CI 通过后再 ff-only 合并 `main`。
- 不把 `build/`、`output/`、`docs/FormatDesk-handover-*.zip`、样书 PDF、EXE 提交进 Git。
- 桌面 UI 仍遵守 `AGENTS.md` 的 5 条 UI 规则。

## 8. 发布前一页清单

```text
[ ] 版本号四处同步
[ ] 本地测试通过
[ ] CI 在分支和 tag 上通过
[ ] tag 为 annotated tag，指向发布提交
[ ] Release 标题只有 vX.Y.Z
[ ] 正文有定位/变更/验收/安装/已知边界
[ ] 安装包 + .sha256 已上传且哈希一致
[ ] 本机安装/启动/卸载冒烟通过
[ ] git status 干净，无 build/output/密钥
[ ] README 的版本、文件名、哈希已更新
```

## 9. 参考

- [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/)
- [Semantic Versioning 2.0.0](https://semver.org/)
- [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/)
- [GitHub Docs: About releases](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases)
- [GitHub Docs: About READMEs](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-readmes)
- [Open Source Guides: Starting an Open Source Project](https://opensource.guide/starting-a-project/)
- [Make a README](https://www.makeareadme.com/)
