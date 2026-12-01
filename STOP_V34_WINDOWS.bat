@echo off
cd /d "%~dp0"
docker compose down
echo EPMS V34 stopped. Persistent database volume is retained.
pause
