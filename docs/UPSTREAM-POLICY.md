# 上游基线防漂移政策（UPSTREAM-POLICY）

本仓库以官方发布包为唯一基线。**任何本地改动都必须显式登记、可审查、可回退**，不允许“顺手实现一个上游没有的能力”。

## 规则

1. **先对齐，后改动。** 接到“对齐某版本”任务时，第一步只做对齐：记录上游 tag/commit/发布包 SHA-256，生成或校验 `packaging/upstream_baseline.json`，确认 `--strict` 通过后再谈其他需求。
2. **上游没有的能力不得默认加入。** 新增文件、改变既有行为（尤其是输出格式）、引入上游不存在的依赖，必须先提交变更提案并得到用户明确批准。
3. **本地改动逐条登记。** `packaging/upstream_local_patches.json` 的每条补丁必须含 `kind`、`path`、`reason`、`approved_by`、`date`、`commit`；缺字段视为未登记。
4. **提交信息区分类型。** 对齐/机制类用 `[meta]` 前缀，本地补丁用 `[local-patch]` 前缀并注明上游依据与影响；禁止把本地补丁混进“对齐基线”提交。
5. **发布前双闸门。** `python -B packaging/check_upstream_alignment.py --strict` 与 `python -m pytest tests/test_upstream_alignment.py -q` 必须同时通过，才允许重建 exe / 交付。
6. **升级基线需批准。** 只有用户明确要求升级到新版本时，才可用 `--write-baseline` 重写基线，并在 `docs/HANDOFF.md` 记录上游版本、发布包 SHA 与差异。

## 检查与钩子

```powershell
# 查看漂移（不阻断）
& 'F:\formatdesk\.venv\Scripts\python.exe' -B packaging\check_upstream_alignment.py

# 发布前严格检查（有未登记漂移即失败）
& 'F:\formatdesk\.venv\Scripts\python.exe' -B packaging\check_upstream_alignment.py --strict

# 安装提交钩子（会修改本仓库 .git/config 的 core.hooksPath，需本人执行）
powershell -ExecutionPolicy Bypass -File scripts\install-git-hooks.ps1 -Apply
```

## 变更提案模板（新增上游没有的能力前填写）

```
[变更提案] <一句话标题>
上游证据：v<版本>/<文件> 中不存在 <能力>（附 grep/文件清单）
目标行为：<输出/交互变化>
影响范围：<文件、产物、测试、exe、支持目录>
回退方式：<git revert / 删除文件 / 恢复脚本>
验收标准：<可测数字>
风险与许可：<体积、许可、性能>
申请人 / 批准人 / 日期：
```

## 事故复盘（2026-12-07）

本会话中在“对齐 v0.1.4”之后，未核对上游便新增了图表裁图本地补丁（`a6d110b`），并把支持目录与 exe 一并更新，导致输出与官方 v0.1.4 不符。已 `git revert`（`567c4d7`、`2b0b5ef`）并恢复官方脚本。本机制的第 1、2、3、5 条都能在提交前拦截该类问题。
