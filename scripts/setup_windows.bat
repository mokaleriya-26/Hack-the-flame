@echo off
setlocal enabledelayedexpansion

REM Cross-platform Milestone 1 setup script for Windows 10/11
cd /d "%~dp0\.."

echo === Hack the Flame 2.0 - Windows Setup ===

REM Find Python 3.11+ (prefer py launcher, fall back to python)
set "PYTHON_CMD="
where py >nul 2>&1
if %errorlevel%==0 (
    py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
    if !errorlevel!==0 set "PYTHON_CMD=py -3"
)
if not defined PYTHON_CMD (
    where python >nul 2>&1
    if %errorlevel%==0 (
        python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
        if !errorlevel!==0 set "PYTHON_CMD=python"
    )
)
if not defined PYTHON_CMD (
    echo [ERROR] Python 3.11 or newer was not found on PATH.
    echo         Install Python 3.11+ from https://www.python.org/downloads/windows/
    echo         and check "Add Python to PATH".
    exit /b 1
)

for /f "delims=" %%v in ('%PYTHON_CMD% -c "import sys; print(sys.version.split()[0])"') do set "PY_VER=%%v"
echo Using Python %PY_VER% (%PYTHON_CMD%)

if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment at .venv ...
    %PYTHON_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        exit /b 1
    )
) else (
    echo Existing virtual environment found at .venv
)

echo Upgrading pip and installing dependencies from requirements.txt ...
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 (
    echo [ERROR] Failed to upgrade pip.
    exit /b 1
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies from requirements.txt.
    exit /b 1
)

if not exist ".env" (
    if exist ".env.example" (
        copy /Y ".env.example" ".env" >nul
        echo Created .env from .env.example
    ) else (
        echo [ERROR] .env.example not found.
        exit /b 1
    )
) else (
    echo Existing .env found ^(leaving untouched^).
)

echo Validating configuration ...
".venv\Scripts\python.exe" -c "from app.config import get_settings; s = get_settings(); s.ensure_directories(); print(f'Config OK: {s.host}:{s.port} ({s.contract_version})')"
if errorlevel 1 (
    echo [ERROR] Configuration validation failed. Check your .env file.
    exit /b 1
)

echo.
echo Setup complete! Start the server with:
echo   scripts\run_windows.bat
exit /b 0
