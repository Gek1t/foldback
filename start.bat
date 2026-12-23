@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动 Foldback 本地文件整理器...
python foldback_app.py
pause
