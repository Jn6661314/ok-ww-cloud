#Requires -Version 5.1
<#
    ok-ww stealth 启动器（v2：独立框架版）
    -------------------------------------
    运行顺序：定位安装 → 部署 stealthfw（只新增文件）→ 构建影子运行时
              → 检测面预检 → 从影子宿主启动 ok-ww

    用法：
      Run-OkWW.cmd                     双击即可（会自动提权）
      Run-OkWW.cmd -Yes                预检有暴露项也照常启动
      Run-OkWW.cmd -SkipCheck          跳过预检，直接启动
      Run-OkWW.cmd -NoLaunch           只部署 + 预检，不启动
      Run-OkWW.cmd -Target "D:\ok-ww"  指定安装目录
      Run-OkWW.cmd -Restore            把框架还原为原版（卸掉本框架）

    安装目录不在默认位置时，把路径写进本目录 install.txt（一行纯路径）。
#>
[CmdletBinding()]
param(
    [string]$Target = '',
    [switch]$Yes,
    [switch]$SkipCheck,
    [switch]$NoLaunch,
    [switch]$Restore
)

$ErrorActionPreference = 'Stop'
$patchRoot = Split-Path -Parent $MyInvocation.MyCommand.Path

function Write-Step($text) { Write-Host "== $text ==" -ForegroundColor Cyan }
function Write-Ok($text)   { Write-Host "   [ok]   $text" -ForegroundColor Green }
function Write-Skip($text) { Write-Host "   [--]   $text" -ForegroundColor DarkGray }
function Write-Warn($text) { Write-Host "   [warn] $text" -ForegroundColor Yellow }
function Write-Bad($text)  { Write-Host "   [fail] $text" -ForegroundColor Red }

Write-Host ''
Write-Host '  ok-ww stealth 启动器  v2 (独立框架)' -ForegroundColor White
Write-Host '  -------------------------------------------' -ForegroundColor DarkGray

function Resolve-Target {
    if ($Target) {
        if (-not (Test-Path $Target)) { throw "指定的安装目录不存在：$Target" }
        return (Resolve-Path $Target).Path
    }
    $local = Join-Path (Split-Path -Parent $patchRoot) 'ok-ww'
    if (Test-Path (Join-Path $local 'data\apps\ok-ww\working\main.py')) {
        return (Resolve-Path $local).Path
    }
    $cache = Join-Path $patchRoot 'install.txt'
    if (Test-Path $cache) {
        $saved = (Get-Content $cache -Raw).Trim().Trim('"')
        if ($saved -and -not [IO.Path]::IsPathRooted($saved)) { $saved = Join-Path $patchRoot $saved }
        if ($saved -and (Test-Path (Join-Path $saved 'data\apps\ok-ww\working\main.py'))) { return (Resolve-Path $saved).Path }
        Write-Warn 'install.txt 里的路径已失效，改为自动查找'
    }
    foreach ($candidate in @(
        (Join-Path $env:USERPROFILE 'Desktop\ok-ww'),
        (Join-Path $env:USERPROFILE 'ok-ww'),
        'C:\ok-ww', 'D:\ok-ww', 'D:\games\ok-ww', 'E:\ok-ww',
        (Join-Path $env:ProgramFiles 'ok-ww'),
        (Join-Path ${env:ProgramFiles(x86)} 'ok-ww'))) {
        if ($candidate -and (Test-Path (Join-Path $candidate 'data\apps\ok-ww\working\main.py'))) {
            return (Resolve-Path $candidate).Path
        }
    }
    throw "没找到 ok-ww 安装目录。请用 -Target 指定，或把路径写进：$patchRoot\install.txt"
}

Write-Step '定位安装目录'
$install  = Resolve-Target
$working  = Join-Path $install 'data\apps\ok-ww\working'
$python   = Join-Path $install 'data\apps\ok-ww\python\python.exe'
$launch   = Join-Path $working 'stealth_launch.cmd'
$stateTxt = Join-Path $working 'stealth_shadow.txt'
Write-Ok $install

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if ($isAdmin) { Write-Ok '管理员权限（注入输入必需）' }
elseif (-not $Yes) {
    Write-Bad '当前不是管理员：ok-ww 注入输入会失败，请用 Run-OkWW.cmd 启动（会自动提权）'
    exit 2
}

if ($Restore) {
    Write-Step '还原框架为原版'
    & (Join-Path $patchRoot 'apply.ps1') -Target $install -RestoreOnly
    exit 0
}

Write-Step '检查 stealthfw 框架'
$fwInit = Join-Path $working 'stealthfw\__init__.py'
if (Test-Path $fwInit) {
    Write-Ok 'stealthfw 已在安装目录'
} else {
    Write-Warn '未部署，正在把 files\ 复制进安装目录（只新增，不覆盖框架文件）'
    & (Join-Path $patchRoot 'apply.ps1') -Target $install | Out-Host
    if (-not (Test-Path $fwInit)) { throw '部署失败：stealthfw 包没有出现' }
}

Write-Step '检查影子运行时'
$buildLog = Join-Path (Split-Path -Parent $patchRoot) 'stealth_build.log'

function Read-Shadow {
    if (-not (Test-Path -LiteralPath $stateTxt)) { return $null }
    $lines = @(Get-Content -LiteralPath $stateTxt -Encoding UTF8)
    if ($lines.Count -lt 3) { return $null }
    return [pscustomobject]@{ Host = $lines[0]; Loader = $lines[1]; App = $lines[2] }
}
function Test-Shadow($item) {
    # 注意：这里不能用 Test-Path —— 断链的目录联接在 FileSystem 提供程序里
    # 仍然是「存在」的，Test-Path 会返回 True，于是启动器以为好了、其实一启动就崩。
    # .NET 的 Directory.Exists 对断链返回 False，才是我们想要的判断。
    if (-not $item) { return $false }
    if (-not [IO.File]::Exists($item.Host)) { return $false }
    if (-not [IO.File]::Exists($item.Loader)) { return $false }
    if (-not [IO.Directory]::Exists($item.App)) { return $false }
    if (-not [IO.File]::Exists($launch)) { return $false }
    return $true
}
function Invoke-FramePython {
    # 这里必须把 ErrorActionPreference 临时调成 Continue：
    # 子进程往 stderr 写东西时，PS 5.1 在 Stop 模式下会抛 NativeCommandError
    # 当作**终止性错误**，脚本当场退出（以前的表现就是 "exit code 1" 一行，
    # 后面的兜底逻辑一步都没跑）。原代码就是这么被自己噎死的。
    # 另外必须在 working 目录下执行：stealthfw 包就在那里，换个目录 -m 找不到模块。
    param([string[]]$Arguments)
    $lines = @()
    $code = -1
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    Push-Location $working
    try {
        $lines = @(& $python @Arguments 2>&1 | ForEach-Object { "$_" })
        $code = $LASTEXITCODE
    } catch {
        $lines = @("无法运行 python.exe：$($_.Exception.Message)")
    } finally {
        Pop-Location
        $ErrorActionPreference = $previous
    }
    return [pscustomobject]@{ Code = $code; Lines = $lines }
}

# 每次启动都核对一遍影子。链接都对时它什么都不做（不复制、不重建）；
# 整包改名/搬家之后，影子里的旧链接会指到已经不存在的目录（或者搬家前那份），
# 这一步当场改指 —— 不需要用户再去 %LOCALAPPDATA% 里手动删目录。
$repair = Invoke-FramePython @('-m', 'stealthfw', 'repair')
$shadow = Read-Shadow
$ready = ($repair.Code -eq 0) -and (Test-Shadow $shadow)
if (-not $ready) {
    Write-Warn "第一次没通过（python 退出码 $($repair.Code)），改用强制重建再试一次"
    $repair = Invoke-FramePython @('-m', 'stealthfw', 'repair', '--force')
    $shadow = Read-Shadow
    $ready = ($repair.Code -eq 0) -and (Test-Shadow $shadow)
}
if ($ready) {
    Write-Ok "宿主 $($shadow.Host)"
    # 宿主 exe 中性化后（版本资源换成系统 conhost 身份）与原版 pythonw 哈希不再
    # 一致，为对冲杀软按哈希误删，把影子目录加进 Defender 排除项。仅对 Defender
    # 生效（第三方杀软无法也不应自动改配置）；失败不阻断启动。
    $shadowRoot = Split-Path -Parent $shadow.Host
    try {
        $existing = @()
        try {
            $existing = @((Get-MpPreference -ErrorAction Stop).ExclusionPath)
        } catch { }
        if ($existing -notcontains $shadowRoot) {
            Add-MpPreference -ExclusionPath $shadowRoot -ErrorAction Stop
            Write-Ok "Defender 排除项：$shadowRoot"
        } else {
            Write-Ok "Defender 排除项已存在：$shadowRoot"
        }
    } catch {
        Write-Warn "Defender 排除项未能添加（不影响启动）：$($_.Exception.Message)"
    }
} else {
    Write-Bad "影子运行时没建好（python 退出码 $($repair.Code)）。真实输出："
    $repair.Lines | Select-Object -First 30 | ForEach-Object { Write-Host "   $_" -ForegroundColor DarkGray }
    @("repair exit=$($repair.Code)", "install=$install", "working=$working") + $repair.Lines |
        Set-Content $buildLog -Encoding UTF8
    Write-Host ''
    Write-Host '   排查顺序（按可能性从高到低）：' -ForegroundColor White
    Write-Host '   1. 杀毒软件/安全卫士拦了创建链接或写 %LOCALAPPDATA%，把整个目录加排除项再双击'
    Write-Host '   2. 路径里有中文或空格 —— 换到纯英文无空格路径（例如 D:\OKWW-GB）'
    Write-Host '   3. 硬盘满了或者只剩很少空间（链接布局几乎不占空间；链接建不出来退化成真复制时需要约 700MB）'
    Write-Host '   4. 之前手工改过 %LOCALAPPDATA% 里的影子目录 —— 直接删掉它再双击'
    Write-Host "   完整日志：$buildLog" -ForegroundColor DarkGray
    Write-Host ''
    exit 4
}


if ($SkipCheck) {
    Write-Step '预检已跳过（-SkipCheck）'
} else {
    # $ready 为 false 时上面已 exit 4，走到这里必然有可用影子运行时
    Write-Step '检测面预检'
    $reportFile = Join-Path $env:TEMP ('~' + [guid]::NewGuid().ToString('N').Substring(0, 8) + '.json')
    try {
        Start-Process -FilePath $shadow.Host -ArgumentList @('-m', 'stealthfw', 'selfcheck', '--json', '--out', "`"$reportFile`"") -WorkingDirectory $working -WindowStyle Hidden -Wait -ErrorAction Stop
    } catch {
        Write-Warn "自检进程未能启动：$($_.Exception.Message)"
    }
    if (-not (Test-Path $reportFile)) {
        Write-Warn '预检没有产出报告（可加 -SkipCheck 跳过）'
    } else {
        $report = Get-Content $reportFile -Raw -Encoding UTF8 | ConvertFrom-Json
        Remove-Item $reportFile -Force -ErrorAction SilentlyContinue
        foreach ($check in $report.checks) {
            $line = '{0,-20} {1}' -f $check.name, $check.detail
            if ($check.ok) { Write-Ok $line } else { Write-Bad $line }
        }
        $failures = @($report.failures)
        if ($failures.Count -eq 0) {
            Write-Ok '全部检测面已收敛：没有稳定特征暴露'
        } else {
            Write-Bad "仍有 $($failures.Count) 项暴露（见上）"
            if (-not $Yes) {
                $answer = Read-Host '   仍要继续启动吗？(y/N)'
                if ($answer -ne 'y' -and $answer -ne 'Y') { Write-Host '   已取消。' -ForegroundColor Yellow; exit 3 }
            }
        }
        $ace = ($report.checks | Where-Object { $_.name -eq 'anti_cheat_present' }).detail
        if ($ace) { Write-Host "   ACE 状态：$ace" -ForegroundColor DarkGray }
    }
}

if ($NoLaunch) {
    Write-Step '仅预检模式（-NoLaunch），不启动'
    Write-Host "   手动启动：$launch"
    exit 0
}

Write-Step '启动 ok-ww'
Start-Process -FilePath $launch -WorkingDirectory $working -WindowStyle Hidden
Start-Sleep -Seconds 4
$proc = Get-Process -Name (([IO.Path]::GetFileNameWithoutExtension($shadow.Host))) -ErrorAction SilentlyContinue | Select-Object -First 1
if ($proc) {
    Write-Ok "进程已启动：$($proc.ProcessName).exe  (PID $($proc.Id))"
    Write-Host "   进程路径：$($proc.Path)" -ForegroundColor DarkGray
    Write-Host "   窗口标题：$(if ($proc.MainWindowTitle) { $proc.MainWindowTitle } else { '（初始化中）' })" -ForegroundColor DarkGray
} else {
    Write-Warn '启动命令已发出，但还没看到进程；稍等几秒'
}

Write-Host ''
Write-Host '  接下来：' -ForegroundColor White
Write-Host '   1. 在 ok-ww 窗口点“开始”——它会自己启动鸣潮'
Write-Host '   2. 输入后端已是 StealthPostMessage（syscall 直发 + 抖动），无需手动切换'
Write-Host '   3. 覆盖层不参与截屏，游戏侧截不到绘制框'
Write-Host '   4. 建议先用可抛弃账号跑一遍日常，确认流程正常再上正号'
Write-Host ''
Write-Host '  注意：内核加载回调 / 内存字符串 / 行为统计这三层，客户端伪装覆盖不到。' -ForegroundColor DarkYellow
Write-Host '        本框架能去掉黑名单式命中，不能保证不封号。' -ForegroundColor DarkYellow
Write-Host ''
exit 0
