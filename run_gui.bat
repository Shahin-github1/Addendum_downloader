@echo off
title AMC Addendum ^& Notice Downloader by Shahin
cd /d "%~dp0"

echo ================================================================
echo    Launching AMC Addendum ^& Notice Downloader by Shahin (GUI)
echo ================================================================
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python was not found in PATH. Please install Python 3.10+ first.
    pause
    exit /b 1
)

python gui_app.py
if errorlevel 1 (
    echo.
    echo [ERROR] GUI exited with an error. See message above.
    pause
    exit /b 1
)
