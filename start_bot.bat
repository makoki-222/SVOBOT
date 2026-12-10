@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Virtual environment not found.
    echo Follow the setup steps in README.md first.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" bot.py

if errorlevel 1 (
    echo.
    echo The bot stopped with an error. Check bot.log for details.
    pause
)
