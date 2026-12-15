# 重新打包 Studio（onedir）
# 产物：本目录下的 Studio.exe + _internal\
$ErrorActionPreference = 'Stop'

$studio = $PSScriptRoot
$root = Split-Path -Parent $studio
$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "找不到虚拟环境: $py" }

$dist = Join-Path $root '.tmp\dist'
$work = Join-Path $root '.tmp\pybuild2'
$spec = Join-Path $root '.tmp'

& $py -m PyInstaller `
    --noconfirm --clean --onedir --windowed `
    --name Studio `
    --distpath $dist `
    --workpath $work `
    --specpath $spec `
    (Join-Path $studio 'studio.py')
if ($LASTEXITCODE -ne 0) { throw "打包失败: $LASTEXITCODE" }

# 用新产物替换本目录的 exe 和依赖
Remove-Item (Join-Path $studio 'Studio.exe') -Force -ErrorAction SilentlyContinue
Remove-Item (Join-Path $studio '_internal') -Recurse -Force -ErrorAction SilentlyContinue
Copy-Item (Join-Path $dist 'Studio\Studio.exe') $studio -Force
Copy-Item (Join-Path $dist 'Studio\_internal') $studio -Recurse -Force

$exe = Get-Item (Join-Path $studio 'Studio.exe')
$size = (Get-ChildItem (Join-Path $studio '_internal') -Recurse -File |
         Measure-Object Length -Sum).Sum
"Studio.exe  {0:N1} MB" -f ($exe.Length / 1MB)
"_internal   {0:N1} MB" -f ($size / 1MB)
