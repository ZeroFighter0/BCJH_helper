@echo off
chcp 65001 >nul
title 爆炒江湖自动化 · 安装程序
setlocal

set "SELF_BAT=%~f0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$lines = [IO.File]::ReadAllLines($env:SELF_BAT, [Text.Encoding]::UTF8); $idx = [Array]::IndexOf($lines, '# === PowerShell Installer Body ==='); if ($idx -lt 0) { exit 2 }; & ([scriptblock]::Create(($lines[($idx+1)..($lines.Length-1)] -join [Environment]::NewLine)))"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo [错误] 安装过程未能完成，请查看上方提示信息。
    pause
)
exit /b %RC%

# === PowerShell Installer Body ===
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = "Stop"

$RepoUrl = "https://github.com/ZeroFighter0/BCJH_helper.git"
$ZipUrl  = "https://github.com/ZeroFighter0/BCJH_helper/archive/refs/heads/main.zip"

function Write-Step([string]$msg) {
    Write-Host ""
    Write-Host "==> $msg" -ForegroundColor Cyan
}

function Refresh-Path {
    $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $user    = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = "$machine;$user"
}

function Find-Git {
    $cmd = Get-Command git -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidates = @(
        "$env:ProgramFiles\Git\cmd\git.exe",
        "${env:ProgramFiles(x86)}\Git\cmd\git.exe",
        "$env:LocalAppData\Programs\Git\cmd\git.exe"
    )
    foreach ($p in $candidates) {
        if (Test-Path $p) { return $p }
    }
    return $null
}

function Find-Python {
    # 优先 3.10~3.13，避免部分包（如 onnxruntime）在新版无 wheel
    $candidates = New-Object System.Collections.Generic.List[string]
    foreach ($ver in @("3.12", "3.11", "3.13", "3.10", "3.14")) {
        $py = Get-Command py -ErrorAction SilentlyContinue
        if ($py) {
            try {
                $out = & py "-$ver" -c "import sys; print(sys.executable)" 2>$null
                if ($LASTEXITCODE -eq 0 -and $out -and (Test-Path $out.Trim())) {
                    $candidates.Add($out.Trim())
                }
            } catch {}
        }
    }
    foreach ($name in @("python", "python3")) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd -and $cmd.Source -notmatch "WindowsApps") {
            $candidates.Add($cmd.Source)
        }
    }
    $roots = @(
        "$env:LocalAppData\Programs\Python",
        "$env:ProgramFiles\Python*",
        "C:\Python*"
    )
    foreach ($r in $roots) {
        Get-ChildItem -Path $r -Filter "python.exe" -Recurse -Depth 2 -ErrorAction SilentlyContinue | ForEach-Object {
            $candidates.Add($_.FullName)
        }
    }
    foreach ($exe in ($candidates | Select-Object -Unique)) {
        try {
            $verStr = & $exe -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null
            if ($LASTEXITCODE -eq 0 -and $verStr) {
                $parts = $verStr.Trim().Split(".")
                if ([int]$parts[0] -eq 3 -and [int]$parts[1] -ge 10) {
                    return $exe
                }
            }
        } catch {}
    }
    return $null
}

Write-Host "====================================================" -ForegroundColor Green
Write-Host "          爆炒江湖 · 自动化控制台 安装程序" -ForegroundColor Green
Write-Host "====================================================" -ForegroundColor Green
Write-Host "  1) 安装 / 修复环境（默认）"
Write-Host "  2) 卸载程序"
Write-Host "  0) 退出"
$mode = (Read-Host "请选择操作 (1/2/0，默认 1)").Trim()
if ($mode -eq "0") { exit 0 }

$defaultDir = if (Test-Path "D:\") { "D:\BCJH_helper" } else { Join-Path $env:USERPROFILE "BCJH_helper" }

if ($mode -eq "2") {
    Write-Step "选择要卸载的「爆炒江湖自动化」安装目录..."
    $targetDir = $defaultDir
    try {
        Add-Type -AssemblyName System.Windows.Forms
        $dlg = New-Object System.Windows.Forms.FolderBrowserDialog
        $dlg.Description = "请选择要卸载的 BCJH_helper 安装目录"
        if (Test-Path $defaultDir) { $dlg.SelectedPath = $defaultDir }
        if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK -and $dlg.SelectedPath) {
            $targetDir = $dlg.SelectedPath.TrimEnd('\')
        } else {
            $inDir = Read-Host "请输入要卸载的目录路径（直接回车使用 $defaultDir）"
            if ($inDir.Trim()) { $targetDir = $inDir.Trim().Trim('"') }
        }
    } catch {
        $inDir = Read-Host "请输入要卸载的目录路径（直接回车使用 $defaultDir）"
        if ($inDir.Trim()) { $targetDir = $inDir.Trim().Trim('"') }
    }

    if (-not (Test-Path $targetDir)) {
        throw "目录不存在: $targetDir"
    }
    $hasMain = (Test-Path (Join-Path $targetDir "main.py")) -or (Test-Path (Join-Path $targetDir "启动控制台.vbs"))
    if (-not $hasMain) {
        throw "目标目录未检测到 main.py 或 启动控制台.vbs，已中止卸载以防误删: $targetDir"
    }

    Write-Host "即将删除目录及其中所有文件: $targetDir" -ForegroundColor Red
    $confirm = (Read-Host "确认卸载？输入 Y 继续，其他键取消").Trim().ToUpper()
    if ($confirm -ne "Y") {
        Write-Host "已取消卸载。"
        exit 0
    }

    $desktop = [Environment]::GetFolderPath("Desktop")
    $lnkPath = Join-Path $desktop "爆炒江湖控制台.lnk"
    if (Test-Path $lnkPath) {
        Remove-Item -LiteralPath $lnkPath -Force -ErrorAction SilentlyContinue
        Write-Host "已删除桌面快捷方式: $lnkPath"
    }

    Remove-Item -LiteralPath $targetDir -Recurse -Force
    Write-Host ""
    Write-Host "====================================================" -ForegroundColor Green
    Write-Host "  卸载完成！已移除 $targetDir" -ForegroundColor Green
    Write-Host "====================================================" -ForegroundColor Green
    exit 0
}

# 1. 选择安装目录
$installDir = $defaultDir
try {
    Add-Type -AssemblyName System.Windows.Forms
    $dlg = New-Object System.Windows.Forms.FolderBrowserDialog
    $dlg.Description = "请选择「爆炒江湖自动化」安装目录（将自动创建 BCJH_helper 子目录，或直接选定目标目录）"
    $dlg.SelectedPath = if (Test-Path $defaultDir) { $defaultDir } else { Split-Path $defaultDir -Parent }
    if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK -and $dlg.SelectedPath) {
        $picked = $dlg.SelectedPath.TrimEnd('\')
        if ((Split-Path $picked -Leaf) -ieq "BCJH_helper" -or (Test-Path (Join-Path $picked "main.py"))) {
            $installDir = $picked
        } else {
            $installDir = Join-Path $picked "BCJH_helper"
        }
    } else {
        Write-Host "已取消选择，将使用默认目录: $defaultDir" -ForegroundColor Yellow
        $inputDir = Read-Host "直接回车确认默认目录，或输入自定义路径"
        if ($inputDir.Trim()) { $installDir = $inputDir.Trim().Trim('"') }
    }
} catch {
    $inputDir = Read-Host "请输入安装目录（直接回车使用 $defaultDir）"
    if ($inputDir.Trim()) { $installDir = $inputDir.Trim().Trim('"') }
}
Write-Host "安装目录: $installDir" -ForegroundColor Yellow

# 2. 检查 / 安装 Git
Write-Step "检查 Git 环境..."
$gitExe = Find-Git
if (-not $gitExe) {
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($winget) {
        Write-Host "未检测到 Git，尝试通过 winget 自动安装 Git..." -ForegroundColor Yellow
        & winget install --id Git.Git -e --accept-package-agreements --accept-source-agreements
        Refresh-Path
        $gitExe = Find-Git
    }
}

# 3. 拉取 GitHub 最新代码
Write-Step "从 GitHub 获取最新代码..."
if ($gitExe) {
    Write-Host "使用 Git: $gitExe"
    if (Test-Path (Join-Path $installDir ".git")) {
        Push-Location $installDir
        try {
            & $gitExe fetch origin
            if ($LASTEXITCODE -ne 0) { throw "git fetch 失败" }
            & $gitExe pull --ff-only origin main
            if ($LASTEXITCODE -ne 0) { Write-Host "提示: git pull --ff-only 未能自动合并，保留当前目录继续安装依赖。" -ForegroundColor Yellow }
        } finally {
            Pop-Location
        }
    } else {
        $parent = Split-Path $installDir -Parent
        if ($parent -and -not (Test-Path $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
        & $gitExe clone $RepoUrl $installDir
        if ($LASTEXITCODE -ne 0) { throw "git clone 失败，请检查网络连接" }
    }
} else {
    Write-Host "未检测到 Git，改为直接下载 GitHub 压缩包（提示：后续若需使用控制台「更新」按钮，请安装 Git）。" -ForegroundColor Yellow
    $zipFile = Join-Path $env:TEMP "bcjh_main.zip"
    $tmpExtract = Join-Path $env:TEMP ("bcjh_ext_" + [guid]::NewGuid().ToString("N"))
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $ZipUrl -OutFile $zipFile -UseBasicParsing
    Expand-Archive -Path $zipFile -DestinationPath $tmpExtract -Force
    $sub = Get-ChildItem -Path $tmpExtract -Directory | Select-Object -First 1
    if (-not $sub) { throw "解压 GitHub 压缩包失败" }
    New-Item -ItemType Directory -Path $installDir -Force | Out-Null
    Copy-Item -Path (Join-Path $sub.FullName "*") -Destination $installDir -Recurse -Force
    Remove-Item -Path $zipFile, $tmpExtract -Recurse -Force -ErrorAction SilentlyContinue
}

# 4. 检查 / 安装 Python 3.10+
Write-Step "检查 Python 3.10+ 环境..."
$pyExe = Find-Python
if (-not $pyExe) {
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($winget) {
        Write-Host "未检测到可用 Python，尝试通过 winget 安装 Python 3.12..." -ForegroundColor Yellow
        & winget install --id Python.Python.3.12 -e --accept-package-agreements --accept-source-agreements
        Refresh-Path
        $pyExe = Find-Python
    }
}
if (-not $pyExe) {
    Write-Host "尝试下载并静默安装 Python 3.12.8..." -ForegroundColor Yellow
    $pySetup = Join-Path $env:TEMP "python-3.12.8-amd64.exe"
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri "https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe" -OutFile $pySetup -UseBasicParsing
    Start-Process -FilePath $pySetup -ArgumentList "/quiet", "InstallAllUsers=0", "PrependPath=1", "Include_test=0" -Wait
    Remove-Item -Path $pySetup -Force -ErrorAction SilentlyContinue
    Refresh-Path
    $pyExe = Find-Python
}
if (-not $pyExe) {
    throw "未能找到或安装 Python 3.10+，请手动安装 Python 3.12 后重试。"
}
Write-Host "使用 Python: $pyExe"

# 5. 创建独立虚拟环境 .venv 并安装依赖
Write-Step "创建虚拟环境 .venv 并安装依赖..."
$venvPy = Join-Path $installDir ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    & $pyExe -m venv (Join-Path $installDir ".venv")
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $venvPy)) {
        throw "创建虚拟环境 .venv 失败"
    }
}

$reqFile = Join-Path $installDir "requirements.txt"
& $venvPy -m pip install --upgrade pip
& $venvPy -m pip install -r $reqFile
if ($LASTEXITCODE -ne 0) {
    Write-Host "常规 pip 安装失败，尝试使用 pip_bootstrap..." -ForegroundColor Yellow
    $bootstrap = Join-Path $installDir "tools\pip_bootstrap.py"
    if (Test-Path $bootstrap) {
        & $venvPy $bootstrap install --no-clean -r $reqFile
    }
    if ($LASTEXITCODE -ne 0) { throw "依赖安装失败，请检查网络或代理设置" }
}

# 6. 创建桌面快捷方式（可选）
Write-Step "桌面快捷方式（可选）"
$ansLnk = Read-Host "是否在桌面创建「爆炒江湖控制台」快捷方式？(Y/N，默认 Y)"
if (-not $ansLnk -or $ansLnk.Trim().ToUpper() -eq "Y") {
    try {
        $desktop = [Environment]::GetFolderPath("Desktop")
        $lnkPath = Join-Path $desktop "爆炒江湖控制台.lnk"
        $vbsPath = Join-Path $installDir "启动控制台.vbs"
        $wsh = New-Object -ComObject WScript.Shell
        $sc = $wsh.CreateShortcut($lnkPath)
        $sc.TargetPath = "$env:SystemRoot\System32\wscript.exe"
        $sc.Arguments = "`"$vbsPath`""
        $sc.WorkingDirectory = $installDir
        $ico = Join-Path $installDir "assets\icon.ico"
        if (Test-Path $ico) { $sc.IconLocation = $ico }
        $sc.Save()
        Write-Host "已创建桌面快捷方式: $lnkPath"
    } catch {
        Write-Host "桌面快捷方式创建跳过: $_" -ForegroundColor Yellow
    }
} else {
    Write-Host "已跳过创建桌面快捷方式。"
}

Write-Host ""
Write-Host "====================================================" -ForegroundColor Green
Write-Host "  安装完成！工作台为主程序: $installDir\启动控制台.vbs" -ForegroundColor Green
Write-Host "  提示: 请先确认 $installDir\config.yaml 中的模拟器路径与实例名" -ForegroundColor Yellow
Write-Host "====================================================" -ForegroundColor Green

$ans = Read-Host "是否立即启动控制台？(Y/N，默认 Y)"
if (-not $ans -or $ans.Trim().ToUpper() -eq "Y") {
    Start-Process -FilePath "$env:SystemRoot\System32\wscript.exe" -ArgumentList "`"$(Join-Path $installDir '启动控制台.vbs')`"" -WorkingDirectory $installDir
}
exit 0
