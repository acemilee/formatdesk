#requires -Version 7.0
<#
.SYNOPSIS
在另一台 Windows 主机上重建 OCR 支持目录（精修档依赖）。

.DESCRIPTION
- 用 uv 创建 envs/{tools,paddle,rapidocr}（Python 3.12），按 dependencies/requirements-ocr-*.txt 安装依赖
- 把 packaging/ocr_chain 的 scripts 与 src/ocr_hub 复制到支持目录
- 下载并校验 Pix2Text MFD ONNX（约 76.6 MB）
- PaddleX 模型（约 1.1 GB）在首次精修时自动下载，或手动复制 models/paddlex
- 超分模型 models/sr 需按 dependencies/models.txt 获取（可从已有机器复制）

.EXAMPLE
pwsh -File dependencies\bootstrap-ocr-support.ps1 -SupportDir F:\formatdesk\ocr-support -RepoRoot F:\formatdesk\formatdesk
pwsh -File dependencies\bootstrap-ocr-support.ps1 -SupportDir D:\ocr-support -RepoRoot . -DryRun
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$SupportDir,
    [Parameter(Mandatory = $true)][string]$RepoRoot,
    [string]$PythonVersion = "3.12",
    [string]$SrSourceDir = "",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

function Write-Step([string]$Text) { Write-Host "==> $Text" -ForegroundColor Cyan }
function Write-Warn([string]$Text) { Write-Host "[warn] $Text" -ForegroundColor Yellow }

$SupportDir = [IO.Path]::GetFullPath($SupportDir)
$RepoRoot = [IO.Path]::GetFullPath($RepoRoot)
$ChainRoot = Join-Path $RepoRoot "packaging\ocr_chain"
$DepRoot = Join-Path $RepoRoot "dependencies"

if (-not (Test-Path (Join-Path $ChainRoot "scripts\pdf_page_m1.py"))) {
    throw "找不到 $ChainRoot\scripts\pdf_page_m1.py，请确认 RepoRoot 指向源码仓库根目录。"
}

$envs = @(
    @{ Name = "tools"; Requirements = "requirements-ocr-tools.txt" },
    @{ Name = "paddle"; Requirements = "requirements-ocr-paddle.txt" },
    @{ Name = "rapidocr"; Requirements = "requirements-ocr-rapidocr.txt" }
)

$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv) { throw "未找到 uv。请先安装：winget install --id=astral-sh.uv -e，或 irm https://astral.sh/uv/install.ps1 | iex" }

if ($DryRun) {
    Write-Step "[DryRun] uv = $uv"
    foreach ($e in $envs) {
        Write-Host ("  将创建 venv: {0}\envs\{1}" -f $SupportDir, $e.Name)
        Write-Host ("  将安装: dependencies\{0}" -f $e.Requirements)
    }
    Write-Host "  将复制: $ChainRoot\scripts -> $SupportDir\scripts"
    Write-Host "  将复制: $ChainRoot\src\ocr_hub -> $SupportDir\src\ocr_hub"
    Write-Host "  将下载: pix2text-mfd-1.5.onnx -> $SupportDir\models\pix2text-mfd-1.5"
    if ($SrSourceDir) { Write-Host "  将复制超分模型: $SrSourceDir -> $SupportDir\models\sr" }
    Write-Host "完成（未执行任何变更）。"
    exit 0
}

New-Item -ItemType Directory -Force (Join-Path $SupportDir "envs") | Out-Null
New-Item -ItemType Directory -Force (Join-Path $SupportDir "scripts") | Out-Null
New-Item -ItemType Directory -Force (Join-Path $SupportDir "src") | Out-Null
New-Item -ItemType Directory -Force (Join-Path $SupportDir "models") | Out-Null

foreach ($e in $envs) {
    $venv = Join-Path $SupportDir ("envs\" + $e.Name)
    $python = Join-Path $venv "Scripts\python.exe"
    if (-not (Test-Path $python)) {
        Write-Step ("创建 venv: {0} (Python {1})" -f $e.Name, $PythonVersion)
        & $uv venv --python $PythonVersion $venv
        if ($LASTEXITCODE -ne 0) { throw "uv venv 失败：$($e.Name)" }
    }
    $req = Join-Path $DepRoot $e.Requirements
    Write-Step ("安装依赖: {0}" -f $e.Name)
    & $uv pip install --python $python -r $req
    if ($LASTEXITCODE -ne 0) { throw "依赖安装失败：$($e.Name)，可重试一次；仍失败请检查网络/PyPI 镜像" }
}

Write-Step "复制链路脚本与 ocr_hub"
robocopy (Join-Path $ChainRoot "scripts") (Join-Path $SupportDir "scripts") /E /NFL /NDL /NJH /NJS /NP | Out-Null
robocopy (Join-Path $ChainRoot "src\ocr_hub") (Join-Path $SupportDir "src\ocr_hub") /E /XD __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy 复制失败（退出码 $LASTEXITCODE）" }

$mfdDir = Join-Path $SupportDir "models\pix2text-mfd-1.5"
$mfdFile = Join-Path $mfdDir "pix2text-mfd-1.5.onnx"
$mfdSha = "40D4FC852D99BCBF25A9478897D2F49FBBB8F7FDD6569C088CD1C31386293BD7"
if (-not (Test-Path $mfdFile)) {
    New-Item -ItemType Directory -Force $mfdDir | Out-Null
    Write-Step "下载 MFD 模型（76.6 MB）"
    $url = "https://hf-mirror.com/breezedeus/pix2text-mfd-1.5/resolve/main/pix2text-mfd-1.5.onnx"
    Invoke-WebRequest -Uri $url -OutFile $mfdFile -TimeoutSec 900
}
$got = (Get-FileHash $mfdFile -Algorithm SHA256).Hash
if ($got -ne $mfdSha) { throw "MFD 校验失败：期望 $mfdSha，实际 $got。请删除 $mfdFile 后重试。" }
Write-Host "MFD 校验通过。" -ForegroundColor Green

if ($SrSourceDir) {
    Write-Step "复制超分模型"
    robocopy $SrSourceDir (Join-Path $SupportDir "models\sr") /E /NFL /NDL /NJH /NJS /NP | Out-Null
}
else {
    Write-Warn ("models\sr 未提供来源。请按 dependencies\models.txt 下载 ESPCN_x3.pb 等，或加 -SrSourceDir 指向已有工作区的 models\sr。")
}

Write-Step "完成。后续步骤："
Write-Host "  1) 设置环境变量后启动程序（或把 ocr-support 放在 exe 同目录）："
Write-Host ("     `$env:FORMATDESK_OCR_SUPPORT = '{0}'" -f $SupportDir)
Write-Host "  2) 首次精修会自动下载 PaddleX 模型（约 1.1 GB，需联网；离线请先预热 models\paddlex）"
Write-Host "  3) 验证：按 docs\NEW-MACHINE.md 的“验证”一节跑第 19 页精修"
