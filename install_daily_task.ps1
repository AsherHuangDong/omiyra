# 己间 OMIYRA · 源码版安装脚本（桌面快捷方式 + 计划任务）
#
# 这是"从源码运行"的安装方式，适合开发和自用。
# 正式安装请用 packaging\install.ps1（装 exe 版）。
#
# 用法：
#   pwsh -File install_daily_task.ps1                # 每天 09:00
#   pwsh -File install_daily_task.ps1 -Time 08:30
#   pwsh -File install_daily_task.ps1 -WhatIf        # 只看会做什么
param(
    [string]$Time = "09:00",
    [switch]$WhatIf
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$migrate = Join-Path $Root 'packaging\brand_migrate.ps1'
if (-not (Test-Path -LiteralPath $migrate)) { throw "缺少 $migrate" }

# 桌面没有任何快捷方式时先建一个（品牌迁移脚本只升级已存在的，不负责新建）
$desktop = [Environment]::GetFolderPath('Desktop')
$hasLnk = (Test-Path (Join-Path $desktop '视频追更管家.lnk')) -or (Test-Path (Join-Path $desktop 'OMIYRA.lnk'))
if (-not $hasLnk) {
    $pythonw = Join-Path 'C:\Users\黄东\AppData\Local\Programs\Python\Python312' 'pythonw.exe'
    if (-not (Test-Path -LiteralPath $pythonw)) {
        $py = (Get-Command python -ErrorAction SilentlyContinue).Source
        if ($py) { $pythonw = Join-Path (Split-Path -Parent $py) 'pythonw.exe' }
    }
    if (-not (Test-Path -LiteralPath $pythonw)) { throw '找不到 pythonw.exe' }
    $lnkPath = Join-Path $desktop 'OMIYRA.lnk'
    if ($WhatIf) {
        Write-Host "  · [WHATIF] 新建快捷方式 $lnkPath"
    } else {
        $shell = New-Object -ComObject WScript.Shell
        $sc = $shell.CreateShortcut($lnkPath)
        $sc.TargetPath = $pythonw
        $sc.Arguments = "`"$(Join-Path $Root 'gui.py')`""
        $sc.WorkingDirectory = $Root
        $sc.Save()
        Write-Host "  · 已创建快捷方式 $lnkPath"
    }
}

& $migrate -Time $Time -WhatIf:$WhatIf

Write-Host ''
Write-Host '提示：回收站清理任务需要管理员权限，如果上面报了失败，右键「以管理员身份运行」再跑一次。'
