@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === 爆炒江湖自动化 · 初始化环境 ===
if not exist ".venv\Scripts\python.exe" (
    echo 正在创建虚拟环境 .venv ...
    python -m venv .venv
    if errorlevel 1 (
        echo 创建虚拟环境失败，请确认已安装 Python 3.10+ 并加入 PATH
        pause
        exit /b 1
    )
)
echo 正在安装依赖...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo 常规安装失败，尝试使用 pip_bootstrap ...
    ".venv\Scripts\python.exe" tools\pip_bootstrap.py install --no-clean -r requirements.txt
)
echo.
echo 环境就绪！请确认 config.yaml 中的 MuMu 路径与实例名后，双击「启动控制台.vbs」即可运行。
pause
