@echo off
REM ClipForge GTA 6 Shorts Automation Platform v1.0.0
REM Windows 11 Production Launcher

setlocal enabledelayedexpansion
cd /d "%~dp0"

echo =======================================================
echo   ClipForge v1.0.0 - GTA 6 Shorts Automation Platform
echo   Local-First AI Studio (RTX 5060 + Intel Ultra 7)
echo =======================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found in %CD%\.venv
    echo Run setup_windows.bat first to initialize dependencies.
    echo.
    pause
    exit /b 1
)

REM Check if port 8800 is already in use
netstat -ano | findstr :8800 | findstr LISTENING >nul
if %errorlevel% equ 0 (
    echo [NOTICE] ClipForge server is ALREADY running on port 8800!
    echo [ClipForge] Opening dashboard in your browser: http://localhost:8800
    start http://localhost:8800
    echo.
    echo =======================================================
    echo   Dashboard is active at: http://localhost:8800
    echo   To stop the existing server, run: stop.bat
    echo =======================================================
    echo.
    pause
    exit /b 0
)

echo [ClipForge] Opening browser on http://localhost:8800 ...
start "" http://localhost:8800

echo [ClipForge] Starting Uvicorn backend server on 127.0.0.1:8800 ...
echo [ClipForge] Press Ctrl+C in this window to stop the server.
echo.
.venv\Scripts\python.exe -m uvicorn clipforge.server:app --host 127.0.0.1 --port 8800 --log-level info
if %errorlevel% neq 0 (
    echo.
    echo [ERROR] Server exited with code %errorlevel%.
    pause
)
