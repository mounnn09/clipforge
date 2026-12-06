# CLIPFORGE OPERATIONAL TROUBLESHOOTING GUIDE (V1.0.0)

This guide provides deterministic troubleshooting steps for common operational issues encountered during installation, execution, rendering, and publishing with ClipForge v1.0.0.

---

## 1. Port 8800 Already In Use / Web Dashboard Unreachable

### Symptom:
Launching the server yields `[Errno 10048] error while attempting to bind on address ('127.0.0.1', 8800): only one usage of each socket address is normally permitted`.

### Cause:
A previous ClipForge process or another local development service is holding port 8800.

### Solution:
1. **Automated Fix:** Double-click `stop.bat` in the project root directory. This script automatically queries `netstat`, discovers the PID listening on port 8800, and terminates it gracefully.
2. **Manual PowerShell Fix:**
   ```powershell
   Get-Process -Id (Get-NetTCPConnection -LocalPort 8800).OwningProcess | Stop-Process -Force
   ```
3. **Re-launch:** Run `run.bat`. The launcher automatically confirms the port is clear before starting.

---

## 2. GPU Out-of-Memory (OOM) or CUDA Driver Timeout

### Symptom:
`RuntimeError: CUDA out of memory` or `nvenc: Out of memory` during simultaneous transcription and rendering.

### Cause:
Running concurrent memory-intensive tasks outside the centralized GPU mutex lock.

### Solution:
1. ClipForge v1.0.0 includes a thread-safe `GPULockContext` (`clipforge/hardware.py`). Verify that third-party scripts are not invoking Whisper or Kokoro outside the orchestrator.
2. Inspect the **System Health** tab (`#health`) on the dashboard to check live VRAM usage.
3. If background applications (e.g., modern games or 3D software) are consuming VRAM, close them to ensure at least 2.5 GB of free VRAM is available for the RTX 5060 Laptop GPU.
4. **Temporary Files Cleanup:** Click the "Clean Temporary Files" button in the System Health tab to purge cached render frames.

---

## 3. FFmpeg NVENC Hardware Encoding Errors

### Symptom:
`Driver does not support the required nvenc API version` or `Cannot load nvcuda.dll`.

### Cause:
Outdated NVIDIA GPU drivers or mismatched NVENC API bindings.

### Solution:
1. Ensure your NVIDIA Game Ready or Studio Driver is updated to version 550.00 or higher (RTX 50-series requires modern Ada/Blackwell driver releases).
2. Test NVENC availability directly from the terminal:
   ```cmd
   ffmpeg -f lavfi -i color=c=black:s=1080x1920:d=1 -c:v h264_nvenc -y test_nvenc.mp4
   ```
3. If NVENC fails, ClipForge automatically falls back to software encoding (`libx264`) with CPU multithreading enabled.

---

## 4. Kokoro-82M ONNX Speech Synthesis Failures

### Symptom:
`FileNotFoundError: kokoro-v0_19.onnx not found` or `ONNXRuntimeError: DirectML execution provider failed`.

### Cause:
Model weights missing from the local cache or corrupted ONNX download.

### Solution:
1. ClipForge automatically manages model caching under `clipforge/models/` or the user cache directory.
2. Verify model file integrity:
   - File name: `kokoro-v0_19.onnx`
   - Approximate file size: ~350 MB
   - Voice style file: `voices.json` (~12 MB)
3. If running on battery power, Windows power throttling may restrict DirectML acceleration. Plug in the laptop power adapter to restore full performance.

---

## 5. Faster Whisper Transcriber Issues

### Symptom:
Subtitles are not generated or audio transcription times out.

### Cause:
Audio stream contains corrupt timestamps or no recognizable speech track.

### Solution:
1. ClipForge isolates the audio track to an intermediate 16kHz mono WAV file before feeding Faster Whisper.
2. If the video is purely ambient gameplay without speech, Faster Whisper will return an empty transcript. ClipForge gracefully detects this and transitions to the *Ambient Scenic* commentary mode, generating original contextual narration rather than failing.

---

## 6. YouTube OAuth 2.0 Authorization & Quota Errors

### Symptom:
`Token has been expired or revoked` or `403 Quota Exceeded: The request cannot be completed because you have exceeded your quota`.

### Cause:
- Google OAuth refresh tokens expire if unused for extended periods or if the OAuth consent screen is in "Testing" mode (which limits token lifetime to 7 days).
- YouTube Data API v3 enforces a default daily quota of 10,000 units. Video uploads cost 1,600 units each.

### Solution:
1. **Re-authenticating:** In the **Publishing Studio** (`#publishing`), click "Disconnect YouTube", then click "Connect YouTube Channel" to initiate a fresh OAuth consent flow.
2. **Quota Management:** Up to 6 full video uploads per day can be executed within the free default quota. Additional videos should be stored in the **Shorts Library** as `approved` drafts for scheduled batch publishing across subsequent days.

---

## 7. Video Ingestion Errors (400 Bad Request)

### Symptom:
"Invalid file format" or "File size exceeds 2 GB limit" when uploading source footage.

### Cause:
Uploading unsupported video containers or corrupt video recordings.

### Solution:
1. Supported formats are strictly `.mp4`, `.mov`, `.mkv`, and `.webm`.
2. Ensure gameplay recordings are finalized in OBS or GeForce Experience prior to upload (unfinalized recordings missing MOOV atoms will be rejected).
3. Max file size is 2,048 MB (2 GB). For footage longer than 30 minutes, trim the highlight clip prior to ingestion.

