@echo off
cd /d "%~dp0"
docker compose down
echo EPMS V35 stopped. Persistent database volume was retained.
pause
