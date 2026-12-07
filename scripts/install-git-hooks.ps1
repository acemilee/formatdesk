<#
.SYNOPSIS
    安装“上游对齐”提交钩子。

.DESCRIPTION
    将本仓库的 core.hooksPath 指向 .githooks，使每次 git commit 前运行
    packaging/check_upstream_alignment.py --strict；有未登记的上游基线漂移时阻止提交。

    默认只打印将要执行的命令；加 -Apply 才真正修改 .git/config（core.hooksPath）。
#>
param([switch]$Apply)

$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$hook = Join-Path $repo '.githooks\pre-commit'

if (-not (Test-Path $hook)) {
    Write-Error "缺少钩子文件：$hook"
    exit 1
}

$current = (& git -C $repo config --get core.hooksPath) 2>$null
Write-Host "仓库：$repo"
Write-Host "当前 core.hooksPath：$(if ($current) { $current } else { '(未设置)' })"

if (-not $Apply) {
    Write-Host "未做修改。执行以下命令启用："
    Write-Host "  powershell -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Apply"
    exit 0
}

& git -C $repo config core.hooksPath .githooks
if ($LASTEXITCODE -ne 0) {
    Write-Error "设置 core.hooksPath 失败"
    exit 1
}

Write-Host "已启用：core.hooksPath = .githooks（每次提交前检查上游基线漂移）"
Write-Host "停用：git -C `"$repo`" config --unset core.hooksPath"
