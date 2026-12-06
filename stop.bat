@echo off
REM ClipForge GTA 6 Shorts Automation Platform v1.0.0
REM Gracefully terminates ClipForge Uvicorn background server on port 8800

setlocal enabledelayedexpansion
echo [ClipForge] Checking for running server on port 8800...

set FOUND=0
for /f "tokens=5" %%a in ('netstat -ano ^| findstr :8800 ^| findstr LISTENING') do (
    set PID=%%a
    if not "!PID!"=="" (
        set FOUND=1
        echo [ClipForge] Terminating process PID !PID! on port 8800...
        taskkill /F /PID !PID! >nul 2>&1
    )
)

if !FOUND! equ 0 (
    echo [ClipForge] No active ClipForge server found listening on port 8800.
) else (
    echo [ClipForge] Server successfully terminated. Port 8800 is now free.
)
