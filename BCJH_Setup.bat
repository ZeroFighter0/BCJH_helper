@echo off
chcp 65001 >nul
title BCJH Helper Setup
setlocal enabledelayedexpansion

set "REPO_URL=https://github.com/ZeroFighter0/BCJH_helper.git"
set "ZIP_URL=https://github.com/ZeroFighter0/BCJH_helper/archive/refs/heads/main.zip"
if exist "D:\" (
    set "DEFAULT_DIR=D:\BCJH_helper"
) else (
    set "DEFAULT_DIR=%USERPROFILE%\BCJH_helper"
)

echo ====================================================
echo   BCJH Helper - Setup (Install / Update / Uninstall)
echo ====================================================
echo   1) Install / Repair environment (default)
echo   2) Uninstall
echo   0) Exit
echo.
set "MODE="
set /p "MODE=Select (1/2/0, default 1): "
if "%MODE%"=="" set "MODE=1"
if "%MODE%"=="0" exit /b 0
if "%MODE%"=="2" goto :UNINSTALL

:INSTALL
echo.
set "INSTALL_DIR="
set /p "INSTALL_DIR=Install directory (Enter for %DEFAULT_DIR%): "
if "%INSTALL_DIR%"=="" set "INSTALL_DIR=%DEFAULT_DIR%"
set "INSTALL_DIR=%INSTALL_DIR:"=%"
echo Target directory: "%INSTALL_DIR%"

echo.
echo ==^> [1/4] Checking Git...
set "GIT_EXE="
where git >nul 2>&1 && set "GIT_EXE=git"
if "%GIT_EXE%"=="" if exist "%ProgramFiles%\Git\cmd\git.exe" set "GIT_EXE=%ProgramFiles%\Git\cmd\git.exe"
if "%GIT_EXE%"=="" if exist "%ProgramFiles(x86)%\Git\cmd\git.exe" set "GIT_EXE=%ProgramFiles(x86)%\Git\cmd\git.exe"
if "%GIT_EXE%"=="" if exist "%LocalAppData%\Programs\Git\cmd\git.exe" set "GIT_EXE=%LocalAppData%\Programs\Git\cmd\git.exe"

if "%GIT_EXE%"=="" (
    where winget >nul 2>&1
    if not errorlevel 1 (
        echo Git not found, installing Git via winget...
        winget install --id Git.Git -e --accept-package-agreements --accept-source-agreements
        if exist "%ProgramFiles%\Git\cmd\git.exe" set "GIT_EXE=%ProgramFiles%\Git\cmd\git.exe"
    )
)

echo.
echo ==^> [2/4] Downloading latest code from GitHub...
if not "%GIT_EXE%"=="" (
    if exist "%INSTALL_DIR%\.git" (
        pushd "%INSTALL_DIR%"
        "%GIT_EXE%" fetch origin
        "%GIT_EXE%" pull --ff-only origin main
        popd
    ) else (
        "%GIT_EXE%" clone "%REPO_URL%" "%INSTALL_DIR%"
        if errorlevel 1 (
            echo [ERROR] git clone failed. Check network or proxy.
            pause
            exit /b 1
        )
    )
) else (
    echo Git not available, downloading main.zip via curl...
    set "ZIP_FILE=%TEMP%\bcjh_main.zip"
    set "EXT_DIR=%TEMP%\bcjh_ext_%RANDOM%"
    curl -L -o "!ZIP_FILE!" "%ZIP_URL%"
    if errorlevel 1 (
        echo [ERROR] Failed to download from GitHub.
        pause
        exit /b 1
    )
    mkdir "!EXT_DIR!" >nul 2>&1
    tar -xf "!ZIP_FILE!" -C "!EXT_DIR!"
    if not exist "%INSTALL_DIR%" mkdir "%INSTALL_DIR%"
    xcopy /E /Y /I "!EXT_DIR!\BCJH_helper-main\*" "%INSTALL_DIR%\" >nul
    del /f /q "!ZIP_FILE!" >nul 2>&1
    rmdir /s /q "!EXT_DIR!" >nul 2>&1
)

echo.
echo ==^> [3/4] Checking Python 3.10+...
set "PY_EXE="
for %%V in (3.12 3.11 3.13 3.10 3.14) do (
    if "!PY_EXE!"=="" (
        py -%%V -c "import sys" >nul 2>&1
        if not errorlevel 1 (
            for /f "delims=" %%P in ('py -%%V -c "import sys; print(sys.executable)"') do set "PY_EXE=%%P"
        )
    )
)
if "%PY_EXE%"=="" (
    for /f "delims=" %%P in ('where python 2^>nul') do (
        echo %%P | findstr /I "WindowsApps" >nul
        if errorlevel 1 (
            "%%P" -c "import sys; exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
            if not errorlevel 1 if "!PY_EXE!"=="" set "PY_EXE=%%P"
        )
    )
)
if "%PY_EXE%"=="" (
    where winget >nul 2>&1
    if not errorlevel 1 (
        echo Python 3.10+ not found, installing Python 3.12 via winget...
        winget install --id Python.Python.3.12 -e --accept-package-agreements --accept-source-agreements
        for /f "delims=" %%P in ('py -3.12 -c "import sys; print(sys.executable)" 2^>nul') do set "PY_EXE=%%P"
    )
)
if "%PY_EXE%"=="" (
    echo [ERROR] Python 3.10+ not found. Please install Python 3.12 from python.org and retry.
    pause
    exit /b 1
)
echo Using Python: "%PY_EXE%"

echo.
echo ==^> [4/4] Creating .venv and installing dependencies...
set "VENV_PY=%INSTALL_DIR%\.venv\Scripts\python.exe"
if not exist "%VENV_PY%" (
    "%PY_EXE%" -m venv "%INSTALL_DIR%\.venv"
    if errorlevel 1 (
        echo [ERROR] Failed to create .venv
        pause
        exit /b 1
    )
)
"%VENV_PY%" -m pip install --upgrade pip
"%VENV_PY%" -m pip install -r "%INSTALL_DIR%\requirements.txt"
if errorlevel 1 (
    if exist "%INSTALL_DIR%\tools\pip_bootstrap.py" (
        "%VENV_PY%" "%INSTALL_DIR%\tools\pip_bootstrap.py" install --no-clean -r "%INSTALL_DIR%\requirements.txt"
    )
    if errorlevel 1 (
        echo [ERROR] Failed to install dependencies.
        pause
        exit /b 1
    )
)

echo.
set "MAKE_LNK="
set /p "MAKE_LNK=Create desktop shortcut? (Y/N, default Y): "
if "%MAKE_LNK%"=="" set "MAKE_LNK=Y"
if /I "%MAKE_LNK%"=="Y" (
    set "LNK_VBS=%TEMP%\bcjh_mklnk_%RANDOM%.vbs"
    > "!LNK_VBS!" echo Set sh = CreateObject("WScript.Shell")
    >> "!LNK_VBS!" echo Set sc = sh.CreateShortcut(sh.SpecialFolders("Desktop") ^& "\BCJH Helper.lnk")
    >> "!LNK_VBS!" echo sc.TargetPath = "%SystemRoot%\System32\wscript.exe"
    >> "!LNK_VBS!" echo sc.Arguments = """%INSTALL_DIR%\启动控制台.vbs"""
    >> "!LNK_VBS!" echo sc.WorkingDirectory = "%INSTALL_DIR%"
    >> "!LNK_VBS!" echo sc.Save
    cscript //nologo "!LNK_VBS!"
    del /f /q "!LNK_VBS!" >nul 2>&1
)

echo.
echo ====================================================
echo   Setup complete! Main program: %INSTALL_DIR%\启动控制台.vbs
echo   Please check emulator path in %INSTALL_DIR%\config.yaml
echo ====================================================
set "RUN_NOW="
set /p "RUN_NOW=Launch BCJH Helper now? (Y/N, default Y): "
if "%RUN_NOW%"=="" set "RUN_NOW=Y"
if /I "%RUN_NOW%"=="Y" (
    start "" "%SystemRoot%\System32\wscript.exe" "%INSTALL_DIR%\启动控制台.vbs"
)
exit /b 0

:UNINSTALL
echo.
set "TARGET_DIR="
set /p "TARGET_DIR=Directory to uninstall (Enter for %DEFAULT_DIR%): "
if "%TARGET_DIR%"=="" set "TARGET_DIR=%DEFAULT_DIR%"
set "TARGET_DIR=%TARGET_DIR:"=%"

if not exist "%TARGET_DIR%" (
    echo [ERROR] Directory not found: "%TARGET_DIR%"
    pause
    exit /b 1
)
if not exist "%TARGET_DIR%\main.py" if not exist "%TARGET_DIR%\启动控制台.vbs" (
    echo [ERROR] Not a valid BCJH directory: "%TARGET_DIR%"
    pause
    exit /b 1
)

echo About to delete "%TARGET_DIR%" and all its files!
set "CONFIRM="
set /p "CONFIRM=Confirm uninstall? (Y/N, default N): "
if /I not "%CONFIRM%"=="Y" (
    echo Uninstall cancelled.
    exit /b 0
)

if exist "%USERPROFILE%\Desktop\BCJH Helper.lnk" del /f /q "%USERPROFILE%\Desktop\BCJH Helper.lnk" >nul 2>&1
if exist "%USERPROFILE%\Desktop\爆炒江湖控制台.lnk" del /f /q "%USERPROFILE%\Desktop\爆炒江湖控制台.lnk" >nul 2>&1
rmdir /s /q "%TARGET_DIR%"
echo Uninstall complete.
pause
exit /b 0
