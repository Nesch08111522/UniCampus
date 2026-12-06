@echo off
docker stop unifood-frontend-demo-worker unifood-frontend-demo-api unifood-frontend-check-postgres-1
if errorlevel 1 (
  echo No se pudo detener la DEMO. Comprueba Docker Desktop.
  pause
  exit /b 1
)
echo DEMO detenida. Sus datos de prueba permanecen guardados.
pause
