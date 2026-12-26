@echo off
setlocal enabledelayedexpansion

REM Cross-platform Milestone 1 run script for Windows 10/11
cd /d "%~dp0\.."

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found. Run scripts\setup_windows.bat first.
    exit /b 1
)

".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.11+ is required inside .venv. Recreate it with scripts\setup_windows.bat.
    exit /b 1
)

if not exist ".env" (
    if exist ".env.example" (
        copy /Y ".env.example" ".env" >nul
        echo Created .env from .env.example
    ) else (
        echo [WARNING] Neither .env nor .env.example found; using built-in defaults.
    )
)

for /f "tokens=1,2 delims=|" %%a in ('".venv\Scripts\python.exe" -c "from app.config import get_settings; s = get_settings(); s.ensure_directories(); print(f'{s.host}|{s.port}')"') do (
    set "CFG_HOST=%%a"
    set "CFG_PORT=%%b"
)
if errorlevel 1 (
    echo [ERROR] Configuration validation failed. Check your .env file.
    exit /b 1
)

if not defined HOST set "HOST=%CFG_HOST%"
if not defined PORT set "PORT=%CFG_PORT%"

echo === Starting Hack the Flame 2.0 Agent Search Engine ===
echo Server URL:       http://%HOST%:%PORT%
echo Health-check URL: http://%HOST%:%PORT%/health
echo.

".venv\Scripts\python.exe" server.py --host "%HOST%" --port "%PORT%"
exit /b %errorlevel%
