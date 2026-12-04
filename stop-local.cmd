@echo off
setlocal
pushd "%~dp0"
docker compose down
set "EXITCODE=%ERRORLEVEL%"
popd
if not "%EXITCODE%"=="0" echo No se pudo detener el proyecto con Docker Compose.
exit /b %EXITCODE%
