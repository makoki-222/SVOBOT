@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Python environment .venv was not found. See miniapp\MAX_SETUP.md.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m miniapp.max_server
if errorlevel 1 pause
endlocal
