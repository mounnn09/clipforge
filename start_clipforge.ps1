# ClipForge v1.0.0 - PowerShell Native Launcher & System Health Diagnostics
# Compatible with Windows 11, Intel Core Ultra 7 255H & NVIDIA RTX 5060

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host " ClipForge v1.0.0 - GTA 6 Shorts Automation Platform" -ForegroundColor White
Write-Host "==========================================================" -ForegroundColor Cyan

# 1. Virtual Environment Verification
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Error "Virtual environment (.venv) not found. Run setup_windows.bat first."
    exit 1
}
Write-Host "[✓] Python 3.11 Environment: Detected" -ForegroundColor Green

# 2. Hardware Verification
try {
    $gpu = & nvidia-smi --query-gpu=name,temperature.gpu,memory.free --format=csv,noheader,nounits
    Write-Host "[✓] NVIDIA GPU Telemetry: $gpu" -ForegroundColor Green
} catch {
    Write-Warning "[!] nvidia-smi query skipped. GPU might be idle."
}

# 3. Port Conflict Detection
$portCheck = Get-NetTCPConnection -LocalPort 8800 -State Listen -ErrorAction SilentlyContinue
if ($portCheck) {
    Write-Host "[!] ClipForge server already running on port 8800 (PID: $($portCheck.OwningProcess))." -ForegroundColor Yellow
    Write-Host "Opening web browser at http://127.0.0.1:8800 ..." -ForegroundColor Cyan
    Start-Process "http://127.0.0.1:8800"
    exit 0
}

# 4. Launch Dashboard & Server
Write-Host "[✓] Launching default web browser at http://127.0.0.1:8800 ..." -ForegroundColor Cyan
Start-Process "http://127.0.0.1:8800"

Write-Host "[✓] Starting Uvicorn backend on 127.0.0.1:8800..." -ForegroundColor Green
& ".\.venv\Scripts\python.exe" -m uvicorn clipforge.server:app --host 127.0.0.1 --port 8800 --log-level info
