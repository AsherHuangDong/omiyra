# 打包成单文件 exe（免 Python 环境）
# 用法：powershell -ExecutionPolicy Bypass -File build_exe.ps1
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

$py = 'C:\Users\黄东\AppData\Local\Programs\Python\Python312\python.exe'
if (-not (Test-Path $py)) {
    $py = (Get-Command python -ErrorAction SilentlyContinue).Source
}
if (-not $py) { throw '找不到 python.exe，先装 Python 3.10+ 或设置 VIDEO_UPDATER_PYTHON' }

# exe 里的数据文件目录：配置、日志、成片索引都写在 exe 旁边，便携
& $py -m PyInstaller app.py `
    --name '视频追更管家' `
    --onefile `
    --windowed `
    --icon (Join-Path $here 'icon.ico') `
    --add-data ((Join-Path $here 'icon.ico') + ';.') `
    --distpath 'dist' `
    --workpath '.work\pyi' `
    --specpath '.work\pyi' `
    --noconfirm `
    --clean

if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失败（exit=$LASTEXITCODE）" }
$exe = Join-Path $here 'dist\视频追更管家.exe'
if (-not (Test-Path $exe)) { throw "没有产出 $exe" }
$size = [math]::Round((Get-Item $exe).Length / 1MB, 1)
Write-Host "打包完成：$exe（$size MB）"
