# CLIPFORGE ARCHITECTURE & TECHNICAL SPECIFICATION (V1.0.0)

**System Architecture Document**  
**Version:** 1.0.0 Production  
**Target Platform:** Windows 11 (x86_64) | Intel Core Ultra 7 255H | NVIDIA RTX 5060 Laptop GPU (8GB) | 24GB RAM  

---

## 1. System Overview

ClipForge is an autonomous AI video production platform architected around a local-first, asynchronous event-driven design. It decouples high-throughput video processing from the interactive web user interface via non-blocking worker threads, thread-safe hardware locking, and an ACID-compliant SQLite datastore.

```mermaid
graph TB
    subgraph Frontend [Web Dashboard - Single Page App]
        UI[HTML5 / CSS3 / Vanilla JS]
        Router[Hash Router - 11 Tabs]
        Gauges[Telemetry & Job Pollers]
    end

    subgraph API [FastAPI Application Layer (127.0.0.1:8800)]
        Server[clipforge/server.py]
        AuthRouter[YouTube OAuth Router]
        JobRouter[Orchestrator Job Router]
        SourceRouter[Source Ingestion Router]
    end

    subgraph Orchestrator [Autonomous Workflow Engine]
        Workflow[clipforge/orchestrator.py - 20 Stages]
        State[Persistent JSON Checkpointer]
        Lock[GPULockContext - Concurrency Mutex]
    end

    subgraph AI [Local AI Inference Engines]
        Kokoro[Kokoro-82M ONNX TTS]
        Whisper[Faster Whisper Subtitle Transcriber]
        OpenCV[OpenCV Optical Flow & Saliency Tracker]
        VLM[Quantized Vision-Language Engine]
    end

    subgraph Media [Media Processing & Hardware Encoding]
        FFmpeg[FFmpeg h264_nvenc 8th Gen NVENC]
        AudioMixer[Dynamic Sidechain Ducking Mixer]
        Subtitles[ASS Word-Level Subtitle Engine]
    end

    subgraph QA [Quality Assurance & Editorial Guard]
        QAEval[clipforge/qa_engine.py - 14 Checks]
        HumanGate[Stage 19 Human Review Gate]
    end

    subgraph Storage [Persistent Storage]
        DB[(SQLite - clipforge.db)]
        Store[clipforge_store.json]
        Disk[Local Video & Audio Assets]
    end

    UI --> API
    API --> Orchestrator
    Orchestrator --> Lock
    Lock --> AI
    Lock --> Media
    Orchestrator --> QA
    QA --> HumanGate
    Orchestrator --> Storage
    API --> Storage
```

---

## 2. Component Breakdown

### 2.1 API & Communication Layer (`clipforge/server.py`)
- **Framework:** FastAPI with Uvicorn ASGI server.
- **Binding:** Strictly bound to loopback `127.0.0.1:8800` to prevent unauthorized network exposure.
- **Endpoints:** 82 registered REST API routes covering telemetry, profile management, orchestrator control, source ingestion, QA audits, and YouTube OAuth.

### 2.2 20-Stage Workflow Orchestrator (`clipforge/orchestrator.py`)
The orchestrator drives each video from raw source to finished YouTube Short across 20 atomic, recoverable stages:
1. `source_validation`: Validates container, video/audio streams, duration, and file health.
2. `video_ingestion`: Moves file to managed storage and registers unique source hash.
3. `scene_detection`: Detects cut boundaries and keyframe intervals via OpenCV.
4. `vision_analysis`: Evaluates visual action, object saliency, and composition.
5. `audio_transcription`: Generates full source transcript using Faster Whisper.
6. `contextual_understanding`: Identifies narrative themes and pacing hooks.
7. `clip_ranking`: Ranks candidate time-windows using multi-criteria scoring.
8. `commentary_generation`: Generates engaging, context-aware short-form commentary.
9. `editing_plan`: Compiles structured crop, zoom, and transition instructions.
10. `voice_synthesis`: Synthesizes studio-grade voiceover via Kokoro-82M ONNX.
11. `caption_alignment`: Produces word-level timestamps and styled ASS subtitles.
12. `video_reframing`: Executes subject-tracking 9:16 vertical crop.
13. `audio_mixing`: Mixes commentary over gameplay with -14dB sidechain ducking.
14. `hardware_rendering`: Hardware-accelerated encoding via `h264_nvenc`.
15. `quality_control`: Deterministic 14-point QA gate evaluation.
16. `editorial_verification`: Checks claims and applies promotional disclaimers.
17. `seo_generation`: Generates click-optimized titles, descriptions, and tags.
18. `thumbnail_generation`: Extracts highest-saliency frame as custom thumbnail.
19. `human_review`: **MANDATORY HUMAN APPROVAL GATE** (Job halts; sets `awaiting_review`).
20. `approved_publishing`: Uploads video and schedules publication via YouTube API.

### 2.3 Hardware Concurrency & Resource Guard (`clipforge/hardware.py`)
To prevent CUDA Out-Of-Memory (OOM) exceptions and GPU driver crashes on the 8GB RTX 5060 Laptop GPU, ClipForge implements a centralized mutex:
- **`GPULockContext`:** A re-entrant threading lock ensuring that VRAM-intensive tasks (Faster Whisper transcription, Kokoro ONNX model inference, and FFmpeg NVENC render passes) execute in strict mutual exclusion.
- **Safety Pre-Checks:** `check_render_safety()` verifies that host RAM has >= 1.5 GB free and NVMe storage has >= 2.0 GB headroom before approving any render pass.

---

## 3. Database Schema (`clipforge/database.py`)

ClipForge utilizes an ACID-compliant SQLite datastore (`data/clipforge.db`) with full foreign-key constraints and parameterized queries:

```mermaid
erDiagram
    SOURCES ||--o{ CLIPS : produces
    CLIPS ||--o{ DRAFTS : stores
    CLIPS ||--o{ PERMISSIONS : logs
    CLIPS ||--o{ JOBS : tracks
    CLIPS ||--o{ ANALYTICS_SNAPSHOTS : monitors

    SOURCES {
        text id PK
        text filename
        text file_path
        real duration
        text resolution
        integer file_size
        text created_at
    }

    CLIPS {
        text id PK
        text source_id FK
        text title
        real duration
        text output_path
        real qa_score
        text qa_status
        integer approved
        text youtube_id
        text created_at
    }

    DRAFTS {
        text clip_id PK, FK
        text title
        text script
        text voice
        text crop_mode
        text updated_at
    }

    JOBS {
        text id PK
        text clip_id FK
        text profile_id
        text status
        integer current_stage
        text error_message
        text updated_at
    }

    PERMISSIONS {
        integer id PK
        text clip_id FK
        text source_footage_origin
        integer rights_confirmed
        text disclaimer_text
        text verified_at
    }

    ANALYTICS_SNAPSHOTS {
        integer id PK
        text clip_id FK
        integer view_count
        integer like_count
        integer comment_count
        integer is_test
        text recorded_at
    }
```

---

## 4. Subprocess & Security Design

1. **Zero `shell=True`:** Subprocesses for FFmpeg, FFprobe, and system commands are invoked passing explicit string lists (e.g., `["ffmpeg", "-i", input_path, ...]`), completely mitigating command injection vectors.
2. **Parameterized SQL:** All SQLite database interactions utilize `?` parameterized queries. String interpolation is forbidden.
3. **Loopback Binding:** Network exposure is strictly confined to `127.0.0.1`.
4. **File Ingestion Guards:** Multipart uploads are filtered by extension (`.mp4`, `.mov`, `.mkv`, `.webm`), validated with `ffprobe` headers, and capped at 2.0 GB.

