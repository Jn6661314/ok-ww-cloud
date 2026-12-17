#Requires -Version 5.1
<#
    部署 / 还原 stealthfw 框架。

    用法：
      powershell -ExecutionPolicy Bypass -File apply.ps1                     # 部署 + 建影子
      powershell -ExecutionPolicy Bypass -File apply.ps1 -Target "D:\ok-ww"
      powershell -ExecutionPolicy Bypass -File apply.ps1 -SkipShadow          # 只复制文件
      powershell -ExecutionPolicy Bypass -File apply.ps1 -RestoreOnly         # 只还原框架
      powershell -ExecutionPolicy Bypass -File apply.ps1 -RestoreOnly -Purge  # 还原并删掉本框架

    安全策略：部署只做新增/覆盖我们自己的文件，从不删除目标目录里的其他文件；
              还原使用 restore\ 下的原版文件覆盖回去。
#>
[CmdletBinding()]
param(
    [string]$Target = '',
    [switch]$SkipShadow,
    [switch]$RestoreOnly,
    [switch]$Purge
)

$ErrorActionPreference = 'Stop'
$patchRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$filesRoot = Join-Path $patchRoot 'files'
$restoreRoot = Join-Path $patchRoot 'restore'
# OKWWGB_LOCAL_TARGET
if (-not $Target) {
    $Target = Join-Path (Split-Path -Parent $patchRoot) 'ok-ww'
    if (-not (Test-Path $Target)) { throw '找不到同级别的 ok-ww 目录，请用 -Target 指定安装目录' }
}

function Write-Step($text) { Write-Host "== $text ==" -ForegroundColor Cyan }
function Write-Ok($text)   { Write-Host "   [ok]   $text" -ForegroundColor Green }
function Write-Warn($text) { Write-Host "   [warn] $text" -ForegroundColor Yellow }

if (-not (Test-Path $Target)) { throw "目标目录不存在：$Target" }
foreach ($marker in @('data\apps\ok-ww\working\main.py', 'data\apps\ok-ww\python\python.exe')) {
    if (-not (Test-Path (Join-Path $Target $marker))) {
        throw "目标不像 ok-ww 安装目录（缺少 $marker）：$Target"
    }
}
$working = Join-Path $Target 'data\apps\ok-ww\working'
$python = Join-Path $Target 'data\apps\ok-ww\python\python.exe'

function Copy-Tree($source, $root) {
    $count = 0
    Get-ChildItem $source -Recurse -File | ForEach-Object {
        $relative = $_.FullName.Substring($source.Length).TrimStart('\')
        $destination = Join-Path $root $relative
        $folder = Split-Path $destination -Parent
        if (-not (Test-Path $folder)) { New-Item -ItemType Directory -Path $folder -Force | Out-Null }
        Copy-Item -LiteralPath $_.FullName -Destination $destination -Force
        $count++
    }
    return $count
}

# ---------------------------------------------------------------- 还原
if ($RestoreOnly) {
    Write-Step '还原框架文件为原版'
    if (-not (Test-Path $restoreRoot)) { throw "缺少 restore\ 目录：$restoreRoot" }
    $n = Copy-Tree $restoreRoot $Target
    Write-Ok "已还原 $n 个原版文件"
    if ($Purge) {
        Write-Step '移除本框架文件'
        foreach ($path in @(
            (Join-Path $working 'stealth_main.py'),
            (Join-Path $working 'stealthfw'),
            (Join-Path $working 'stealth_launch.cmd'),
            (Join-Path $working 'stealth_shadow.txt'),
            (Join-Path $working 'stealth.json'))) {
            if (Test-Path $path) {
                Remove-Item $path -Recurse -Force
                Write-Ok "removed $path"
            }
        }
        Write-Warn '影子运行时目录仍在 %LOCALAPPDATA%\Programs 下，可手动清理'
    }
    Write-Host ''
    Write-Host "  现在可以用原版启动：$(Join-Path $Target 'ok-ww.cmd')" -ForegroundColor Green
    exit 0
}

# ---------------------------------------------------------------- 部署
Write-Step '部署 stealthfw（只新增文件，不改框架）'
$copied = Copy-Tree $filesRoot $Target
Write-Ok "$copied 个文件已就位"

# 清掉可能过期的字节码（我们自己文件的）
Get-ChildItem (Join-Path $working 'stealthfw') -Recurse -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue |
    ForEach-Object { Remove-Item $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }

if (-not $SkipShadow) {
    Write-Step '构建影子运行时'
    Push-Location $working
    try {
        & $python -m stealthfw prepare --force
        if ($LASTEXITCODE -ne 0) { throw "stealthfw prepare 失败（exit=$LASTEXITCODE）" }
    } finally {
        Pop-Location
    }
}

Write-Step '完成'
$stateFile = Join-Path $working 'stealth_shadow.txt'
if (Test-Path $stateFile) {
    $lines = Get-Content $stateFile
    Write-Ok "影子宿主: $($lines[0])"
    Write-Ok "加载器  : $($lines[1])"
    Write-Ok "应用目录: $($lines[2])"
}
Write-Host ''
Write-Host "  启动：$(Join-Path $patchRoot 'Run-OkWW.cmd')   或   $(Join-Path $working 'stealth_launch.cmd')" -ForegroundColor Green