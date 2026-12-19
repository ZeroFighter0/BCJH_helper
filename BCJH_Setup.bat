@echo off
chcp 65001 >nul
title BCJH Helper Setup
setlocal enabledelayedexpansion

set "REPO_URL=https://github.com/ZeroFighter0/BCJH_helper.git"
set "ZIP_URL=https://github.com/ZeroFighter0/BCJH_helper/archive/refs/heads/main.zip"
set "DEFAULT_DIR=%USERPROFILE%\BCJH_helper"
if exist "D:\" set "DEFAULT_DIR=D:\BCJH_helper"

echo ====================================================
echo   BCJH Helper - Setup
echo ====================================================
echo   1. Install / Repair environment
echo   2. Uninstall
echo   0. Exit
echo.
set "MODE="
set /p "MODE=Select [1/2/0, default 1]: "
if "%MODE%"=="" set "MODE=1"
if "%MODE%"=="0" exit /b 0
if "%MODE%"=="2" goto :UNINSTALL

:INSTALL
echo.
set "INSTALL_DIR="
set /p "INSTALL_DIR=Install directory [Enter for %DEFAULT_DIR%]: "
if "%INSTALL_DIR%"=="" set "INSTALL_DIR=%DEFAULT_DIR%"
set "INSTALL_DIR=%INSTALL_DIR:"=%"
echo Target directory: "%INSTALL_DIR%"

echo.
echo [1/4] Checking Git...
set "GIT_EXE="
where git >nul 2>&1
if not errorlevel 1 set "GIT_EXE=git"
if "%GIT_EXE%"=="" if exist "%ProgramFiles%\Git\cmd\git.exe" set "GIT_EXE=%ProgramFiles%\Git\cmd\git.exe"
if "%GIT_EXE%"=="" if exist "%ProgramFiles(x86)%\Git\cmd\git.exe" set "GIT_EXE=%ProgramFiles(x86)%\Git\cmd\git.exe"
if "%GIT_EXE%"=="" if exist "%LocalAppData%\Programs\Git\cmd\git.exe" set "GIT_EXE=%LocalAppData%\Programs\Git\cmd\git.exe"

if not "%GIT_EXE%"=="" goto :FETCH_CODE
where winget >nul 2>&1
if errorlevel 1 goto :FETCH_CODE
echo Git not found, installing Git via winget...
winget install --id Git.Git -e --accept-package-agreements --accept-source-agreements
if exist "%ProgramFiles%\Git\cmd\git.exe" set "GIT_EXE=%ProgramFiles%\Git\cmd\git.exe"
if "%GIT_EXE%"=="" if exist "%LocalAppData%\Programs\Git\cmd\git.exe" set "GIT_EXE=%LocalAppData%\Programs\Git\cmd\git.exe"

:FETCH_CODE
echo.
echo [2/4] Downloading latest code from GitHub...
if "%GIT_EXE%"=="" goto :DOWNLOAD_ZIP
if exist "%INSTALL_DIR%\.git" goto :GIT_PULL

"%GIT_EXE%" clone "%REPO_URL%" "%INSTALL_DIR%"
if not errorlevel 1 goto :CHECK_PYTHON
echo [ERROR] git clone failed. Please check network or proxy.
pause
exit /b 1

:GIT_PULL
pushd "%INSTALL_DIR%"
"%GIT_EXE%" fetch origin
"%GIT_EXE%" pull --ff-only origin main
popd
goto :CHECK_PYTHON

:DOWNLOAD_ZIP
echo Git not available, downloading main.zip via curl...
set "ZIP_FILE=%TEMP%\bcjh_main.zip"
set "EXT_DIR=%TEMP%\bcjh_ext_%RANDOM%"
curl -L -o "%ZIP_FILE%" "%ZIP_URL%"
if errorlevel 1 goto :ZIP_ERR
mkdir "%EXT_DIR%" >nul 2>&1
tar -xf "%ZIP_FILE%" -C "%EXT_DIR%"
if errorlevel 1 goto :ZIP_ERR
if not exist "%INSTALL_DIR%" mkdir "%INSTALL_DIR%"
xcopy /E /Y /I "%EXT_DIR%\BCJH_helper-main\*" "%INSTALL_DIR%\" >nul
del /f /q "%ZIP_FILE%" >nul 2>&1
rmdir /s /q "%EXT_DIR%" >nul 2>&1
goto :CHECK_PYTHON

:ZIP_ERR
echo [ERROR] Failed to download or extract code from GitHub.
pause
exit /b 1

:CHECK_PYTHON
echo.
echo [3/4] Checking Python 3.10+...
set "PY_EXE="
for %%V in (3.12 3.11 3.13 3.10 3.14) do call :TRY_PY_LAUNCHER %%V
if not "%PY_EXE%"=="" goto :FOUND_PYTHON

for /f "delims=" %%P in ('where python 2^>nul') do call :TRY_PY_EXE "%%P"
if not "%PY_EXE%"=="" goto :FOUND_PYTHON

for %%D in (Python312 Python311 Python313 Python310 Python314) do call :TRY_PY_EXE "%LocalAppData%\Programs\Python\%%D\python.exe"
if not "%PY_EXE%"=="" goto :FOUND_PYTHON

where winget >nul 2>&1
if errorlevel 1 goto :NO_PYTHON
echo Python 3.10+ not found, installing Python 3.12 via winget...
winget install --id Python.Python.3.12 -e --accept-package-agreements --accept-source-agreements
call :TRY_PY_LAUNCHER 3.12
if not "%PY_EXE%"=="" goto :FOUND_PYTHON
call :TRY_PY_EXE "%LocalAppData%\Programs\Python\Python312\python.exe"
if not "%PY_EXE%"=="" goto :FOUND_PYTHON

:NO_PYTHON
echo [ERROR] Python 3.10+ not found. Please install Python 3.12 from python.org and retry.
pause
exit /b 1

:TRY_PY_LAUNCHER
if not "%PY_EXE%"=="" exit /b 0
py -%1 -c "import sys" >nul 2>&1
if errorlevel 1 exit /b 0
for /f "delims=" %%P in ('py -%1 -c "import sys; print(sys.executable)"') do set "PY_EXE=%%P"
exit /b 0

:TRY_PY_EXE
if not "%PY_EXE%"=="" exit /b 0
if not exist "%~1" exit /b 0
echo %~1 | findstr /I "WindowsApps" >nul
if not errorlevel 1 exit /b 0
"%~1" -c "import sys; raise SystemExit(0 if sys.version_info[0]==3 and sys.version_info[1]>=10 else 1)" >nul 2>&1
if not errorlevel 1 set "PY_EXE=%~1"
exit /b 0

:FOUND_PYTHON
echo Using Python: "%PY_EXE%"

echo.
echo [4/4] Creating .venv and installing dependencies...
set "VENV_PY=%INSTALL_DIR%\.venv\Scripts\python.exe"
if exist "%VENV_PY%" goto :INSTALL_DEPS
"%PY_EXE%" -m venv "%INSTALL_DIR%\.venv"
if not errorlevel 1 goto :INSTALL_DEPS
echo [ERROR] Failed to create .venv.
pause
exit /b 1

:INSTALL_DEPS
"%VENV_PY%" -m pip install --upgrade pip
"%VENV_PY%" -m pip install -r "%INSTALL_DIR%\requirements.txt"
if not errorlevel 1 goto :ASK_SHORTCUT
if not exist "%INSTALL_DIR%\tools\pip_bootstrap.py" goto :DEPS_ERR
"%VENV_PY%" "%INSTALL_DIR%\tools\pip_bootstrap.py" install --no-clean -r "%INSTALL_DIR%\requirements.txt"
if not errorlevel 1 goto :ASK_SHORTCUT

:DEPS_ERR
echo [ERROR] Failed to install dependencies.
pause
exit /b 1

:ASK_SHORTCUT
echo.
set "MAKE_LNK="
set /p "MAKE_LNK=Create desktop shortcut? [Y/N, default Y]: "
if "%MAKE_LNK%"=="" set "MAKE_LNK=Y"
if /I not "%MAKE_LNK%"=="Y" goto :DONE_MSG

set "LNK_VBS=%TEMP%\bcjh_mklnk_%RANDOM%.vbs"
> "%LNK_VBS%" echo Set sh = CreateObject("WScript.Shell")
>> "%LNK_VBS%" echo Set sc = sh.CreateShortcut(sh.SpecialFolders("Desktop") ^& "\BCJH Helper.lnk")
>> "%LNK_VBS%" echo sc.TargetPath = "%SystemRoot%\System32\wscript.exe"
>> "%LNK_VBS%" echo sc.Arguments = """%INSTALL_DIR%\启动控制台.vbs"""
>> "%LNK_VBS%" echo sc.WorkingDirectory = "%INSTALL_DIR%"
>> "%LNK_VBS%" echo sc.Save
cscript //nologo "%LNK_VBS%"
del /f /q "%LNK_VBS%" >nul 2>&1

:DONE_MSG
echo.
echo ====================================================
echo   Setup complete! Main program: %INSTALL_DIR%\启动控制台.vbs
echo   Please check emulator path in %INSTALL_DIR%\config.yaml
echo ====================================================
set "RUN_NOW="
set /p "RUN_NOW=Launch BCJH Helper now? [Y/N, default Y]: "
if "%RUN_NOW%"=="" set "RUN_NOW=Y"
if /I "%RUN_NOW%"=="Y" start "" "%SystemRoot%\System32\wscript.exe" "%INSTALL_DIR%\启动控制台.vbs"
pause
exit /b 0

:UNINSTALL
echo.
set "TARGET_DIR="
set /p "TARGET_DIR=Directory to uninstall [Enter for %DEFAULT_DIR%]: "
if "%TARGET_DIR%"=="" set "TARGET_DIR=%DEFAULT_DIR%"
set "TARGET_DIR=%TARGET_DIR:"=%"

if exist "%TARGET_DIR%" goto :CHECK_UNINSTALL_DIR
echo [ERROR] Directory not found: "%TARGET_DIR%"
pause
exit /b 1

:CHECK_UNINSTALL_DIR
if exist "%TARGET_DIR%\main.py" goto :CONFIRM_UNINSTALL
if exist "%TARGET_DIR%\启动控制台.vbs" goto :CONFIRM_UNINSTALL
echo [ERROR] Not a valid BCJH directory: "%TARGET_DIR%"
pause
exit /b 1

:CONFIRM_UNINSTALL
echo About to delete "%TARGET_DIR%" and all its files!
set "CONFIRM="
set /p "CONFIRM=Confirm uninstall? [Y/N, default N]: "
if /I not "%CONFIRM%"=="Y" goto :CANCEL_UNINSTALL

if exist "%USERPROFILE%\Desktop\BCJH Helper.lnk" del /f /q "%USERPROFILE%\Desktop\BCJH Helper.lnk" >nul 2>&1
if exist "%USERPROFILE%\Desktop\爆炒江湖控制台.lnk" del /f /q "%USERPROFILE%\Desktop\爆炒江湖控制台.lnk" >nul 2>&1
rmdir /s /q "%TARGET_DIR%"
echo Uninstall complete.
pause
exit /b 0

:CANCEL_UNINSTALL
echo Uninstall cancelled.
pause
exit /b 0
