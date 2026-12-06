@echo off
setlocal
docker start unifood-frontend-check-postgres-1 >nul
if errorlevel 1 goto error
for /L %%i in (1,1,30) do (
  docker exec unifood-frontend-check-postgres-1 pg_isready -U unifood_admin -d unifood_frontend_demo >nul 2>&1
  if not errorlevel 1 goto ready
  timeout /t 1 /nobreak >nul
)
echo PostgreSQL DEMO no estuvo listo a tiempo.
pause
exit /b 1
:ready
docker start unifood-frontend-demo-api >nul
if errorlevel 1 goto error
docker start unifood-frontend-demo-worker >nul
if errorlevel 1 goto error
echo DEMO disponible en http://127.0.0.1:18081
start "" "http://127.0.0.1:18081/estudiantes/"
exit /b 0
:error
echo No se pudo iniciar la DEMO. Abre Docker Desktop y comprueba que los contenedores DEMO existen.
pause
exit /b 1
