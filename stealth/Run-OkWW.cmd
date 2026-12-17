@echo off
rem ==========================================================================
rem  ok-ww stealth launcher v2  (ASCII only: cmd parses this file with the
rem  console code page, run.ps1 carries the Chinese output)
rem
rem      Run-OkWW.cmd                     double click, elevates itself
rem      Run-OkWW.cmd -Yes                start even if a surface is exposed
rem      Run-OkWW.cmd -SkipCheck          skip the pre-flight check
rem      Run-OkWW.cmd -NoLaunch           deploy + check only
rem      Run-OkWW.cmd -Target "D:\ok-ww"  explicit install directory
rem      Run-OkWW.cmd -Restore            revert the framework to pristine
rem ==========================================================================
chcp 65001 >nul
setlocal
fltmc >nul 2>&1
if errorlevel 1 (
    set "STEALTH_SELF=%~f0"
    set "STEALTH_ARGS=%*"
    powershell -NoProfile -WindowStyle Hidden -Command "$a=$env:STEALTH_ARGS; if ($a) { Start-Process -FilePath $env:STEALTH_SELF -Verb RunAs -WindowStyle Hidden -ArgumentList $a } else { Start-Process -FilePath $env:STEALTH_SELF -Verb RunAs -WindowStyle Hidden }"
    exit /b
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1" %*
set "RC=%ERRORLEVEL%"

echo.
if not "%RC%"=="0" (
    echo [exit code %RC%]
    pause
)
rem 检测全部收敛（RC=0）时自动关窗，与 coco-ww-GB 行为一致
exit /b %RC%