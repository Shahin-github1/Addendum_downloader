@echo off
title Build AMC Addendum Downloader EXE
cd /d "%~dp0"

echo ================================================================
echo    Building AMC Addendum ^& Notice Downloader by Shahin (.exe)
echo ================================================================
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python was not found in PATH. Please install Python 3.10+ first.
    pause
    exit /b 1
)

python -m PyInstaller --noconfirm --onedir --windowed --name "AMC_Addendum_Downloader" ^
    --add-data "config;config" ^
    --collect-all "playwright" ^
    --hidden-import "openpyxl" ^
    --hidden-import "lxml" ^
    --hidden-import "lxml.html" ^
    --hidden-import "requests" ^
    --hidden-import "urllib3" ^
    --hidden-import "main" ^
    --hidden-import "engine" ^
    --hidden-import "engine.browser_manager" ^
    --hidden-import "engine.date_utils" ^
    --hidden-import "engine.downloader" ^
    --hidden-import "engine.excel_reporter" ^
    --hidden-import "engine.excel_tracker" ^
    --hidden-import "engine.extractor" ^
    --hidden-import "engine.filter_config" ^
    --hidden-import "engine.models" ^
    --hidden-import "engine.run_logger" ^
    --hidden-import "engine.stopping_policy" ^
    --hidden-import "engine.pages" ^
    --hidden-import "engine.pages.api_pages" ^
    --hidden-import "engine.pages.base_page" ^
    --hidden-import "engine.pages.interactive_pages" ^
    --hidden-import "engine.pages.registry" ^
    gui_app.py

if errorlevel 1 (
    echo.
    echo [ERROR] PyInstaller build failed. See output above.
    pause
    exit /b 1
)

if not exist "dist\AMC_Addendum_Downloader\config" mkdir "dist\AMC_Addendum_Downloader\config"
copy /Y "config\amc_catalog.json" "dist\AMC_Addendum_Downloader\config\amc_catalog.json" >nul
copy /Y "config\amc_filters.json" "dist\AMC_Addendum_Downloader\config\amc_filters.json" >nul

echo.
echo ================================================================
echo    Build Completed Successfully!
echo    EXE Location : dist\AMC_Addendum_Downloader\AMC_Addendum_Downloader.exe
echo.
echo    Note: On a new PC, either Google Chrome/Edge must be installed,
echo          or run: python -m playwright install chromium
echo ================================================================
echo.
pause
