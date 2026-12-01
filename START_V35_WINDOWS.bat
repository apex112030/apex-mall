@echo off
cd /d "%~dp0"
if not exist .env (
  copy .env.example .env
  echo IMPORTANT: Edit .env and set a strong EPMS_ADMIN_PASSWORD before starting.
  notepad .env
  pause
  exit /b 1
)
docker compose up -d --build
if errorlevel 1 (
  echo Failed to start EPMS V35. Check Docker Desktop and .env.
  pause
  exit /b 1
)
echo EPMS V35 started. Open http://localhost:8080
pause
