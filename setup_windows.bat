@echo off
REM ClipForge Windows setup script
REM Requires: Python 3.11+, FFmpeg on PATH, Node.js on PATH

setlocal
cd /d "%~dp0"

echo [1/4] Checking system requirements...
python --version >nul 2>&1 || (echo [ERROR] Python not found on PATH. & exit /b 1)
ffmpeg -version >nul 2>&1 || (echo [ERROR] FFmpeg not found on PATH. & exit /b 1)
node --version >nul 2>&1 || (echo [WARNING] Node.js not found - yt-dlp may fail on some YouTube URLs.)

echo [2/4] Creating virtual environment with Python 3.11...
if not exist ".venv" (
    py -3.11 -m venv .venv
)

echo [3/4] Installing Python dependencies...
.venv\Scripts\python.exe -m pip install --upgrade pip setuptools wheel
.venv\Scripts\python.exe -m pip install -r requirements.txt

echo [4/4] Setting up secrets template...
if not exist "secrets\keys.env" (
    copy secrets\keys.env.example secrets\keys.env
    echo [INFO] Created secrets\keys.env from template. Add your GEMINI_API_KEY there if you have one.
)

echo.
echo [ClipForge] Setup complete! Run run.bat to start the server.
echo [ClipForge] Open http://localhost:8800 in your browser.
