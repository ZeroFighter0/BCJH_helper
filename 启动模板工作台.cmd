@echo off
rem 双击打开模板工作台（不弹控制台窗口）
chcp 65001 >nul
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" "main.py" --label
