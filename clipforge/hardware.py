"""ClipForge Hardware Telemetry & Resource Management Engine.
Monitors system resources for Intel Core Ultra 7 255H & NVIDIA RTX 5060 Laptop GPU:
- Real-time GPU temperature, utilization, VRAM usage via nvidia-smi
- System CPU, RAM, and Disk space monitoring via psutil & shutil
- Concurrency limiting to prevent out-of-memory errors on 8GB VRAM
- Automated temporary file cleanup & cache pruning
- Thread-safe GPU execution locking
"""

import gc
import json
import logging
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from . import config

log = logging.getLogger("clipforge.hardware")

# Concurrency lock to prevent simultaneous heavy VRAM allocations
_GPU_LOCK = threading.Lock()
_ACTIVE_GPU_JOBS = 0


def get_gpu_telemetry() -> Dict[str, Any]:
    """Queries NVIDIA GPU metrics via nvidia-smi.
    Returns GPU name, temperature (°C), utilization (%), VRAM used/total/free (MB).
    """
    try:
        r = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total,memory.free",
                "--format=csv,noheader,nounits"
            ],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=True
        )
        line = r.stdout.strip().split("\n")[0]
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 6:
            name = parts[0]
            temp_c = int(parts[1])
            util_pct = int(parts[2])
            mem_used_mb = int(parts[3])
            mem_total_mb = int(parts[4])
            mem_free_mb = int(parts[5])
            return {
                "available": True,
                "name": name,
                "temperature_c": temp_c,
                "utilization_pct": util_pct,
                "vram_used_mb": mem_used_mb,
                "vram_total_mb": mem_total_mb,
                "vram_free_mb": mem_free_mb,
                "vram_used_pct": round((mem_used_mb / max(1, mem_total_mb)) * 100, 1)
            }
    except Exception as e:
        log.debug(f"nvidia-smi telemetry query skipped/failed: {e}")

    # Fallback if nvidia-smi unavailable
    return {
        "available": False,
        "name": "NVIDIA GPU (Telemetry Unavailable)",
        "temperature_c": 0,
        "utilization_pct": 0,
        "vram_used_mb": 0,
        "vram_total_mb": 8151,
        "vram_free_mb": 8151,
        "vram_used_pct": 0.0
    }


def get_cpu_ram_telemetry() -> Dict[str, Any]:
    """Queries host CPU and RAM metrics via psutil."""
    try:
        import psutil
        cpu_pct = psutil.cpu_percent(interval=0.1)
        cpu_count_logical = psutil.cpu_count(logical=True)
        cpu_count_physical = psutil.cpu_count(logical=False)
        vm = psutil.virtual_memory()

        return {
            "cpu_usage_pct": round(cpu_pct, 1),
            "cpu_logical_cores": cpu_count_logical,
            "cpu_physical_cores": cpu_count_physical,
            "ram_total_gb": round(vm.total / (1024 ** 3), 2),
            "ram_used_gb": round(vm.used / (1024 ** 3), 2),
            "ram_available_gb": round(vm.available / (1024 ** 3), 2),
            "ram_used_pct": round(vm.percent, 1)
        }
    except Exception as e:
        log.debug(f"psutil query error: {e}")
        return {
            "cpu_usage_pct": 0.0,
            "cpu_logical_cores": 16,
            "cpu_physical_cores": 16,
            "ram_total_gb": 24.0,
            "ram_used_gb": 0.0,
            "ram_available_gb": 24.0,
            "ram_used_pct": 0.0
        }


def get_disk_telemetry() -> Dict[str, Any]:
    """Queries available storage on the active ClipForge storage drive."""
    try:
        usage = shutil.disk_usage(str(config.DATA))
        return {
            "path": str(config.DATA),
            "total_gb": round(usage.total / (1024 ** 3), 2),
            "used_gb": round(usage.used / (1024 ** 3), 2),
            "free_gb": round(usage.free / (1024 ** 3), 2),
            "used_pct": round((usage.used / max(1, usage.total)) * 100, 1)
        }
    except Exception as e:
        log.warning(f"Disk telemetry query error: {e}")
        return {
            "path": str(config.DATA),
            "total_gb": 1000.0,
            "used_gb": 0.0,
            "free_gb": 500.0,
            "used_pct": 0.0
        }


def get_system_telemetry() -> Dict[str, Any]:
    """Combines GPU, CPU, RAM, and storage into a single unified telemetry snapshot."""
    gpu = get_gpu_telemetry()
    cpu_ram = get_cpu_ram_telemetry()
    disk = get_disk_telemetry()

    return {
        "timestamp": time.time(),
        "gpu": gpu,
        "cpu_ram": cpu_ram,
        "disk": disk,
        "status": "healthy" if (disk["free_gb"] > 2.0 and (not gpu["available"] or gpu["temperature_c"] < 88)) else "warning"
    }


def check_render_safety(min_disk_gb: float = 2.0, min_vram_mb: float = 600.0) -> Tuple[bool, str]:
    """Verifies that the workstation has sufficient disk space and VRAM headroom to render.
    Returns (safe: bool, message: str).
    """
    disk = get_disk_telemetry()
    if disk["free_gb"] < min_disk_gb:
        return False, f"Insufficient disk space: {disk['free_gb']:.1f} GB free on {disk['path']} (minimum {min_disk_gb:.1f} GB required)."

    gpu = get_gpu_telemetry()
    if gpu["available"] and gpu["vram_free_mb"] < min_vram_mb:
        log.warning(f"Low VRAM warning: {gpu['vram_free_mb']} MB free. Clearing PyTorch cache...")
        release_gpu_memory()

    return True, "Hardware resources nominal for rendering."


def release_gpu_memory():
    """Forces garbage collection and releases cached PyTorch CUDA memory if PyTorch is loaded."""
    gc.collect()
    try:
        import sys
        if "torch" in sys.modules:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
                torch.cuda.ipc_collect()
                log.info("PyTorch CUDA cache flushed successfully.")
    except Exception as e:
        log.debug(f"PyTorch CUDA release exception (non-fatal): {e}")


def cleanup_temp_files(max_age_hours: float = 48.0) -> int:
    """Removes orphaned temporary artifacts older than max_age_hours from cache directories."""
    cleaned = 0
    now = time.time()
    cutoff = now - (max_age_hours * 3600.0)

    target_dirs = [
        config.DATA / "tts_cache",
        config.DATA / "test_thumbnails",
    ]

    for d in target_dirs:
        if not d.exists():
            continue
        for f in d.iterdir():
            if f.is_file() and f.stat().st_mtime < cutoff:
                try:
                    f.unlink(missing_ok=True)
                    cleaned += 1
                except Exception:
                    pass

    if cleaned > 0:
        log.info(f"Cleaned {cleaned} orphaned temporary files older than {max_age_hours} hours.")
    return cleaned


class GPULockContext:
    """Context manager acquiring thread-safe GPU lock for heavy rendering / Whisper operations."""
    def __enter__(self):
        global _ACTIVE_GPU_JOBS
        _GPU_LOCK.acquire()
        _ACTIVE_GPU_JOBS += 1
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        global _ACTIVE_GPU_JOBS
        _ACTIVE_GPU_JOBS = max(0, _ACTIVE_GPU_JOBS - 1)
        release_gpu_memory()
        _GPU_LOCK.release()


_CAPABILITIES_CACHE: Optional[Dict[str, Any]] = None


def probe_runtime_capabilities(refresh: bool = False) -> Dict[str, Any]:
    """Probe CPU cores, RAM, CUDA/RTX GPU VRAM, NVENC/NVDEC FFmpeg support, and CTranslate2
    compute capabilities at runtime so inference dynamically adapts to available hardware.
    """
    global _CAPABILITIES_CACHE
    if _CAPABILITIES_CACHE is not None and not refresh:
        # Refresh dynamic free RAM/VRAM metrics without re-probing static codecs
        snap = dict(_CAPABILITIES_CACHE)
        snap["gpu"] = get_gpu_telemetry()
        snap["cpu_ram"] = get_cpu_ram_telemetry()
        return snap

    gpu = get_gpu_telemetry()
    cpu_ram = get_cpu_ram_telemetry()

    ct2_cuda = False
    supported_types: list = []
    try:
        import ctranslate2
        ct2_cuda = ctranslate2.get_cuda_device_count() > 0
        if ct2_cuda and hasattr(ctranslate2, "get_supported_compute_types"):
            supported_types = sorted(list(ctranslate2.get_supported_compute_types("cuda")))
    except Exception:
        pass

    nvenc_h264 = False
    nvenc_hevc = False
    nvdec_cuda = False
    try:
        enc_out = subprocess.run([config.FFMPEG, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=5)
        if enc_out.returncode == 0:
            nvenc_h264 = "h264_nvenc" in enc_out.stdout
            nvenc_hevc = "hevc_nvenc" in enc_out.stdout
        hw_out = subprocess.run([config.FFMPEG, "-hide_banner", "-hwaccels"], capture_output=True, text=True, timeout=5)
        if hw_out.returncode == 0:
            nvdec_cuda = "cuda" in hw_out.stdout.lower()
    except Exception:
        pass

    _CAPABILITIES_CACHE = {
        "os": os.name,
        "cpu_logical_cores": cpu_ram.get("cpu_logical_cores", 8),
        "ram_total_gb": cpu_ram.get("ram_total_gb", 16.0),
        "cuda_available": bool(gpu.get("available") and ct2_cuda),
        "ct2_cuda_compute_types": supported_types,
        "nvenc_h264": nvenc_h264,
        "nvenc_hevc": nvenc_hevc,
        "nvdec_cuda": nvdec_cuda,
        "gpu": gpu,
        "cpu_ram": cpu_ram,
    }
    return dict(_CAPABILITIES_CACHE)


def select_inference_profile(video_duration_sec: float = 60.0) -> Dict[str, Any]:
    """Compute adaptive quantization, batch size, frame sampling rate, and VLM candidate budget
    based on live runtime GPU VRAM and video length.
    """
    caps = probe_runtime_capabilities()
    gpu = caps.get("gpu", {})
    free_vram = float(gpu.get("vram_free_mb", 0) or 0)
    cuda_ok = bool(caps.get("cuda_available"))

    if not cuda_ok or free_vram < 700:
        whisper_device = "cpu"
        whisper_compute_type = "int8"
        whisper_batch_size = 4
        vlm_budget = 2
    elif free_vram < 2200:
        whisper_device = "cuda"
        whisper_compute_type = "int8_float16" if "int8_float16" in caps.get("ct2_cuda_compute_types", ["int8_float16"]) else "int8"
        whisper_batch_size = 8
        vlm_budget = 3
    else:
        whisper_device = "cuda"
        whisper_compute_type = "float16"
        whisper_batch_size = 16
        vlm_budget = 6

    dur = max(1.0, float(video_duration_sec or 60.0))
    if dur <= 90.0:
        scene_sample_fps = 3.0
    elif dur <= 600.0:
        scene_sample_fps = 1.5
    else:
        scene_sample_fps = 1.0

    # Parallel Pass-1 worker pool: utilize multi-core Intel Core Ultra without oversubscribing
    cpu_cores = int(caps.get("cpu_logical_cores") or 8)
    parallel_workers = min(4, max(2, cpu_cores // 4))

    return {
        "whisper_device": whisper_device,
        "whisper_compute_type": whisper_compute_type,
        "whisper_batch_size": whisper_batch_size,
        "vlm_candidate_budget": vlm_budget,
        "scene_sample_fps": scene_sample_fps,
        "parallel_workers": parallel_workers,
        "nvenc_available": bool(caps.get("nvenc_h264")),
        "nvdec_available": bool(caps.get("nvdec_cuda")),
        "free_vram_mb": free_vram,
    }
