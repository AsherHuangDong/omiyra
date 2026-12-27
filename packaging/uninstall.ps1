# 己间 OMIYRA · 卸载器（默认保留数据）
#
# 默认行为：
#   - 结束正在运行的程序
#   - 删桌面与开始菜单的 OMIYRA 快捷方式
#   - 删两个计划任务（需要管理员；删不掉就提示，不假装成功）
#   - 删程序文件（exe / _internal / assets / packaging / 文档），保留数据
#   - 删卸载登记
#
# `-PurgeData` 才会连数据一起删（清单、索引、备份、日志）。
# 为什么默认保留：清单是用户手写了几十条的成果，索引库里有对账信息，
# 卸个软件就抹掉这些没有任何好处。
#
# 用法：
#   pwsh -File uninstall.ps1
#   pwsh -File uninstall.ps1 -PurgeData
#   pwsh -File uninstall.ps1 -WhatIf
param(
    [switch]$PurgeData,
    [switch]$WhatIf
)

$ErrorActionPreference = 'Stop'
# 脚本在 <安装目录>\packaging 下
$InstallDir = Split-Path -Parent $PSScriptRoot
if (-not $InstallDir) { $InstallDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path) }

# ---------------------------------------------------------------- 护栏：必须在真装目录里跑
# 这份脚本会递归删目录。以前从项目根的 packaging\ 里跑过一次 -WhatIf，
# 它把"项目根"当成了安装目录（幸好 WhatIf 挡住了）。护栏加在删任何东西之前：
#   1) 目录里必须有 OMIYRA.exe 和 _internal（源码目录没有）
#   2) 登记表里的 InstallLocation 若存在，必须和当前目录一致
$regKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\OMIYRA'
if (-not (Test-Path -LiteralPath (Join-Path $InstallDir 'OMIYRA.exe'))) {
    throw "这不是安装目录（找不到 OMIYRA.exe）：$InstallDir`n卸载器只能从 <安装目录>\packaging 里运行。"
}
if (-not (Test-Path -LiteralPath (Join-Path $InstallDir '_internal'))) {
    throw "安装目录不完整（找不到 _internal）：$InstallDir"
}
if (Test-Path $regKey) {
    $registered = (Get-ItemProperty -Path $regKey -ErrorAction SilentlyContinue).InstallLocation
    if ($registered) {
        $a = [System.IO.Path]::GetFullPath($registered).TrimEnd('\')
        $b = [System.IO.Path]::GetFullPath($InstallDir).TrimEnd('\')
        if ($a -ne $b) {
            throw "登记表里的安装位置是 $a，当前脚本在 $b。为避免误删，先确认后再手动指定。"
        }
    }
}

function Say([string]$m) { Write-Host $m }
function Step([string]$m) { Write-Host "  · $m" }

$DATA_FILES = @('watchlist.json', 'state.json', 'library.db', 'inspect.json', 'diag.txt')
$DATA_DIRS = @('backups', 'logs')
$APP_ITEMS = @('OMIYRA.exe', '_internal', 'assets', 'packaging')

Say "己间 OMIYRA 卸载"
Say "  安装目录：$InstallDir"
if ($WhatIf) { Say "  模式：-WhatIf（只打印）" }
if ($PurgeData) { Write-Host "  ! 已指定 -PurgeData：清单与索引也会被删除" -ForegroundColor Yellow }

# 1) 停程序
Say "[1/5] 结束正在运行的程序"
if ($WhatIf) {
    Step "[WHATIF] Stop-Process OMIYRA"
} else {
    $procs = Get-Process OMIYRA -ErrorAction SilentlyContinue
    if ($procs) { $procs | Stop-Process -Force; Step "已结束 $($procs.Count) 个进程" }
    else { Step "没有在运行" }
}

# 2) 快捷方式
Say "[2/5] 删除快捷方式"
$lnks = @(
    (Join-Path ([Environment]::GetFolderPath('Desktop')) 'OMIYRA.lnk'),
    (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\OMIYRA.lnk')
)
foreach ($l in $lnks) {
    if (-not (Test-Path -LiteralPath $l)) { Step "$(Split-Path $l -Leaf) 不存在"; continue }
    if ($WhatIf) { Step "[WHATIF] 删 $l"; continue }
    Remove-Item -LiteralPath $l -Force
    Step "已删 $l"
}
Step "旧名「视频追更管家.lnk」不删：删了任务栏固定项就失效了（要删请手动）"

# 3) 计划任务
Say "[3/5] 删除计划任务"
foreach ($t in 'OMIYRA', 'OMIYRA-回收站自动清理') {
    $exists = (& schtasks /Query /FO CSV /NH 2>$null) | Where-Object { $_ -match "`"\\?$([regex]::Escape($t))`"" }
    if (-not $exists) { Step "$t 不存在"; continue }
    if ($WhatIf) { Step "[WHATIF] schtasks /Delete /TN $t /F"; continue }
    & schtasks /Delete /TN $t /F 2>&1 | Out-Null
    if ($LASTEXITCODE -eq 0) { Step "$t 已删除" }
    else { Write-Host "  ! $t 删不掉（最高权限任务需要管理员）。以管理员重跑本脚本，或手动在任务计划程序里删。" -ForegroundColor Yellow }
}

# 4) 程序文件
Say "[4/5] 删除程序文件"
foreach ($item in $APP_ITEMS) {
    $p = Join-Path $InstallDir $item
    if (-not (Test-Path -LiteralPath $p)) { continue }
    if ($WhatIf) { Step "[WHATIF] 删 $p"; continue }
    Remove-Item -LiteralPath $p -Recurse -Force
    Step "已删 $item"
}
foreach ($doc in 'LICENSE.txt', 'CHANGELOG.md', 'README.txt', 'icon.ico') {
    $p = Join-Path $InstallDir $doc
    if (Test-Path -LiteralPath $p) {
        if ($WhatIf) { Step "[WHATIF] 删 $doc"; continue }
        Remove-Item -LiteralPath $p -Force
        Step "已删 $doc"
    }
}

# 5) 数据与登记
Say "[5/5] 数据与卸载登记"
if ($PurgeData) {
    if ($WhatIf) { Step "[WHATIF] 删整个目录 $InstallDir" }
    else {
        Remove-Item -LiteralPath $InstallDir -Recurse -Force -ErrorAction SilentlyContinue
        Step "已删除安装目录（含数据）"
    }
} else {
    $kept = @()
    foreach ($f in $DATA_FILES) { if (Test-Path (Join-Path $InstallDir $f)) { $kept += $f } }
    foreach ($d in $DATA_DIRS) { if (Test-Path (Join-Path $InstallDir $d)) { $kept += "$d\" } }
    if ($kept.Count -gt 0) { Step "数据保留在 $InstallDir：$($kept -join '、')" }
    else { Step "没有需要保留的数据" }
}

$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\OMIYRA'
if (Test-Path $key) {
    if ($WhatIf) { Step "[WHATIF] 删注册表 $key" }
    else { Remove-Item -Path $key -Recurse -Force; Step "已删卸载登记" }
}

Say ''
Say "卸载完成。"
if (-not $PurgeData) {
    Say "  清单与索引还在：$InstallDir"
    Say "  想彻底清掉：pwsh -File `"$($MyInvocation.MyCommand.Path)`" -PurgeData"
}
