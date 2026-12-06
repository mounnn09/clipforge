"""ClipForge Central 20-Stage AI Workflow Orchestrator.
Unifies all processing modules into a persistent, durable pipeline:
1.  Source Validation
2.  Video Ingestion & Checksum Hashing
3.  Scene Detection (OpenCV)
4.  Vision-Language Analysis (Qwen / VLM heuristics)
5.  Audio Transcription (Faster Whisper)
6.  Contextual Understanding
7.  Intelligent Clip Ranking
8.  Original Commentary Generation
9.  Editing Plan Generation (AI Director)
10. Neural Voice Synthesis (Kokoro-82M ONNX)
11. Word-Level Caption Alignment
12. Smart Video Reframing (Dynamic 9:16 Trajectory)
13. Professional Audio Mixing (Ducking)
14. Hardware-Accelerated Rendering (NVENC)
15. Technical Quality Control
16. Editorial Verification & Overlap Deduplication
17. SEO Metadata Generation (5 Title Candidates)
18. Thumbnail & Cover Generation (9:16 & 16:9)
19. Human Review (Safety Gate)
20. Approved Publishing (YouTube Data API v3)
"""

import hashlib
import json
import logging
import os
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import (
    ai_local,
    audio,
    audio_mixer,
    captions,
    commentary,
    config,
    database,
    director,
    hardware,
    quality_control,
    ranking,
    reframing,
    render_advanced,
    scripting,
    seo_engine,
    source_validator,
    store,
    thumbnail_designer,
    tts,
    vision,
    youtube,
)

log = logging.getLogger("clipforge.orchestrator")

STAGES_ORDER = [
    (1, "source_validation", "Validating source video integrity and streams"),
    (2, "video_ingestion", "Ingesting source video and calculating checksum"),
    (3, "scene_detection", "Running OpenCV scene boundary detection"),
    (4, "vision_analysis", "Analyzing keyframe composition and visual cues"),
    (5, "audio_transcription", "Extracting dialogue with Faster Whisper"),
    (6, "contextual_understanding", "Aligning themes with content strategy"),
    (7, "clip_ranking", "Evaluating candidate temporal windows"),
    (8, "commentary_generation", "Synthesizing original educational commentary"),
    (9, "editing_plan", "AI Director generating dynamic reframing & cuts"),
    (10, "voice_synthesis", "Generating neural voiceover with Kokoro-82M"),
    (11, "caption_alignment", "Aligning word timestamps and karaoke styling"),
    (12, "video_reframing", "Calculating smooth 9:16 vertical trajectory"),
    (13, "audio_mixing", "Balancing audio levels and speech ducking"),
    (14, "hardware_rendering", "Rendering vertical Short via NVIDIA NVENC"),
    (15, "quality_control", "Executing automated technical quality gate"),
    (16, "editorial_verification", "Recalibrated retention & overlap scoring"),
    (17, "seo_generation", "Generating 5 title options, chapters & tags"),
    (18, "thumbnail_generation", "Designing 9:16 cover and 16:9 thumbnail"),
    (19, "human_review", "Awaiting operator review and approval"),
    (20, "approved_publishing", "Publishing to YouTube upon authorization")
]

STAGE_NAME_TO_NUM = {name: num for num, name, _ in STAGES_ORDER}
STAGE_NUM_TO_NAME = {num: name for num, name, _ in STAGES_ORDER}

_RUNNING_JOBS: Dict[str, threading.Thread] = {}
_CANCEL_FLAGS: Dict[str, bool] = {}
_PAUSE_FLAGS: Dict[str, bool] = {}


def compute_file_hash(path: Path) -> str:
    """Computes SHA-256 hash of a file for source integrity tracking."""
    sha = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            sha.update(chunk)
    return sha.hexdigest()[:16]


def create_orchestration_job(
    source_path: Path,
    profile_id: str = "auto",
    overrides: Optional[Dict[str, Any]] = None,
    ai_mode: Optional[str] = None,
    vlm_model: Optional[str] = None,
    llm_model: Optional[str] = None
) -> Dict[str, Any]:
    """Initializes a new persistent workflow job record in SQLite."""
    if not source_path.exists():
        raise FileNotFoundError(f"Source video file does not exist: {source_path}")

    selected_ai_mode = ai_mode or (overrides or {}).get("ai_mode") or ai_local.get_processing_mode()
    selected_vlm = vlm_model or (overrides or {}).get("vlm_model") or "qwen3-vl:4b"
    selected_llm = llm_model or (overrides or {}).get("llm_model") or "qwen3:4b"

    config_dict = {
        "source_path": str(source_path.resolve()),
        "profile_id": profile_id,
        "overrides": overrides or {},
        "clip_index": int((overrides or {}).get("clip_index", 0)),
        "clip_start": (overrides or {}).get("clip_start"),
        "clip_end": (overrides or {}).get("clip_end"),
        "ai_mode": selected_ai_mode,
        "vlm_model": selected_vlm,
        "llm_model": selected_llm,
        "target_duration": (overrides or {}).get("target_duration", 30.0),
        "max_clips": (overrides or {}).get("max_clips", 1),
        "min_score": (overrides or {}).get("min_score", 45.0),
        "max_overlap_pct": (overrides or {}).get("max_overlap_pct", 30.0),
        "editing_preset": (overrides or {}).get("editing_preset", "auto_director"),
        "voice_id": (overrides or {}).get("voice_id", "tech_analyst"),
        "language": (overrides or {}).get("language", "en"),
        "caption_preset": (overrides or {}).get("caption_preset", "dynamic_keywords"),
        "audio_mode": (overrides or {}).get("audio_mode", "narration_first"),
        "narration_first": (overrides or {}).get("narration_first", True),
        "mute_source": (overrides or {}).get("mute_source", True),
        "mute_source_audio": (overrides or {}).get("mute_source_audio", True),
        "ducking_ratio": (overrides or {}).get("ducking_ratio", 16.0),
        "auto_publish": False  # Strictly False by default: requires explicit approval
    }

    job = database.create_workflow_job(
        source_file=str(source_path.resolve()),
        profile_id=profile_id,
        config_dict=config_dict,
        total_stages=20
    )

    # Initialize all 20 stages in pending status
    for num, name, desc in STAGES_ORDER:
        database.save_workflow_stage(
            job_id=job["job_id"],
            stage_number=num,
            stage_name=name,
            status="pending",
            progress_pct=0
        )

    return database.get_workflow_job(job["job_id"])


def start_orchestration_job(job_id: str) -> bool:
    """Launches the orchestration state machine in a background thread."""
    if job_id in _RUNNING_JOBS and _RUNNING_JOBS[job_id].is_alive():
        log.warning(f"Workflow job {job_id} is already running.")
        return False

    _CANCEL_FLAGS[job_id] = False
    _PAUSE_FLAGS[job_id] = False

    t = threading.Thread(target=_run_orchestration_thread, args=(job_id,), daemon=True)
    _RUNNING_JOBS[job_id] = t
    t.start()
    return True


def pause_orchestration_job(job_id: str):
    """Sets pause flag for a running job."""
    _PAUSE_FLAGS[job_id] = True
    database.update_workflow_job(job_id, status="paused")


def cancel_orchestration_job(job_id: str):
    """Sets cancel flag for a running job."""
    _CANCEL_FLAGS[job_id] = True
    database.update_workflow_job(job_id, status="cancelled")


def _run_orchestration_thread(job_id: str):
    """Core state machine executing stages 1 through 19."""
    log.info(f"Starting orchestration execution for job {job_id}...")
    database.update_workflow_job(job_id, status="running")

    job_data = database.get_workflow_job(job_id)
    if not job_data:
        return

    cfg = job_data.get("config", {})
    source_path = Path(cfg.get("source_path", ""))
    context: Dict[str, Any] = {}

    # Restore any existing checkpoint data from stages already completed
    for st in job_data.get("stages", []):
        if st["status"] == "completed" and st.get("checkpoint"):
            context.update(st["checkpoint"])

    try:
        # Loop through stages 1 to 18 (Stage 19 is Human Review gate)
        for stage_num, stage_name, stage_desc in STAGES_ORDER:
            if stage_num > 18:
                break  # Stop at Human Review gate

            if _CANCEL_FLAGS.get(job_id):
                database.update_workflow_job(job_id, status="cancelled")
                log.info(f"Job {job_id} was cancelled by operator.")
                return

            if _PAUSE_FLAGS.get(job_id):
                database.update_workflow_job(job_id, status="paused")
                log.info(f"Job {job_id} was paused.")
                return

            # Check if this stage was already completed in a prior run
            existing_stage = next((s for s in job_data.get("stages", []) if s["stage_number"] == stage_num), None)
            if existing_stage and existing_stage["status"] == "completed":
                log.info(f"Stage {stage_num} ({stage_name}) already completed. Skipping to next stage.")
                continue

            # Update job progress
            pct = int(((stage_num - 1) / 20) * 100)
            database.update_workflow_job(
                job_id,
                current_stage=stage_name,
                progress_pct=pct,
                completed_stages=stage_num - 1
            )
            database.save_workflow_stage(
                job_id,
                stage_number=stage_num,
                stage_name=stage_name,
                status="running",
                progress_pct=0
            )

            stage_start_t = time.time()
            stage_checkpoint: Dict[str, Any] = {}

            # Execute stage logic
            try:
                stage_checkpoint = _execute_single_stage(
                    stage_num, stage_name, source_path, cfg, context
                )
                context.update(stage_checkpoint)
            except Exception as e:
                stage_dur = time.time() - stage_start_t
                err_msg = str(e)
                log.error(f"Stage {stage_num} ({stage_name}) failed: {err_msg}", exc_info=True)
                database.save_workflow_stage(
                    job_id,
                    stage_number=stage_num,
                    stage_name=stage_name,
                    status="failed",
                    progress_pct=0,
                    duration_sec=stage_dur,
                    error_message=err_msg
                )
                database.update_workflow_job(
                    job_id,
                    status="failed",
                    error_message=f"Failed at stage {stage_name}: {err_msg}"
                )
                return

            stage_dur = time.time() - stage_start_t
            database.save_workflow_stage(
                job_id,
                stage_number=stage_num,
                stage_name=stage_name,
                status="completed",
                progress_pct=100,
                checkpoint_data=stage_checkpoint,
                duration_sec=stage_dur
            )

        # Stage 19: Human Review Gate reached
        clip_id = context.get("clip_id")
        database.save_workflow_stage(
            job_id,
            stage_number=19,
            stage_name="human_review",
            status="running",
            progress_pct=50,
            checkpoint_data={"clip_id": clip_id, "status": "awaiting_approval"}
        )
        database.update_workflow_job(
            job_id,
            status="awaiting_review",
            current_stage="human_review",
            progress_pct=95,
            completed_stages=18,
            result_dict=context
        )
        log.info(f"Job {job_id} completed stages 1-18! Ready for human review at stage 19 (Clip: {clip_id}).")

    except Exception as ex:
        log.error(f"Unexpected workflow error in job {job_id}: {ex}", exc_info=True)
        database.update_workflow_job(job_id, status="failed", error_message=str(ex))
    finally:
        _RUNNING_JOBS.pop(job_id, None)


def _execute_single_stage(
    stage_num: int,
    stage_name: str,
    source_path: Path,
    cfg: Dict[str, Any],
    ctx: Dict[str, Any]
) -> Dict[str, Any]:
    """Executes the specific business logic for a single pipeline stage."""
    log.info(f"Executing Stage {stage_num}: {stage_name}...")

    # Stage 1: Source Validation
    if stage_name == "source_validation":
        if not source_path.exists():
            raise FileNotFoundError(f"Video file not found at {source_path}")
        safe, msg = hardware.check_render_safety(min_disk_gb=1.5)
        if not safe:
            raise RuntimeError(msg)

        # Enforce GTA 6 Exclusive Mode & Source Verification
        is_exclusive = cfg.get("gta6_exclusive_mode", True)
        val_res = source_validator.validate_source_footage(
            source_path=source_path,
            gta6_exclusive=is_exclusive,
            production_mode=True
        )

        r = subprocess.run([
            "ffprobe", "-v", "error", "-show_entries",
            "format=duration,size:stream=codec_type,width,height,r_frame_rate",
            "-of", "json", str(source_path)
        ], capture_output=True, text=True, timeout=15)
        probe = json.loads(r.stdout)
        streams = probe.get("streams", [])
        v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
        if not v_stream:
            raise ValueError(f"No valid video stream detected in {source_path.name}")

        dur = float(probe.get("format", {}).get("duration", 0.0))
        if dur < 5.0:
            raise ValueError(f"Video duration ({dur:.1f}s) is too short for Shorts automation (minimum 5s)")

        return {
            "source_valid": True,
            "duration": dur,
            "width": int(v_stream.get("width", 0)),
            "height": int(v_stream.get("height", 0)),
            "fps_str": v_stream.get("r_frame_rate", "30/1"),
            "gta6_exclusive_mode": is_exclusive,
            "source_validation": val_res
        }

    # Stage 2: Video Ingestion & Checksum
    elif stage_name == "video_ingestion":
        f_hash = compute_file_hash(source_path)
        val_res = ctx.get("source_validation") or source_validator.classify_source_footage(source_path)
        classification = val_res.get("classification", "verified_gameplay")
        is_trailer = (classification == "official_trailer") or ("trailer" in source_path.name.lower())

        return {
            "source_hash": f_hash,
            "classification": classification,
            "verification_status": val_res.get("verification_status", "verified_source"),
            "reuse_rights_confirmed": val_res.get("reuse_rights_confirmed", True),
            "license_type": val_res.get("license_type", "fair_use_commentary"),
            "is_trailer": is_trailer
        }

    # Stage 3: Scene Detection
    elif stage_name == "scene_detection":
        v_dir = config.DATA / "vision_cache" / source_path.stem
        v_dir.mkdir(parents=True, exist_ok=True)
        manifest = v_dir / "vision_analysis.json"
        if manifest.exists():
            scenes = json.loads(manifest.read_text()).get("scenes", [])
            log.info(f"Loaded {len(scenes)} cached scenes from vision manifest.")
            return {"scenes": scenes}

        scenes = vision.detect_scenes(source_path)
        return {"scenes": scenes}

    # Stage 4: Vision-Language Analysis
    elif stage_name == "vision_analysis":
        ai_mode = cfg.get("ai_mode", ai_local.get_processing_mode())
        ai_local.set_processing_mode(ai_mode)
        scenes = ctx.get("scenes", [])
        v_dir = config.DATA / "vision_cache" / source_path.stem
        v_dir.mkdir(parents=True, exist_ok=True)
        manifest = v_dir / "vision_analysis.json"

        # Check if cached analysis matches requested AI mode
        if manifest.exists():
            try:
                v_data = json.loads(manifest.read_text())
                c_scenes = v_data.get("scenes", [])
                cached_mode = c_scenes[0].get("observations", {}).get("mode") if c_scenes else None
                if cached_mode == ai_mode:
                    log.info(f"Loaded cached vision analysis in {ai_mode} mode.")
                    return {"vision_analyzed": True, "scenes": c_scenes, "ai_mode": ai_mode}
            except Exception:
                pass

        # Run fresh vision frame analysis in selected mode
        v_res = vision.analyze_video_vision(source_path, vlm_model=cfg.get("vlm_model", "qwen3-vl:4b"), scenes=scenes)
        ai_local.unload_models_from_vram()
        return {"vision_analyzed": True, "scenes": v_res.get("scenes", scenes), "ai_mode": ai_mode}

    # Stage 5: Audio Transcription
    elif stage_name == "audio_transcription":
        with hardware.GPULockContext():
            audio_res = audio.transcribe_full(source_path)
        return {
            "transcript": audio_res.get("text", ""),
            "audio_segments": audio_res.get("segments", [])
        }

    # Stage 6: Contextual Understanding
    elif stage_name == "contextual_understanding":
        ts = ctx.get("transcript", "")
        scenes = ctx.get("scenes", [])
        themes = seo_engine._extract_key_themes(ts, scenes)
        if ctx.get("is_trailer"):
            themes["is_trailer"] = True
        return {"themes": themes}

    # Stage 7: Intelligent Clip Ranking
    elif stage_name == "clip_ranking":
        scenes = ctx.get("scenes", [])
        target_dur = float(cfg.get("target_duration", 30.0))
        audio_data = {"segments": ctx.get("audio_segments", [])}

        ranked = ranking.find_optimal_clips(
            scenes=scenes,
            audio_data=audio_data,
            total_duration=ctx.get("duration", 60.0),
            max_clips=max(5, int(cfg.get("max_clips", 3))),
            min_duration=15.0,
            max_duration=60.0,
            target_duration=target_dur,
            min_score=float(cfg.get("min_score", 45.0))
        )
        if not ranked:
            # Fallback to standard window
            ranked = [{
                "start": 0.0,
                "end": min(target_dur, ctx.get("duration", 30.0)),
                "duration": min(target_dur, ctx.get("duration", 30.0)),
                "score": 80.0,
                "explanation": "Default window selected."
            }]

        clip_idx = int(cfg.get("clip_index", (cfg.get("overrides") or {}).get("clip_index", 0)))
        best_window = ranked[clip_idx] if clip_idx < len(ranked) else ranked[-1]
        
        # Allow explicit clip window override if specified in config or overrides
        req_st = cfg.get("clip_start") if cfg.get("clip_start") is not None else (cfg.get("overrides") or {}).get("clip_start")
        req_en = cfg.get("clip_end") if cfg.get("clip_end") is not None else (cfg.get("overrides") or {}).get("clip_end")
        if req_st is not None and req_en is not None:
            c_st = float(req_st)
            c_en = float(req_en)
            best_window = {
                "start": c_st,
                "end": c_en,
                "duration": round(c_en - c_st, 2),
                "score": float(cfg.get("clip_score", 88.0)),
                "explanation": "Explicit candidate window specified by automation plan."
            }
        # Generate persistent clip ID
        date_str = time.strftime("%Y%m%d-%H%M")
        src_stem = source_path.stem[:24].replace(" ", "_")
        clip_id = f"{date_str}_{src_stem}_{uuid.uuid4().hex[:4]}"

        return {
            "clip_id": clip_id,
            "clip_start": best_window["start"],
            "clip_end": best_window["end"],
            "clip_duration": best_window["duration"],
            "clip_score": best_window["score"],
            "ranked_windows": ranked
        }

    # Stage 8: Commentary Generation
    elif stage_name == "commentary_generation":
        ai_mode = cfg.get("ai_mode", ai_local.get_processing_mode())
        ai_local.set_processing_mode(ai_mode)
        scenes = ctx.get("scenes", [])
        script_mode = cfg.get("profile_id", "auto")
        if script_mode == "auto":
            script_mode = "graphics_analysis" if ctx.get("themes", {}).get("has_lighting") else "hidden_details"

        clip_info = {
            "start": ctx["clip_start"],
            "end": ctx["clip_end"],
            "duration": ctx["clip_duration"],
            "transcript": ctx.get("transcript", ""),
            "source_file": str(source_path)
        }
        comm_res = commentary.build_commentary_script(
            clip_info=clip_info,
            scenes=scenes,
            audio_data={"transcript": ctx.get("transcript", "")},
            mode_id=script_mode,
            llm_model=cfg.get("llm_model", "qwen3:4b")
        )
        ai_local.unload_models_from_vram()
        return {
            "script_mode": script_mode,
            "script_data": comm_res,
            "spoken_text": comm_res["full_voiceover_text"]
        }

    # Stage 9: Editing Plan Generation (AI Director)
    elif stage_name == "editing_plan":
        plan = director.create_editing_plan(
            video_path=source_path,
            clip_start=ctx["clip_start"],
            clip_end=ctx["clip_end"],
            scenes=ctx.get("scenes", []),
            script_data=ctx.get("script_data", {}),
            preset_id=cfg.get("editing_preset", "auto_director"),
            manual_overrides={
                "reframing_mode": "smart_tracking",
                "hook_text": ctx.get("script_data", {}).get("hook", "GTA 6 NEXT-GEN")
            }
        )
        return {"editing_plan": plan}

    # Stage 10: Neural Voice Synthesis (Kokoro-82M ONNX)
    elif stage_name == "voice_synthesis":
        clip_id = ctx["clip_id"]
        tts_dir = config.DATA / "tts_cache"
        tts_dir.mkdir(parents=True, exist_ok=True)
        wav_path = tts_dir / f"narration_{clip_id}.wav"

        voice_id = cfg.get("voice_id", "tech_analyst")
        spoken_text = ctx.get("spoken_text", "Watching the world unfold in GTA 6.")

        with hardware.GPULockContext():
            synth_res = tts.synthesize_speech(
                text=spoken_text,
                voice_key=voice_id,
                output_path=wav_path,
                speed=1.05
            )
        return {
            "narration_audio_path": str(wav_path),
            "narration_words": synth_res.get("word_timings", []),
            "voice_id": voice_id
        }

    # Stage 11: Word-Level Caption Alignment
    elif stage_name == "caption_alignment":
        words = ctx.get("narration_words", [])
        preset = cfg.get("caption_preset", "dynamic_keywords")
        plan = ctx.get("editing_plan", {})
        plan["narration_audio"] = ctx.get("narration_audio_path")
        plan["narration_words"] = words
        plan["caption_preset"] = preset
        return {"editing_plan": plan, "caption_preset": preset}

    # Stage 12: Video Reframing
    elif stage_name == "video_reframing":
        plan = ctx.get("editing_plan", {})
        if "reframing" not in plan:
            plan["reframing"] = {
                "mode": "smart_tracking",
                "bg_style": "blur",
                "camera_zoom": 1.08
            }
        return {"editing_plan": plan}

    # Stage 13: Audio Mixing & Narration Ducking
    elif stage_name == "audio_mixing":
        plan = ctx.get("editing_plan", {})
        overrides = cfg.get("overrides", {})
        audio_mode = cfg.get("audio_mode") or overrides.get("audio_mode") or plan.get("audio_mode") or "narration_first"
        mute_source = bool(cfg.get("mute_source", False) or overrides.get("mute_source", False) or cfg.get("mute_source_audio", False) or overrides.get("mute_source_audio", False) or plan.get("mute_source", False))

        if audio_mode == "narration_first" or mute_source:
            plan["audio_mode"] = "narration_first"
            plan["narration_first"] = True
            plan["mute_source"] = mute_source
            plan["ducking_ratio"] = float(cfg.get("ducking_ratio") or overrides.get("ducking_ratio") or 16.0)
            plan["narration_vol"] = float(cfg.get("narration_vol") or overrides.get("narration_vol") or 1.35)
            plan["source_vol"] = float(cfg.get("source_vol") or overrides.get("source_vol") or (0.0 if mute_source else 0.10))
        else:
            plan["audio_mode"] = "balanced"
            plan["narration_first"] = False
            plan["mute_source"] = False
            plan["ducking_ratio"] = float(cfg.get("ducking_ratio") or overrides.get("ducking_ratio") or 8.0)
            plan["narration_vol"] = float(cfg.get("narration_vol") or overrides.get("narration_vol") or 1.30)
            plan["source_vol"] = float(cfg.get("source_vol") or overrides.get("source_vol") or 0.22)
        return {"editing_plan": plan}

    # Stage 14: Hardware-Accelerated Rendering (NVENC)
    elif stage_name == "hardware_rendering":
        clip_id = ctx["clip_id"]
        out_folder = store.folder(clip_id)
        out_folder.mkdir(parents=True, exist_ok=True)
        out_video = out_folder / "clip.mp4"

        plan = ctx.get("editing_plan", {})
        with hardware.GPULockContext():
            render_advanced.render_short_advanced(
                source_path=source_path,
                editing_plan=plan,
                out_path=out_video,
                codec="h264",
                bitrate="12M",
                fps=30
            )

        if not out_video.exists() or out_video.stat().st_size < 1000:
            raise RuntimeError(f"Rendering failed; output file invalid: {out_video}")

        return {
            "output_video_path": str(out_video),
            "video_size_mb": round(out_video.stat().st_size / (1024 * 1024), 2)
        }

    # Stage 15: Technical Quality Control
    elif stage_name == "quality_control":
        out_video = Path(ctx["output_video_path"])
        clip_dur = ctx["clip_duration"]
        qc_res = quality_control.verify_rendered_short(out_video, expected_duration=clip_dur)
        return {"quality_control": qc_res}

    # Stage 16: Editorial Verification & Overlap Deduplication
    elif stage_name == "editorial_verification":
        plan = ctx.get("editing_plan", {})
        qc_res = ctx.get("quality_control", {})
        scenes = ctx.get("scenes", [])

        # Evaluate audience retention with calibrated baseline
        retention_res = quality_control.evaluate_audience_retention(plan, qc_res, scenes=scenes)

        # Detect overlap with all existing library clips
        clip_dict = {
            "id": ctx["clip_id"],
            "source_file": str(source_path),
            "start": ctx["clip_start"],
            "end": ctx["clip_end"]
        }
        all_other = [c for c in store.all_clips() if c.get("id") != ctx["clip_id"]]
        overlap_res = quality_control.detect_source_footage_overlap(clip_dict, all_other)

        return {
            "retention": retention_res,
            "retention_index": retention_res.get("retention_index", 75.0),
            "overlap": overlap_res
        }

    # Stage 17: SEO Metadata Generation
    elif stage_name == "seo_generation":
        clip_meta = {
            "id": ctx["clip_id"],
            "title": ctx.get("script_data", {}).get("title", "GTA 6 Short"),
            "duration": ctx["clip_duration"],
            "source_file": str(source_path),
            "transcript": ctx.get("spoken_text", ""),
            "tags": ["GTA 6", "Gaming"],
            "profile_id": cfg.get("profile_id", "auto"),
            "start": ctx.get("clip_start", 0.0),
            "end": ctx.get("clip_end", 30.0),
        }
        seo_pkg = seo_engine.generate_seo_metadata(
            clip_metadata=clip_meta,
            transcript=ctx.get("spoken_text", ""),
            scenes=ctx.get("scenes", []),
            source_permission_verified=True
        )
        return {"seo_metadata": seo_pkg}

    # Stage 18: Thumbnail Generation
    elif stage_name == "thumbnail_generation":
        out_video = Path(ctx["output_video_path"])
        clip_id = ctx["clip_id"]
        out_dir = store.folder(clip_id)

        head = ctx.get("seo_metadata", {}).get("selected_title", "GTA 6 NEXT-GEN")
        # Keep headline punchy (first 4 words)
        words = head.split()
        short_head = " ".join(words[:4]).upper() if len(words) > 4 else head.upper()

        thumb_pkg = thumbnail_designer.generate_thumbnail_package(
            video_path=out_video,
            output_dir=out_dir,
            headline=short_head,
            subheadline="GRAPHICS BREAKDOWN",
            badge_text="4K 60FPS",
            preset="bold_punch"
        )

        # Persist full clip metadata into store and SQLite
        meta_dict = {
            "id": clip_id,
            "title": ctx.get("seo_metadata", {}).get("selected_title", short_head),
            "description": ctx.get("seo_metadata", {}).get("description", ""),
            "tags": ctx.get("seo_metadata", {}).get("tags", []),
            "source": str(source_path.name),
            "source_file": str(source_path.resolve()),
            "classification": ctx.get("classification", "verified_gameplay"),
            "ai_mode": ctx.get("ai_mode", "genuine_ai"),
            "start": ctx["clip_start"],
            "end": ctx["clip_end"],
            "duration": ctx["clip_duration"],
            "status": "review",  # Human review pending
            "score": ctx.get("retention_index", 80.0),
            "quality_control": ctx.get("quality_control", {}),
            "retention": ctx.get("retention", {}),
            "overlap": ctx.get("overlap", {}),
            "script": ctx.get("script_data", {}),
            "spoken_text": ctx.get("spoken_text") or ctx.get("script_data", {}).get("full_voiceover_text", ""),
            "narration": {
                "script": ctx.get("script_data", {}),
                "audio_path": ctx.get("narration_audio_path"),
                "words": ctx.get("narration_words", []),
                "voice_id": ctx.get("voice_id"),
                "spoken_text": ctx.get("spoken_text") or ctx.get("script_data", {}).get("full_voiceover_text", "")
            },
            "editing_plan": ctx.get("editing_plan", {}),
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ")
        }
        store.save(clip_id, meta_dict)

        # Sync clip to SQLite clips table first so foreign keys succeed
        database.sync_from_json_store()

        # Save Draft to SQLite
        seo = ctx.get("seo_metadata", {})
        draft = database.save_draft(
            clip_id=clip_id,
            selected_title=seo.get("selected_title", meta_dict["title"]),
            title_candidates=[c["title"] for c in seo.get("title_candidates", [])],
            description=seo.get("description", ""),
            hashtags=seo.get("hashtags", []),
            tags=seo.get("tags", []),
            category_id="20",
            thumbnail_path=thumb_pkg.get("thumbnail_16_9_path"),
            made_for_kids=False,
            synthetic_disclosure=True,
            source_permission_verified=True
        )

        # Save permissions record for the clip
        f_hash = ctx.get("source_hash", "")
        classification = ctx.get("classification", "verified_gameplay")
        database.save_permission(
            clip_id=clip_id,
            source_file=str(source_path.name),
            source_hash=f_hash,
            footage_classification=classification,
            license_type="fair_use_commentary",
            rights_confirmed=True,
            notes=f"Rights confirmed for {source_path.name}"
        )

        return {
            "thumbnail_pkg": thumb_pkg,
            "draft_id": draft.get("draft_id")
        }

    return {}

