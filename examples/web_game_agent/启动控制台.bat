@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动斗罗日常控制台...
python webui\server.py --open
pause
