@echo off
chcp 65001 >nul
setlocal
fltmc >nul 2>&1
if errorlevel 1 (
    set "PYAPPIFY_SELF=%~f0"
    set "PYAPPIFY_ARGS=%*"
    powershell -NoProfile -WindowStyle Hidden -Command "$a=$env:PYAPPIFY_ARGS; if ($a) { Start-Process -FilePath $env:PYAPPIFY_SELF -Verb RunAs -WindowStyle Hidden -ArgumentList $a } else { Start-Process -FilePath $env:PYAPPIFY_SELF -Verb RunAs -WindowStyle Hidden }"
    exit /b
)
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONSTARTUP="
set "PYTHONUSERBASE="
set "PYTHONEXECUTABLE="
set "VIRTUAL_ENV="
set "CONDA_PREFIX="
set "CONDA_DEFAULT_ENV="
set "PYAPPIFY_APP_VERSION=v3.8.20"
set "PYAPPIFY_APP_STARTING_VERSION=v3.8.20"
set "PYAPPIFY_APP_PROFILE=China"
set "PYAPPIFY_APP_JSON_PATH=%~dp0data\apps\ok-ww\app.json"
set "PYAPPIFY_UPGRADEABLE=0"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUNBUFFERED=1"
set "PYTHONNOUSERSITE=1"
cd /d "%~dp0data\apps\ok-ww\working"
start "" "%~dp0data\apps\ok-ww\python\pythonw.exe" "%~dp0data\apps\ok-ww\working\main.py" %*
exit /b 0
