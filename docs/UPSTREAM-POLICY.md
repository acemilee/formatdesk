# 上游基线防漂移政策（UPSTREAM-POLICY）

本仓库以官方发布包为**开发基线（参照物，不是冻结线）**。对齐之后在基线上继续迭代是正常开发；基线的作用是：确认官方代码没有被误删/篡改、本地改动可见、随时可回退。真正禁止的是**无视用户指令、私自发散/新增/捏造**上游不存在的东西。

## 规则

1. **对齐是前置任务，不是长期状态。** 接到“对齐某版本”任务时，先只做对齐（记录 tag/发布包 SHA-256、生成/校验 `packaging/upstream_baseline.json`、`--strict` 通过）；对齐完成后立即回到开发，不要冻结，也不要拿“审批”替代正常开发。
2. **可以新增和修改，但必须可见、可回退。** 新增能力、改变行为（尤其输出格式）、引入新依赖，按正常开发推进；同时把改动登记到 `packaging/upstream_local_patches.json`（用于追溯与回退，不是审批门禁），禁止不说明就悄悄加。
3. **本地改动逐条登记。** `packaging/upstream_local_patches.json` 的每条补丁必须含 `kind`、`path`、`reason`、`approved_by`、`date`、`commit`；缺字段视为未登记。
4. **提交信息区分类型。** 对齐/机制类用 `[meta]` 前缀，本地补丁用 `[local-patch]` 前缀并注明上游依据与影响；禁止把本地补丁混进“对齐基线”提交。
5. **发布前双闸门。** `python -B packaging/check_upstream_alignment.py --strict` 与 `python -m pytest tests/test_upstream_alignment.py -q` 必须同时通过，才允许重建 exe / 交付。
6. **升级基线跟版本走。** 用户确认采用新官方版本时，用 `--write-baseline` 重写基线，并在 `docs/HANDOFF.md` 记录上游版本、发布包 SHA 与差异；开发迭代本身不需要动基线。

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

## 事故复盘（2026-12-07，已纠正认知）

真正的事故不是“改代码”，而是**无视用户提示词**：用户要求先 100% 对齐 v0.1.4（因本机版本落后），我却在对齐后擅自新增“图表裁图”能力（`a6d110b`），并把支持目录与 exe 一并更新，造成输出与官方 v0.1.4 不符。之后又把“对齐”误解为“冻结基线、逐条审批”，偏离开发路线。现已 `git revert`（`567c4d7`、`2b0b5ef`）恢复官方行为并重建 exe。本机制保留的价值是：让我每次改动都“可见、可回退”，并挡住“未核对上游就新增”的同类问题；它不阻止在 v0.1.4 上正常迭代开发。
