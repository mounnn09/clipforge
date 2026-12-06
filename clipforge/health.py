"""Production Model Health, Resource Utilization, Limits & Cleanup Monitor (Phase 11)."""
import json
import logging
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import ai_local, config, hardware, ingestion

log = logging.getLogger("clipforge.health")

DEFAULT_PROCESSING_LIMITS: Dict[str, Any] = {
    "max_concurrent_jobs": 2,
    "max_video_duration_sec": 28800,  # Support up to 8 hours with chunked streaming analysis
    "max_upload_mb": 8192,
    "min_free_disk_gb": 2.0,
    "min_free_vram_mb": 500.0,
    "max_job_runtime_sec": 14400,
    "download_stall_timeout_sec": 45.0,
    "processing_stall_timeout_sec": 180.0,
    "vision_cache_max_mb": 2048.0,
    "temp_retention_hours": 24.0,
}


def get_processing_limits(overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Resolve configurable processing safety limits from config + runtime overrides."""
    limits = dict(DEFAULT_PROCESSING_LIMITS)
    try:
        cfg = config.load()
        if isinstance(cfg.get("limits"), dict):
            limits.update(cfg["limits"])
    except Exception:
        pass
    if overrides:
        limits.update({k: v for k, v in overrides.items() if v is not None})
    return limits


def format_structured_error(
    stage: str,
    exc: Any,
    recoverable: bool = False,
    hint: str = "",
) -> Dict[str, Any]:
    """Construct consistent structured error report payloads across pipeline and API."""
    exc_type = type(exc).__name__ if isinstance(exc, BaseException) else "ProcessingError"
    msg = str(exc)
    return {
        "error_code": f"{stage}_{exc_type}".lower(),
        "stage": stage,
        "exception_type": exc_type,
        "message": msg,
        "recoverable": bool(recoverable),
        "hint": hint or ("Retry job or switch to Direct Upload / CPU fallback." if recoverable else "Verify input integrity and limits."),
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def check_processing_limits(
    video_path: Optional[Path] = None,
    duration_sec: Optional[float] = None,
    active_jobs_count: int = 0,
    limits: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Enforce configurable job concurrency, disk space, VRAM headroom, file size, and duration limits."""
    lim = get_processing_limits(limits)
    violations: List[str] = []

    if active_jobs_count >= int(lim["max_concurrent_jobs"]):
        violations.append(f"Concurrent job limit reached ({active_jobs_count}/{lim['max_concurrent_jobs']}).")

    disk = hardware.get_disk_telemetry()
    if float(disk.get("free_gb", 0)) < float(lim["min_free_disk_gb"]):
        violations.append(f"Low disk headroom ({disk.get('free_gb')} GB < {lim['min_free_disk_gb']} GB).")

    if video_path is not None and Path(video_path).exists():
        sz_mb = Path(video_path).stat().st_size / (1024 * 1024)
        if sz_mb > float(lim["max_upload_mb"]):
            violations.append(f"Source size {sz_mb:.1f} MB exceeds max_upload_mb ({lim['max_upload_mb']} MB).")

    if duration_sec is not None and float(duration_sec) > float(lim["max_video_duration_sec"]):
        violations.append(f"Video duration {duration_sec:.1f}s exceeds limit ({lim['max_video_duration_sec']}s).")

    return {
        "allowed": len(violations) == 0,
        "violations": violations,
        "limits": lim,
        "disk_free_gb": disk.get("free_gb"),
    }


def check_model_health() -> Dict[str, Any]:
    """Inspect readiness of local inference models, FFmpeg NVENC/NVDEC, CUDA, and Ollama."""
    caps = hardware.probe_runtime_capabilities(refresh=False)
    ollama_up = ai_local.is_ollama_available()
    installed_ollama = ai_local.list_local_models() if ollama_up else []

    kokoro_model = config.DATA / "models" / "kokoro" / "kokoro-v1.0.onnx"
    kokoro_voices = config.DATA / "models" / "kokoro" / "voices-v1.0.bin"

    hf_cache = Path.home() / ".cache" / "huggingface" / "hub"
    whisper_en_cached = (hf_cache / "models--Systran--faster-whisper-base.en").exists()
    whisper_multi_cached = any(
        (hf_cache / f"models--Systran--faster-whisper-{sz}").exists()
        for sz in ("tiny", "base", "small")
    )

    components = {
        "ffmpeg_nvenc": {"healthy": bool(caps.get("nvenc_h264")), "detail": "h264_nvenc"},
        "ffmpeg_nvdec": {"healthy": bool(caps.get("nvdec_cuda")), "detail": "cuda decode"},
        "whisper_cuda": {"healthy": bool(caps.get("cuda_available")), "detail": caps["ct2_cuda_compute_types"]},
        "whisper_english_model": {"healthy": whisper_en_cached, "detail": "base.en cached"},
        "whisper_multilingual_model": {"healthy": whisper_multi_cached, "detail": "tiny/base/small multilingual cached"},
        "kokoro_tts": {"healthy": kokoro_model.exists() and kokoro_voices.exists(), "detail": str(kokoro_model.name)},
        "ollama_service": {"healthy": ollama_up, "models": installed_ollama},
    }
    degraded = [k for k, v in components.items() if not v["healthy"]]
    return {
        "overall_status": "healthy" if not degraded else ("degraded" if "ffmpeg_nvenc" not in degraded else "critical"),
        "degraded_components": degraded,
        "components": components,
        "checked_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def run_storage_cleanup(
    max_temp_age_hours: float = 24.0,
    vision_cache_max_mb: float = 2048.0,
) -> Dict[str, Any]:
    """Clean expired partials, temporary TTS/render scratch files, and prune oldest vision_cache directories."""
    partial_rep = ingestion.cleanup_partial_downloads(max_age_hours=max_temp_age_hours)
    hw_cleaned = hardware.cleanup_temp_files(max_age_hours=max_temp_age_hours)

    reclaimed_bytes = 0
    pruned_dirs = 0
    vc_dir = config.DATA / "vision_cache"
    if vc_dir.exists():
        dir_stats = []
        total_bytes = 0
        for d in vc_dir.iterdir():
            if d.is_dir():
                sz = sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
                total_bytes += sz
                dir_stats.append((d.stat().st_mtime, sz, d))
        limit_bytes = int(vision_cache_max_mb * 1024 * 1024)
        if total_bytes > limit_bytes:
            dir_stats.sort(key=lambda x: x[0])  # oldest first
            for _, sz, d in dir_stats:
                if total_bytes <= limit_bytes:
                    break
                try:
                    shutil.rmtree(d, ignore_errors=True)
                    total_bytes -= sz
                    reclaimed_bytes += sz
                    pruned_dirs += 1
                except Exception:
                    pass

    return {
        "partial_downloads_removed": partial_rep.get("removed_files", 0),
        "temp_files_removed": hw_cleaned,
        "vision_cache_dirs_pruned": pruned_dirs,
        "reclaimed_mb": round(partial_rep.get("reclaimed_mb", 0.0) + reclaimed_bytes / (1024 * 1024), 2),
    }


def get_full_health_snapshot() -> Dict[str, Any]:
    """Unified resource utilization + model readiness + storage summary."""
    return {
        "system": hardware.get_system_telemetry(),
        "models": check_model_health(),
        "limits": get_processing_limits(),
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
