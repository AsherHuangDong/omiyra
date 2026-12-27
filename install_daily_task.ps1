# 视频追更管家 · 安装/重装脚本
# 作用：在桌面建快捷方式（打开客户端界面），并把每日自动追更注册到 Windows 计划任务。
# 用法：右键「使用 PowerShell 运行」，或：
#   powershell -ExecutionPolicy Bypass -File install_daily_task.ps1 -Time 09:00
param([string]$Time = "09:00")

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = "C:\Users\黄东\AppData\Local\Programs\Python\Python312\python.exe"
$pythonw = "C:\Users\黄东\AppData\Local\Programs\Python\Python312\pythonw.exe"
$gui = Join-Path $root "gui.py"                    # 桌面快捷方式打开界面
$cli = Join-Path $root "video_updater.py"          # 计划任务在后台跑追更
$icon = Join-Path $root "icon.ico"
$AUMID = "HuangDong.VideoUpdater"

if (-not (Test-Path $pythonw)) { throw "找不到 pythonw.exe：$pythonw" }
if (-not (Test-Path $gui)) { throw "找不到 gui.py：$gui" }

# 1) 桌面快捷方式：指向客户端界面，不是后台命令行
$desktop = [Environment]::GetFolderPath("Desktop")
$lnkPath = Join-Path $desktop "视频追更管家.lnk"
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($lnkPath)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = "`"$gui`""
$shortcut.WorkingDirectory = $root
$shortcut.Description = "视频追更管家：查看追更进度和结果"
if (Test-Path $icon) { $shortcut.IconLocation = $icon }
$shortcut.Save()
Write-Host "已创建桌面快捷方式：$lnkPath"

# 2) 快捷方式写同一个任务栏身份，避免和别的 pythonw 程序并成一个图标
$setter = Join-Path $root "set_shortcut_aumid.py"
if (Test-Path $setter) {
    $value = & $python $setter $lnkPath $AUMID
    Write-Host "任务栏身份：$value"
}

# 3) 计划任务：后台跑检查 + 下载 + 合并
#    用最高权限注册，这样每天跑完能顺带清回收站（普通权限删不动 $Recycle.Bin）
$action = "`"$pythonw`" `"$cli`" --quiet"
schtasks /Create /TN "视频追更管家" /TR $action /SC DAILY /ST $Time /F /RL HIGHEST | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "计划任务创建失败（注册最高权限任务需要管理员）。请右键本脚本「以管理员身份运行」再试一次。" -ForegroundColor Yellow
} else {
    Write-Host "已注册计划任务「视频追更管家」，每天 $Time 运行（最高权限，跑完能清回收站）"
}

schtasks /Query /TN "视频追更管家" /FO LIST
