# 品牌迁移：旧名 -> 己间 OMIYRA（计划任务 + 快捷方式）
#
# 做四件事，顺序不可颠倒（先建后删，任何一步失败都保留旧的）：
#   1. 注册每日追更任务      OMIYRA
#   2. 注册每小时回收站清理   OMIYRA-回收站自动清理
#   3. 上面两个都成功，才删旧任务「视频追更管家」「视频追更管家-回收站自动清理」
#   4. 把已存在的快捷方式（桌面 / 任务栏固定区 / 开始菜单）原地改指向新程序与新图标
#
# 为什么第 4 步是"原地改"而不是"删掉重建"：
#   任务栏固定项是 Windows 加密存储的，删掉 .lnk 就等于让固定项失效，
#   脚本无法替用户重新 pin。原地改属性则固定项照旧可用。
#
# 用法：
#   pwsh -File packaging\brand_migrate.ps1                 # 源码模式（pythonw + video_updater.py）
#   pwsh -File packaging\brand_migrate.ps1 -WhatIf         # 只看会做什么，不动系统
#   pwsh -File packaging\brand_migrate.ps1 -Launcher "C:\...\OMIYRA.exe"   # exe 模式
param(
    [string]$Time = "09:00",
    [string]$Launcher = "",
    [switch]$WhatIf
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
# 源码模式要 video_updater.py；exe 模式的安装目录里没有它，用 OMIYRA.exe 判断
if (-not ((Test-Path (Join-Path $Root 'video_updater.py')) -or
          (Test-Path (Join-Path $Root 'OMIYRA.exe')) -or
          (Test-Path (Join-Path $Root '..\OMIYRA.exe')))) {
    throw "找不到程序目录（$Root）：既没有 video_updater.py 也没有 OMIYRA.exe"
}

$OldTask = '视频追更管家'
$OldPurge = '视频追更管家-回收站自动清理'
$NewTask = 'OMIYRA'
$NewPurge = 'OMIYRA-回收站自动清理'
$AUMID = 'HuangDong.VideoUpdater'   # 故意沿用：改了任务栏固定项就失效，见 docs/P6_PLAN.md

function Say([string]$msg) { Write-Host $msg }
function Step([string]$msg) { Write-Host "  · $msg" }

# ---------------------------------------------------------------- 任务是否已存在
function Get-TaskNames {
    $out = & schtasks /Query /FO CSV /NH 2>$null
    if ($LASTEXITCODE -ne 0) { return @() }
    $names = @()
    foreach ($line in $out) {
        if ($line -match '^"(.+?)","') { $names += $Matches[1] }
    }
    return $names
}

function Test-TaskExists([string]$name, [string[]]$all) {
    # schtasks 输出里的任务名形如 "\OMIYRA"
    return ($all | Where-Object { $_ -eq $name -or $_ -eq "\$name" }).Count -gt 0
}

function Get-TaskRunLevel([string]$name) {
    # 任务详情里的 <RunLevel>HighestAvailable</RunLevel>；没有这个节点就是普通权限
    $x = & schtasks /Query /TN $name /XML 2>$null | Out-String
    if ($x -match 'RunLevel>([^<]+)<') { return $Matches[1] }
    return ''
}

function Get-TaskAction([string]$name) {
    # 任务实际在跑什么（Command + Arguments）。名字对但指向旧程序的情况必须能看出来，
    # 否则"已存在就跳过"会让计划任务一直跑着旧路径。
    $x = & schtasks /Query /TN $name /XML 2>$null | Out-String
    $cmd = if ($x -match '<Command>([^<]*)</Command>') { $Matches[1].Trim() } else { '' }
    $arg = if ($x -match '<Arguments>([^<]*)</Arguments>') { $Matches[1].Trim() } else { '' }
    return ("$cmd $arg").Trim() -replace '&quot;', '"'
}

# ---------------------------------------------------------------- 运行入口
$pythonw = $null
$cli = $null
if ($Launcher) {
    if (-not (Test-Path -LiteralPath $Launcher)) { throw "指定的程序不存在：$Launcher" }
    # exe 模式下引擎必须先过 --engine，否则 --quiet 会被当成"打开界面"的参数，
    # 计划任务一跑就弹窗（这是实测踩到的坑，别删这一层）
    $daily = "`"$Launcher`" --engine --quiet"
    $purge = "`"$Launcher`" --engine --purge-bin --quiet"
    Say "模式：exe（$Launcher）"
} else {
    $candidates = @($env:VIDEO_UPDATER_PYTHON,
                    'C:\Users\黄东\AppData\Local\Programs\Python\Python312\python.exe',
                    (Get-Command python -ErrorAction SilentlyContinue).Source) | Where-Object { $_ }
    foreach ($c in $candidates) {
        $pw = Join-Path (Split-Path -Parent $c) 'pythonw.exe'
        if (Test-Path -LiteralPath $pw) { $pythonw = $pw; break }
    }
    if (-not $pythonw) { throw '找不到 pythonw.exe；请设置 VIDEO_UPDATER_PYTHON 指向 python.exe' }
    $cli = Join-Path $Root 'video_updater.py'
    $daily = "`"$pythonw`" `"$cli`" --quiet"
    $purge = "`"$pythonw`" `"$cli`" --purge-bin --quiet"
    Say "模式：源码（$pythonw）"}

$all = Get-TaskNames
Say "当前计划任务：$($all.Count) 条"

# ---------------------------------------------------------------- 1) 每日任务
Say "[1/4] 每日追更任务 $NewTask"
$curAction = if (Test-TaskExists $NewTask $all) { Get-TaskAction $NewTask } else { '' }
if ((Test-TaskExists $NewTask $all) -and (Get-TaskRunLevel $NewTask) -eq 'HighestAvailable' -and $curAction -eq $daily) {
    Step "已存在且指向正确（最高权限），跳过创建"
} elseif ($WhatIf) {
    Step "[WHATIF] schtasks /Create /TN $NewTask /SC DAILY /ST $Time /RL HIGHEST"
    Step "[WHATIF] /TR $daily"
} else {
    if (Test-TaskExists $NewTask $all) {
        if ($curAction -ne $daily) { Step "已存在但指向旧程序，重建：$curAction" }
        else { Step "已存在但不是最高权限，重建" }
    }
    & schtasks /Create /TN $NewTask /TR $daily /SC DAILY /ST $Time /F /RL HIGHEST | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Say "      最高权限注册失败（需要管理员），改注册普通权限任务"
        & schtasks /Create /TN $NewTask /TR $daily /SC DAILY /ST $Time /F | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "注册 $NewTask 失败（schtasks exit=$LASTEXITCODE）" }
        Step "已注册（普通权限；回收站清理会另说）"
    } else {
        Step "已注册（每次 $Time，最高权限）"
    }
}

# ---------------------------------------------------------------- 2) 清理任务
Say "[2/4] 每小时回收站清理 $NewPurge"
$curPurge = if (Test-TaskExists $NewPurge $all) { Get-TaskAction $NewPurge } else { '' }
if ((Test-TaskExists $NewPurge $all) -and (Get-TaskRunLevel $NewPurge) -eq 'HighestAvailable' -and $curPurge -eq $purge) {
    Step "已存在且指向正确（最高权限），跳过创建"
} elseif ($WhatIf) {
    Step "[WHATIF] schtasks /Create /TN $NewPurge /SC HOURLY /MO 1 /RU $env:USERDOMAIN\$env:USERNAME /RL HIGHEST"
} else {
    if (Test-TaskExists $NewPurge $all) { Step "已存在但需更新（$curPurge）" }
    $user = "$env:USERDOMAIN\$env:USERNAME"
    & schtasks /Create /TN $NewPurge /TR $purge /SC HOURLY /MO 1 /RU $user /RL HIGHEST /F | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Say "      清理任务注册失败（需要管理员）。回收站自动清理将不可用，稍后以管理员重跑本脚本即可。"
    } else {
        Step "已注册（每小时，$user · 最高权限）"
    }
}

# ---------------------------------------------------------------- 3) 删旧任务
Say "[3/4] 删除旧任务"
$all = Get-TaskNames
$newOk = (Test-TaskExists $NewTask $all)
foreach ($old in @($OldTask, $OldPurge)) {
    if (-not (Test-TaskExists $old $all)) { Step "$old 不存在，跳过"; continue }
    if (-not $newOk) { Step "$old 保留：新任务还没建成，不能先删旧的"; continue }
    if ($WhatIf) { Step "[WHATIF] schtasks /Delete /TN $old /F"; continue }
    & schtasks /Delete /TN $old /F 2>&1 | Out-Null
    if ($LASTEXITCODE -eq 0) { Step "$old 已删除" }
    else { Step "$old 删除失败（权限不足？）。两条任务同时存在不会双跑，运行锁会拦住第二个" }
}

# ---------------------------------------------------------------- 4) 快捷方式
Say "[4/4] 快捷方式原地升级"
$icon = Join-Path $Root 'assets\omiyra.ico'
if (-not (Test-Path -LiteralPath $icon)) {
    $icon = Join-Path $Root 'icon.ico'
    if (Test-Path -LiteralPath $icon) { Say "      注意：assets\omiyra.ico 还没生成，先用旧 icon.ico 顶一下" }
}
$dirs = @(
    [Environment]::GetFolderPath('Desktop'),
    (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'),
    (Join-Path $env:APPDATA 'Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar')
)
$targets = @('视频追更管家.lnk', 'OMIYRA.lnk')
$shell = New-Object -ComObject WScript.Shell
$touched = 0
foreach ($dir in $dirs) {
    if (-not (Test-Path -LiteralPath $dir)) { continue }
    foreach ($name in $targets) {
        $lnk = Join-Path $dir $name
        if (-not (Test-Path -LiteralPath $lnk)) { continue }
        if ($WhatIf) { Step "[WHATIF] 改 $lnk"; $touched++; continue }
        $sc = $shell.CreateShortcut($lnk)
        if ($Launcher) {
            $sc.TargetPath = $Launcher
            $sc.Arguments = ''
            $sc.WorkingDirectory = (Split-Path -Parent $Launcher)
        } else {
            # 快捷方式打开的是界面（gui.py）；后台追更是计划任务的事，别混
            $sc.TargetPath = $pythonw
            $sc.Arguments = "`"$(Join-Path $Root 'gui.py')`""
            $sc.WorkingDirectory = $Root
        }
        $sc.Description = '己间 OMIYRA：查看追更进度和结果'
        if (Test-Path -LiteralPath $icon) { $sc.IconLocation = $icon }
        $sc.Save()
        Step "$lnk -> $($sc.TargetPath)"
        # 任务栏身份必须和进程一致，否则固定项与运行窗口分成两组
        $setter = Join-Path $Root 'set_shortcut_aumid.py'
        if ($pythonw -and (Test-Path -LiteralPath $setter)) {
            $py = $pythonw -replace 'pythonw\.exe$', 'python.exe'
            $value = & $py $setter $lnk $AUMID
            if ($value) { Step "  任务栏身份：$value" }
        }
        $touched++
    }
}
if ($touched -eq 0) { Step "没有找到旧快捷方式（可能你已经手动删过）" }

Say ''
Say "完成。核对："
if (-not $WhatIf) {
    & schtasks /Query /FO CSV /NH 2>$null | Where-Object { $_ -match 'OMIYRA|追更' }
}
