@echo off
title Building Local ATS Executable
echo.
echo ============================================================
echo   Building Local ATS - AI CV Screening  (.exe)
echo ============================================================
echo.

REM Check Python is available
python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python is not installed or not in PATH.
    echo Install Python 3.10+ from https://www.python.org/downloads/
    pause
    exit /b 1
)

REM Install PyInstaller if not already installed
echo [1/3] Installing build dependencies...
python -m pip install pyinstaller --quiet
if errorlevel 1 (
    echo ERROR: Failed to install PyInstaller.
    pause
    exit /b 1
)

REM Install project dependencies
echo [2/3] Installing project dependencies...
python -m pip install -r requirements.txt --quiet
if errorlevel 1 (
    echo ERROR: Failed to install project dependencies.
    pause
    exit /b 1
)

REM Build the exe
echo [3/3] Building executable (this may take 2-5 minutes)...
echo.
python -m PyInstaller localats.spec --noconfirm
if errorlevel 1 (
    echo.
    echo ERROR: Build failed. Check the output above for details.
    pause
    exit /b 1
)

echo.
echo ============================================================
echo   BUILD SUCCESSFUL!
echo.
echo   Output:  dist\LocalATS.exe
echo.
echo   Share this single file. The recipient needs:
echo     1. Ollama installed and running (ollama.com)
echo     2. Internet on first launch: the most accurate model that fits
echo        the PC is downloaded automatically (qwen3:14b, about 9 GB, on a
echo        16 GB PC). Others can be downloaded in Settings - AI model.
echo.
echo   Double-click LocalATS.exe and it opens automatically.
echo ============================================================
echo.
pause
