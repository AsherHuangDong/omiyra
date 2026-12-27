# 打包成 exe（onedir：一个目录，免 Python 环境）
#
# 为什么是 onedir 不是 onefile：
# onefile 每次启动都要把 20 多 MB 解到临时目录，冷启动 3~8 秒；
# onedir 启动就是进程直接起来（< 1 秒），而且被杀软误报的概率更低。
# 已经是"安装"形态了，不需要再追求单文件便携。
#
# 数据落位：exe 旁边的目录就是 TOOL_DIR（快照、日志、索引库都写这里），
# 不是 _MEIPASS 临时目录 —— 关掉程序不会丢。
#
# 用法：
#   pwsh -File build_exe.ps1
# 产物：
#   dist\OMIYRA\OMIYRA.exe        ← 双击打开界面
#   dist\OMIYRA\                  ← 整个目录是安装器的输入
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

$py = 'C:\Users\黄东\AppData\Local\Programs\Python\Python312\python.exe'
if (-not (Test-Path $py)) {
    $py = (Get-Command python -ErrorAction SilentlyContinue).Source
}
if (-not $py) { throw '找不到 python.exe，先装 Python 3.10+ 或设置 VIDEO_UPDATER_PYTHON' }

$icon = Join-Path $here 'assets\omiyra.ico'
if (-not (Test-Path $icon)) {
    Write-Host '还没有 assets\omiyra.ico，先跑一次：python packaging\build_icon.py' -ForegroundColor Yellow
    & $py (Join-Path $here 'packaging\build_icon.py')
}

$verFile = Join-Path $here 'packaging\version_info.txt'
if (-not (Test-Path $verFile)) { throw "缺版本资源文件：$verFile" }

# assets 整目录打进去：界面标题、空状态用 omiyra-256.png 缩放画品牌标记，
# 只打 ico 的话 exe 里 brand_mark() 找不到 PNG，会退回 Canvas 现画（44px 就糊成碎块）
$assets = Join-Path $here 'assets'

& $py -m PyInstaller app.py `
    --name 'OMIYRA' `
    --onedir `
    --windowed `
    --icon $icon `
    --add-data "$assets;assets" `
    --version-file $verFile `
    --distpath 'dist' `
    --workpath '.work\pyi' `
    --specpath '.work\pyi' `
    --noconfirm `
    --clean

if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失败（exit=$LASTEXITCODE）" }

$appDir = Join-Path $here 'dist\OMIYRA'
$exe = Join-Path $appDir 'OMIYRA.exe'
if (-not (Test-Path $exe)) { throw "没有产出 $exe" }

# 数据文件（清单/索引/日志）留给安装器或首次运行生成，这里只放程序
Copy-Item -LiteralPath (Join-Path $here 'assets') -Destination $appDir -Recurse -Force
foreach ($doc in 'LICENSE.txt', 'CHANGELOG.md', 'README.txt') {
    $src = Join-Path $here $doc
    if (Test-Path $src) { Copy-Item -LiteralPath $src -Destination $appDir -Force }
}

$size = [math]::Round(((Get-ChildItem $appDir -Recurse -File | Measure-Object Length -Sum).Sum) / 1MB, 1)
$ver = (Get-Item $exe).VersionInfo
Write-Host "打包完成：$exe"
Write-Host "目录体积：$size MB"
Write-Host "版本信息：$($ver.ProductName) $($ver.FileVersion) / $($ver.FileDescription)"
