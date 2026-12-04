@echo off
setlocal
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-local.ps1"
set "EXITCODE=%ERRORLEVEL%"
if not "%EXITCODE%"=="0" (
    echo.
    echo No se pudo iniciar UniFood Campus. Revisa el mensaje anterior.
    pause
)
exit /b %EXITCODE%
