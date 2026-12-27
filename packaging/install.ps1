# 己间 OMIYRA · 安装器（用户级，不需要管理员）
#
# 做什么：
#   1. 把 dist\OMIYRA 的程序文件装到 %LOCALAPPDATA%\Programs\OMIYRA
#   2. 原地的数据（清单/索引/备份/日志）先备份、装完再回填，一个字节不丢
#   3. 首次安装时把旧位置的数据"复制导入"，并用三值比对（条目数 / rev / 库版本）确认
#   4. 建桌面与开始菜单快捷方式，写任务栏身份
#   5. 注册计划任务（调 brand_migrate.ps1，旧任务名一并迁移）
#   6. 写卸载登记项，让"应用和功能"里能看到并卸载
#
# 数据在哪：就在安装目录里（watchlist.json / state.json / library.db / backups / logs），
# 卸载默认保留。这是 C-1 方案：程序和数据同目录，代码零改动。
#
# 用法：
#   pwsh -File packaging\install.ps1                 # 从 dist\OMIYRA 装到默认位置
#   pwsh -File packaging\install.ps1 -WhatIf         # 只看会做什么
#   pwsh -File packaging\install.ps1 -ImportFrom "D:\旧目录"   # 指定导入来源
param(
    [string]$Source = "",
    [string]$InstallDir = "",
    [string]$Time = "",      # 空 = 沿用现有任务的时间（升级安装不能把用户改过的点冲回 09:00）
    [string]$ImportFrom = "",
    [switch]$SkipTasks,
    [switch]$SkipShortcuts,
    [switch]$NoImport,
    [switch]$WhatIf
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
if (-not $Source) { $Source = Join-Path $ProjectRoot 'dist\OMIYRA' }
if (-not $InstallDir) { $InstallDir = Join-Path $env:LOCALAPPDATA 'Programs\OMIYRA' }

$DATA_FILES = @('watchlist.json', 'state.json', 'library.db')
$DATA_DIRS = @('backups', 'logs')
# 程序文件清单只列真正必需的顶层项。assets 在 build 时被 PyInstaller 并进了 _internal，
# 清单里再写它就会「拷贝时找不到源 → 报错 → 但 exe 还没轮到拷 → 却打出安装完成」（v1.9.1 踩过）。
$APP_ITEMS = @('OMIYRA.exe', '_internal')
$GONE_ITEMS = @('assets', 'icons')   # 老版本留在安装目录、新版不再产出的项

function Say([string]$m) { Write-Host $m }
function Step([string]$m) { Write-Host "  · $m" }
function Normalize([string]$p) {
    # 只做字符串规范化：目标目录可能还不存在，Resolve-Path 会直接报错
    if (-not $p) { return '' }
    return [System.IO.Path]::GetFullPath($p).TrimEnd('\')
}

function Invoke-App([string]$exePath, [string[]]$appArgs) {
    # 两个坑都要防：
    # 1) windowed 程序用 `&` 调用时 PowerShell 不等它跑完，会拿到"文件还没生成"的假失败；
    # 2) Start-Process -ArgumentList 传数组时不会给含空格的参数补引号，
    #    "Start Menu\\...\\OMIYRA.lnk" 会被拆成两段传给程序导致它拿到错路径直接崩。
    $parts = foreach ($a in $appArgs) {
        if ($a -match '[\s"]') { '"' + $a.Replace('"', '\"') + '"' } else { $a }
    }
    $proc = Start-Process -FilePath $exePath -ArgumentList ($parts -join ' ') -PassThru -WindowStyle Hidden
    $proc | Wait-Process -Timeout 60 -ErrorAction SilentlyContinue
    if (-not $proc.HasExited) { $proc | Stop-Process -Force; return -1 }
    return $proc.ExitCode
}

Say "己间 OMIYRA 安装器"
Say "  程序源：$Source"
Say "  安装到：$InstallDir"
if ($WhatIf) { Say "  模式：-WhatIf（只打印，不动磁盘）" }

$srcExe = Join-Path $Source 'OMIYRA.exe'
if (-not (Test-Path -LiteralPath $srcExe)) {
    throw "找不到 $srcExe。先跑一次 build_exe.ps1 生成 dist\OMIYRA"
}
$ver = (Get-Item -LiteralPath $srcExe).VersionInfo
$version = if ($ver.FileVersion) { $ver.FileVersion } else { '1.0.0' }

# ---------------------------------------------------------------- 1) 保护现有数据
Say "[1/6] 保护安装目录里已有的数据"
$stash = Join-Path $env:TEMP ("omiyra-data-" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
$protected = @()
if (Test-Path -LiteralPath $InstallDir) {
    foreach ($f in $DATA_FILES) {
        $p = Join-Path $InstallDir $f
        if (Test-Path -LiteralPath $p) { $protected += $p }
    }
    foreach ($d in $DATA_DIRS) {
        $p = Join-Path $InstallDir $d
        if (Test-Path -LiteralPath $p) { $protected += $p }
    }
}
if ($protected.Count -eq 0) {
    Step "没有数据文件（首装或已清空）"
} elseif ($WhatIf) {
    Step "[WHATIF] 备份 $($protected.Count) 项到 $stash"
} else {
    New-Item -ItemType Directory -Force -Path $stash | Out-Null
    foreach ($p in $protected) {
        Copy-Item -LiteralPath $p -Destination $stash -Recurse -Force
    }
    Step "已备份 $($protected.Count) 项到 $stash"
}

# ---------------------------------------------------------------- 2) 程序文件
Say "[2/6] 安装程序文件"
if ($WhatIf) {
    Step "[WHATIF] 清掉旧程序（$($APP_ITEMS -join ', ')）并复制新程序"
} else {
    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    foreach ($item in $APP_ITEMS) {
        $dst = Join-Path $InstallDir $item
        if (Test-Path -LiteralPath $dst) { Remove-Item -LiteralPath $dst -Recurse -Force }
    }
    foreach ($item in $APP_ITEMS) {
        $src = Join-Path $Source $item
        if (-not (Test-Path -LiteralPath $src)) { throw "dist 里缺少 $item，先重跑 build_exe.ps1" }
        Copy-Item -LiteralPath $src -Destination $InstallDir -Recurse -Force
    }
    foreach ($gone in $GONE_ITEMS) {
        $g = Join-Path $InstallDir $gone
        if (Test-Path -LiteralPath $g) { Remove-Item -LiteralPath $g -Recurse -Force; Step "清掉旧版残留 $gone" }
    }
    # 拷完必须核对：不然 exe 没换掉也会继续往下走，最后打出「安装完成」
    $ver2 = (Get-Item -LiteralPath (Join-Path $InstallDir 'OMIYRA.exe')).VersionInfo.FileVersion
    if ($ver2 -ne $version) { throw "程序文件没更新：安装目录是 $ver2，dist 是 $version" }
    Step "程序文件已更新到 $version"
    # 安装目录要能自我维护：卸载脚本、迁移脚本跟着程序一起装
    $pkg = Join-Path $InstallDir 'packaging'
    New-Item -ItemType Directory -Force -Path $pkg | Out-Null
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'uninstall.ps1') -Destination $pkg -Force
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'brand_migrate.ps1') -Destination $pkg -Force
    foreach ($doc in 'LICENSE.txt', 'CHANGELOG.md', 'README.txt') {
        $d = Join-Path $ProjectRoot $doc
        if (Test-Path -LiteralPath $d) { Copy-Item -LiteralPath $d -Destination $InstallDir -Force }
    }
    Step "已安装到 $InstallDir"
}

# ---------------------------------------------------------------- 3) 回填数据
Say "[3/6] 回填数据"
if ($protected.Count -eq 0) {
    Step "无需回填"
} elseif ($WhatIf) {
    Step "[WHATIF] 从 $stash 回填 $($protected.Count) 项"
} else {
    foreach ($p in $protected) {
        $name = Split-Path $p -Leaf
        $dst = Join-Path $InstallDir $name
        if (Test-Path -LiteralPath $dst) { Remove-Item -LiteralPath $dst -Recurse -Force }
        Copy-Item -LiteralPath (Join-Path $stash $name) -Destination $InstallDir -Recurse -Force
    }
    Step "已回填 $($protected.Count) 项"
}

# ---------------------------------------------------------------- 4) 首次导入
Say "[4/6] 首次导入旧数据"
$targetCfg = Join-Path $InstallDir 'watchlist.json'
$exe = Join-Path $InstallDir 'OMIYRA.exe'
if (Test-Path -LiteralPath $targetCfg) {
    Step "安装目录已有清单，跳过导入（升级安装）"
} elseif ($NoImport) {
    Step "-NoImport：不导入任何旧数据（模拟干净机器）"
} else {
    $candidates = @()
    if ($ImportFrom) { $candidates += $ImportFrom }
    $candidates += @(
        $ProjectRoot,
        (Join-Path $ProjectRoot 'dist\OMIYRA'),
        (Join-Path $env:USERPROFILE '文档\视频追更管家')
    )
    $src = $null
    foreach ($c in $candidates) {
        if (-not $c) { continue }
        if (-not (Test-Path (Join-Path $c 'watchlist.json'))) { continue }
        if ((Normalize $c) -ne (Normalize $InstallDir)) { $src = $c; break }
    }
    if (-not $src) {
        Step "没找到可导入的旧清单，首次启动会引导你扫描成片库"
    } elseif ($WhatIf) {
        Step "[WHATIF] 从 $src 复制导入清单/状态/索引"
    } else {
        foreach ($f in $DATA_FILES) {
            $p = Join-Path $src $f
            if (Test-Path -LiteralPath $p) { Copy-Item -LiteralPath $p -Destination $InstallDir -Force }
        }
        foreach ($d in $DATA_DIRS) {
            $p = Join-Path $src $d
            if (Test-Path -LiteralPath $p) { Copy-Item -LiteralPath $p -Destination $InstallDir -Recurse -Force }
        }
        # 三值比对：条目数 / rev / 库版本，任何一项不一致就报出来，不假装成功
        Invoke-App $exe @('--inspect', $src) | Out-Null
        Invoke-App $exe @('--inspect', $InstallDir) | Out-Null
        $srcReport = Join-Path $src 'inspect.json'
        $dstReport = Join-Path $InstallDir 'inspect.json'
        if (-not (Test-Path $srcReport) -or -not (Test-Path $dstReport)) {
            Write-Host "  ! 体检报告没生成，跳过比对。请手动核对：$src 与 $InstallDir" -ForegroundColor Yellow
        } else {
        $a = Get-Content $srcReport -Raw | ConvertFrom-Json
        $b = Get-Content $dstReport -Raw | ConvertFrom-Json
        $bad = @()
        foreach ($k in 'items', 'rev', 'schema') {
            if ("$($a.$k)" -ne "$($b.$k)") { $bad += "$k 源=$($a.$k) 目标=$($b.$k)" }
        }
        Remove-Item $dstReport -Force -ErrorAction SilentlyContinue
        if ($bad.Count -gt 0) {
            Write-Host "  ! 导入校验不一致：$($bad -join '；')" -ForegroundColor Red
            Write-Host "    源数据没动过，可以重跑安装或手动复制：$src" -ForegroundColor Yellow
        } else {
            Step "导入校验通过：条目 $($b.items) 条 · rev $($b.rev) · 库版本 $($b.schema)"
        }
        }
    }
}

# ---------------------------------------------------------------- 5) 快捷方式
Say "[5/6] 快捷方式与任务栏身份"
$lnkPaths = @(
    (Join-Path ([Environment]::GetFolderPath('Desktop')) 'OMIYRA.lnk'),
    (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\OMIYRA.lnk')
)
if ($SkipShortcuts) {
    Step "-SkipShortcuts：不动桌面与开始菜单的快捷方式"
} elseif ($WhatIf) {
    Step "[WHATIF] 建 $($lnkPaths -join ' / ') 并写 AUMID"
} else {
    $shell = New-Object -ComObject WScript.Shell
    foreach ($lnk in $lnkPaths) {
        $sc = $shell.CreateShortcut($lnk)
        $sc.TargetPath = $exe
        $sc.Arguments = ''
        $sc.WorkingDirectory = $InstallDir
        $sc.Description = '己间 OMIYRA：查看追更进度和结果'
        $sc.IconLocation = "$exe,0"
        $sc.Save()
        Invoke-App $exe @('--set-aumid', $lnk) | Out-Null
        Step "已建 $lnk"
    }
}

# ---------------------------------------------------------------- 6) 计划任务
Say "[6/6] 计划任务"
if ($SkipTasks) {
    Step "按参数跳过"
} else {
    $migrate = Join-Path $InstallDir 'packaging\brand_migrate.ps1'
    # 时间优先级：显式 -Time > 现有计划任务的实际时刻 > 安装目录配置里的 daily_time > 09:00。
    # 少了这一层，每次升级都会把用户在界面里改过的每日时间冲回 09:00。
    if (-not $Time) {
        $cur = & schtasks /Query /TN 'OMIYRA' /FO LIST /V 2>$null | Out-String
        # 中英文系统字段名不同，都认；只取"下次运行时间"那一行里的时刻
        foreach ($label in @('Next Run Time', '下次运行时间')) {
            if ($cur -match "(?m)^\s*$label\s*:\s*\S+\s+(\d{1,2}:\d{2}:\d{2})") {
                $Time = $Matches[1].Substring(0, 5)
                break
            }
        }
        if ($Time) { Step "沿用现有任务的时间 $Time（要改请在界面里改，或显式传 -Time）" }
    }
    if (-not $Time) {
        $cfgPath = Join-Path $InstallDir 'watchlist.json'
        if (Test-Path $cfgPath) {
            try {
                $daily = (Get-Content -LiteralPath $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json).settings.daily_time
                if ($daily -match '^\d{1,2}:\d{2}$') {
                    $Time = $daily
                    Step "按安装目录配置的每日时间 $Time"
                }
            } catch { Step "读配置里的时间失败，退回默认 09:00" }
        }
    }
    if (-not $Time) { $Time = '09:00' }
    if ($WhatIf) {
        Step "[WHATIF] & $migrate -Launcher $exe -Time $Time"
    } else {
        & $migrate -Launcher $exe -Time $Time
        # 最高权限任务需要管理员；普通权限下这里会留下普通任务，如实说明
        $xml = & schtasks /Query /TN 'OMIYRA' /XML 2>$null | Out-String
        if ($xml -notmatch 'RunLevel>HighestAvailable<') {
            Write-Host "  ! 每日任务建成了但不是最高权限：回收站自动清理需要管理员。" -ForegroundColor Yellow
            Write-Host "    以管理员身份重跑一次：pwsh -File `"$migrate`" -Launcher `"$exe`"" -ForegroundColor Yellow
        }
    }
}

# ---------------------------------------------------------------- 卸载登记
Say "写卸载登记（应用和功能里可见）"
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\OMIYRA'
if ($SkipShortcuts) {
    Step "跳过登记：-SkipShortcuts 用于临时目录试装，不该抢正式安装的登记项"
} elseif ($WhatIf) {
    Step "[WHATIF] 写注册表 $key"
} else {
    New-Item -Path $key -Force | Out-Null
    $uninstall = "pwsh.exe -NoProfile -ExecutionPolicy Bypass -File `"$(Join-Path $InstallDir 'packaging\uninstall.ps1')`""
    Set-ItemProperty -Path $key -Name DisplayName -Value '己间 OMIYRA'
    Set-ItemProperty -Path $key -Name DisplayVersion -Value $version
    Set-ItemProperty -Path $key -Name Publisher -Value '己间 OMIYRA'
    Set-ItemProperty -Path $key -Name InstallLocation -Value $InstallDir
    Set-ItemProperty -Path $key -Name DisplayIcon -Value "$exe,0"
    Set-ItemProperty -Path $key -Name UninstallString -Value $uninstall
    Set-ItemProperty -Path $key -Name QuietUninstallString -Value ("$uninstall -PurgeData")
    Set-ItemProperty -Path $key -Name NoModify -Value 1 -Type DWord
    Set-ItemProperty -Path $key -Name NoRepair -Value 1 -Type DWord
    $size = [int]((Get-ChildItem $InstallDir -Recurse -File | Measure-Object Length -Sum).Sum / 1KB)
    Set-ItemProperty -Path $key -Name EstimatedSize -Value $size -Type DWord
    Step "已登记：己间 OMIYRA $version"
}

Say ''
Say "安装完成。"
Say "  启动：$exe"
Say "  数据：$InstallDir（卸载时默认保留）"
if (-not $WhatIf -and (Test-Path $stash)) { Say "  本次改动前的数据副本：$stash（确认无误后可删）" }
