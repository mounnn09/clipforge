# CLIPFORGE USER GUIDE: OPERATIONAL MANUAL (V1.0.0)

Welcome to **ClipForge**, the autonomous, local-first GTA 6 YouTube Shorts creation studio. This guide provides comprehensive operational instructions for creators, editors, and automation operators.

---

## 1. Quickstart & Launching the Studio

ClipForge provides three convenient launcher scripts designed specifically for Windows 11:

### Recommended: Double-Click `run.bat`
- **Location:** Project root (`c:\Users\mounp\Desktop\6\clipforge\run.bat`)
- **Behavior:** 
  1. Activates Python 3.11 virtual environment (`.venv`).
  2. Inspects port `8800` for existing instances. If already running, it immediately opens your default browser to `http://127.0.0.1:8800`.
  3. If not running, it initializes the Uvicorn ASGI server and automatically launches the dashboard.

### Diagnostic Launcher: `start_clipforge.ps1`
- **Location:** Project root (`c:\Users\mounp\Desktop\6\clipforge\start_clipforge.ps1`)
- **Behavior:** Runs comprehensive pre-flight hardware and software diagnostics (NVIDIA GPU model, VRAM availability, FFmpeg NVENC status, Python version) before launching.

### Graceful Termination: `stop.bat`
- **Location:** Project root (`c:\Users\mounp\Desktop\6\clipforge\stop.bat`)
- **Behavior:** Identifies the exact PID listening on port 8800 and terminates it cleanly without leaving orphaned background processes.

---

## 2. Navigating the Unified 11-Tab Dashboard

Once loaded, access the dashboard at `http://127.0.0.1:8800`. The navigation bar provides one-click switching across 11 dedicated studios:

```
[📊 Overview] [⚡ Automation Studio] [🎬 Shorts Library] [🧠 AI Studio] [✂️ Editing Studio] 
[🎙️ Narration Studio] [🚀 Publishing Studio] [📁 Sources & Ingestion] [📈 Analytics] [💻 System Health] [⚙️ Settings]
```

### Tab 1: 📊 Overview (`#overview`)
- **Executive Summary:** Live metrics displaying total ingested sources, rendered Shorts, scheduled publications, and connected YouTube channels.
- **Hardware Telemetry Bar:** Real-time mini-gauges showing CPU load, RAM utilization, and GPU VRAM headroom.
- **Recent Shorts Grid:** Quick access to the most recently generated videos with inline playback and QA scores.

### Tab 2: ⚡ Automation Studio (`#automation`)
- **One-Click Autonomous Production:** The command center for hands-free video creation.
- **Profile Selector:** Choose from 8 pre-tuned production strategies (e.g., *GTA Hidden Details*, *Gaming Technology Explained*, *Cinematic Analysis*).
- **Source Footage Picker:** Select any ingested raw gameplay or trailer video.
- **Live 20-Stage Monitor:** Real-time visual progress tracker displaying the currently active stage, elapsed time, and logs.
- **Job Controls:** Pause, Resume, or Cancel any running automation pipeline on the fly.

### Tab 3: 🎬 Shorts Library (`#shorts`)
- **Asset Browser:** Filter generated Shorts by QA status (`technical_passed`, `editorial_review_required`, `approved`, `published`).
- **Interactive Review Modal:** Click any Short to open the full-screen inspector, complete with:
  - Video preview (default muted to prevent audio shock).
  - 14-Point Automated QA Gate checklist breakdown.
  - SEO Title, Description, and Hashtags.
  - Approve or Reject decision buttons.

### Tab 4: 🧠 AI Studio (`#aistudio`)
- **Multimodal Scene Breakdown:** View individual detected scenes with visual complexity, motion vectors, and detected objects.
- **Scripting Engine:** Review and manually edit AI-generated commentary scripts prior to voice synthesis.

### Tab 5: ✂️ Editing Studio (`#editing`)
- **Smart Reframing Inspector:** Visualizes the 9:16 vertical crop boundary over the original 16:9 widescreen footage.
- **Pacing & Layout Controls:** Choose between Dynamic Tracking, Split-Screen Action, or Ambient Blur modes.
- **Manual Crop Override:** Adjust X/Y focal coordinates and zoom multipliers.

### Tab 6: 🎙️ Narration Studio (`#narration`)
- **Neural Voice Selector:** Choose from Kokoro-82M ONNX voice personas:
  - `af_heart`: Warm, articulate narrator (ideal for documentaries and lore).
  - `am_adam`: Energetic, crisp male voice (ideal for high-action gameplay).
  - `af_sky`: Atmospheric, dynamic female voice (ideal for cinematic breakdowns).
  - `am_echo`: Deep, authoritative male voice.
- **Speech Controls:** Adjust speech rate (0.8x - 1.4x), audio volume, and game sound ducking level (-14dB recommended).
- **Live Audition:** Click "Test Voice" to hear synthetic speech locally in under 200ms.

### Tab 7: 🚀 Publishing Studio (`#publishing`)
- **YouTube Connection:** Authorize your YouTube channel via Google OAuth 2.0 with a single click.
- **Stage 19 Review Gate:** Unreviewed videos appear in the "Awaiting Review" queue. Review the QA gate checks and click **"Approve for Publishing"** to advance to Stage 20.
- **Scheduling Calendar:** Pick publish date, time, and privacy status (`public`, `unlisted`, `private`).

### Tab 8: 📁 Sources & Ingestion (`#sources`)
- **Drag-and-Drop Ingestion:** Drop local `.mp4`, `.mov`, `.mkv`, or `.webm` files directly into the browser.
- **Metadata Inspection:** View source duration, resolution, framerate, and audio channel configuration.
- **Automated Clipping:** Extract highlight candidate windows directly from the source manager.

### Tab 9: 📈 Analytics (`#analytics`)
- **Authentic Metrics:** Displays verified view counts, likes, and comments retrieved directly from YouTube Data API v3.
- **Zero Synthetic Data:** Clearly distinguishes live metrics from metrics requiring the YouTube Analytics API (watch time and viewer retention).

### Tab 10: 💻 System Health (`#health`)
- **Hardware Dashboard:** Comprehensive telemetry for Intel Core Ultra 7 255H, 24GB RAM, NVMe SSD storage, and RTX 5060 Laptop GPU.
- **GPU Lock Status:** View whether Kokoro TTS, Whisper, or NVENC holds the mutual exclusion lock.
- **One-Click Maintenance:** Click "Clean Temporary Files" to purge transient audio snippets, ASS files, and intermediate video frames to reclaim disk space.

### Tab 11: ⚙️ Settings (`#settings`)
- **Configuration Management:** Manage default video output paths, GPU encoder presets, and audio ducking parameters.
- **Profile Backup:** Export all production profiles to a single portable JSON file, or import external community profiles.

---

## 3. Step-by-Step One-Click Production Workflow

1. **Ingest Source Footage:**
   - Go to **📁 Sources & Ingestion** (`#sources`).
   - Drag and drop your raw GTA 6 gameplay recording (e.g., `gameplay_chase.mp4`).
   - Wait 2-3 seconds for instant local metadata validation.

2. **Launch Automation Job:**
   - Navigate to **⚡ Automation Studio** (`#automation`).
   - Select your desired **Production Profile** (e.g., *GTA Hidden Details*).
   - Select your ingested source file from the dropdown.
   - Click **"🚀 Start One-Click Production"**.

3. **Monitor Live Pipeline:**
   - Watch the 20-Stage progress tracker advance through Scene Detection, Vision Analysis, Narration, Reframing, and NVENC Hardware Rendering.
   - Total pipeline execution takes between 60 and 120 seconds.

4. **Pass Stage 19 Human Review Gate:**
   - Once Stage 18 completes, the job enters `awaiting_review`.
   - Open **🎬 Shorts Library** (`#shorts`) or **🚀 Publishing Studio** (`#publishing`).
   - Click the video card to inspect the render.
   - Review the **14-Point QA Gate Checklist** (confirming 1080x1920 9:16 resolution, AV sync, and subtitle placement).
   - Click **"Approve & Schedule"** to finalize the Short for automated YouTube publishing!

---

## 4. Tips for Maximum Engagement & Retention

- **Pacing:** Keep video durations between 18 and 28 seconds for the highest completion rates on YouTube Shorts.
- **Hook Timing:** Select the *Funny Gaming Moments* or *Action Vehicle* profiles for high-speed intros that hook viewers in the first 1.5 seconds.
- **Subtitles:** Always keep animated subtitles enabled; over 70% of Shorts viewers watch on mobile devices with muted audio initially.
- **Audio Balance:** Set game audio ducking to -14dB to ensure voice narration remains 100% intelligible over loud engine sound effects or gunfire.

