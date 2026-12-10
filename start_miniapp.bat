@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Virtual environment not found. Follow README.md first.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -m miniapp.server --open-browser

if errorlevel 1 pause
