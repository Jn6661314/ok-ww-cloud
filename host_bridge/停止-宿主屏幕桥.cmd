@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PY="
if exist "%~dp0..\..\python\python.exe" set "PY=%~dp0..\..\python\python.exe"
if not defined PY if exist "%~dp0..\python\python.exe" set "PY=%~dp0..\python\python.exe"
if not defined PY set "PY=python"
"%PY%" "%~dp0okww_host_bridge.py" --stop --bind 0.0.0.0 --port 8766 %*
echo.
pause