@echo off
rem ==========================================================================
rem  OK-WW custom build - stealth launcher (elevates itself)
rem  Double click to start with stealthfw + shadow runtime.
rem  The original ok-ww.exe stays available as a non-stealth fallback.
rem  Passes this package root to stealth\run.ps1 as -Target.
rem ==========================================================================
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

fltmc >nul 2>&1
if errorlevel 1 (
    set "STEALTH_SELF=%~f0"
    set "STEALTH_TARGET=%ROOT%"
    powershell -NoProfile -WindowStyle Hidden -Command "$a=@('-Target', ('"'+$env:STEALTH_TARGET+'"')); Start-Process -FilePath $env:STEALTH_SELF -Verb RunAs -WindowStyle Hidden -ArgumentList $a"
    exit /b
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\stealth\run.ps1" -Target "%ROOT%" %*
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" (
    echo [exit code %RC%]
    pause
)
exit /b %RC%
