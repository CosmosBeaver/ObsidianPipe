@echo off
setlocal
:: Always work from the project folder, even when started elsewhere or "as administrator"
cd /d "%~dp0"
title ObsidianPipe One-Click Setup

echo ====================================================
echo          ObsidianPipe Automated Setup
echo ====================================================

:: Prefer Python 3.12 through the py launcher, else whatever "python" is on PATH.
:: (No %errorlevel% inside blocks: it is expanded before the block runs.)
set "PYTHON_CMD="
py -3.12 --version >nul 2>&1 && set "PYTHON_CMD=py -3.12"
if not defined PYTHON_CMD (python --version >nul 2>&1 && set "PYTHON_CMD=python")
if not defined PYTHON_CMD (
    echo [ERROR] Python is not installed or not in PATH! Please install Python 3.12.
    pause
    exit /b 1
)

echo [INFO] Using Python command: %PYTHON_CMD%

if not exist "venv_mineru\Scripts\activate.bat" (
    echo [INFO] Creating virtual environment venv_mineru...
    %PYTHON_CMD% -m venv venv_mineru
    if errorlevel 1 (
        echo [ERROR] Could not create the virtual environment.
        pause
        exit /b 1
    )
)

call venv_mineru\Scripts\activate.bat
python install.py
if errorlevel 1 (
    echo [ERROR] Installation failed. See the messages above.
    pause
    exit /b 1
)

echo.
echo Launching ObsidianPipe GUI...
python src/gui.py
pause
