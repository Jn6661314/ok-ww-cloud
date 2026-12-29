@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PY="
if exist "%~dp0..\..\python\python.exe" set "PY=%~dp0..\..\python\python.exe"
if not defined PY if exist "%~dp0..\python\python.exe" set "PY=%~dp0..\python\python.exe"
if not defined PY set "PY=python"
echo [okww_host_bridge] 独立被控端启动中（不依赖 ok-ww 进程）...
echo [okww_host_bridge] 需要 Python 3.9+ 与 Pillow；对外监听会自动生成访问令牌并保存到 bridge_token.txt
"%PY%" "%~dp0okww_host_bridge.py" --bind 0.0.0.0 --port 8766 %*
echo.
pause