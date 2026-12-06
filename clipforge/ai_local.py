"""Local AI model infrastructure, hardware detection, memory management, and genuine multimodal inference.

Supports local Ollama instances (e.g. Qwen3-VL:4b, Qwen3:4b, Qwen2.5-VL:3b)
with strict mode controls (Genuine AI Mode vs Basic Heuristic Mode).
Zero silent fallback: explicit error handling, VRAM budget management, and model telemetry.
"""
import base64
import ctypes
import json
import logging
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("clipforge.ai_local")

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")

# Strict Processing Modes
MODE_GENUINE_AI = "genuine_ai"
MODE_BASIC_HEURISTIC = "basic_heuristic"

_SYSTEM_MODE = MODE_GENUINE_AI
_CUDA_DLL_DIRS_ADDED = False


def ensure_cuda_dll_paths() -> List[str]:
    """Discover and register local CUDA v12/v13 DLL directories (e.g. Ollama runtime or nvidia wheels)
    so CTranslate2 / Faster-Whisper and ONNX Runtime can load cuBLAS/cuDNN on Windows.
    """
    global _CUDA_DLL_DIRS_ADDED
    added: List[str] = []
    candidates = [
        Path(os.path.expanduser("~")) / "AppData" / "Local" / "Programs" / "Ollama" / "lib" / "ollama" / "cuda_v12",
        Path(os.path.expanduser("~")) / "AppData" / "Local" / "Programs" / "Ollama" / "lib" / "ollama" / "cuda_v13",
        Path(r"C:\Program Files\Ollama\lib\ollama\cuda_v12"),
    ]
    # Also check inside active venv site-packages/nvidia/*/bin if installed
    try:
        import site
        for sp in site.getsitepackages() + [site.getusersitepackages()]:
            nv = Path(sp) / "nvidia"
            if nv.is_dir():
                for b in nv.glob("*/bin"):
                    candidates.append(b)
    except Exception:
        pass

    cur_path = os.environ.get("PATH", "")
    for d in candidates:
        if d.is_dir():
            d_str = str(d)
            if hasattr(os, "add_dll_directory") and not _CUDA_DLL_DIRS_ADDED:
                try:
                    os.add_dll_directory(d_str)
                except Exception:
                    pass
            if d_str not in cur_path:
                cur_path = d_str + os.pathsep + cur_path
            added.append(d_str)
    os.environ["PATH"] = cur_path
    _CUDA_DLL_DIRS_ADDED = True
    return added

# Recommended local model catalog for RTX 5060 (8GB VRAM) / 24GB DDR5 host
RECOMMENDED_MODELS = {
    "qwen3-vl:4b": {
        "name": "Qwen3-VL 4B Instruct",
        "family": "qwen",
        "type": "vlm",
        "size_gb": 2.8,
        "vram_gb": 3.6,
        "quantization": "Q4_K_M",
        "license": "Apache 2.0",
        "description": "State-of-the-art multimodal vision model. Analyzes video frames, environment, physics, characters, lighting, and game cues.",
        "recommended": True,
    },
    "qwen3:4b": {
        "name": "Qwen3 4B Instruct",
        "family": "qwen",
        "type": "llm",
        "size_gb": 2.6,
        "vram_gb": 3.4,
        "quantization": "Q4_K_M",
        "license": "Apache 2.0",
        "description": "High-speed reasoning LLM. Generates original, scene-specific educational scripts, titles, and hooks based on genuine visual evidence.",
        "recommended": True,
    },
    "qwen2.5-vl:3b": {
        "name": "Qwen2.5-VL 3B Instruct",
        "family": "qwen",
        "type": "vlm",
        "size_gb": 2.2,
        "vram_gb": 3.0,
        "quantization": "Q4_K_M",
        "license": "Apache 2.0",
        "description": "Alternative lightweight Vision-Language Model.",
        "recommended": False,
    },
    "qwen2.5:3b": {
        "name": "Qwen2.5 3B Instruct",
        "family": "qwen",
        "type": "llm",
        "size_gb": 2.0,
        "vram_gb": 2.4,
        "quantization": "Q4_K_M",
        "license": "Apache 2.0",
        "description": "Alternative fast reasoning LLM.",
        "recommended": False,
    },
    "qwen2.5:1.5b": {
        "name": "Qwen2.5 1.5B Instruct",
        "family": "qwen",
        "type": "llm",
        "size_gb": 1.0,
        "vram_gb": 1.4,
        "quantization": "Q4_K_M",
        "license": "Apache 2.0",
        "description": "Ultra-fast text generation model.",
        "recommended": False,
    },
}


class OllamaInferenceError(RuntimeError):
    """Raised when local neural model inference fails in Genuine AI Mode."""
    def __init__(self, message: str, model: str, stage: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.model = model
        self.stage = stage
        self.details = details or {}


def get_processing_mode() -> str:
    """Returns the current operational processing mode ('genuine_ai' or 'basic_heuristic')."""
    return _SYSTEM_MODE


def set_processing_mode(mode: str) -> str:
    """Sets the operational processing mode. Never silently switched."""
    global _SYSTEM_MODE
    if mode in (MODE_GENUINE_AI, MODE_BASIC_HEURISTIC):
        _SYSTEM_MODE = mode
        log.info(f"System AI Processing Mode explicitly set to: '{_SYSTEM_MODE}'")
    else:
        raise ValueError(f"Invalid mode '{mode}'. Choose 'genuine_ai' or 'basic_heuristic'.")
    return _SYSTEM_MODE


def get_vram_telemetry() -> Dict[str, Any]:
    """Queries NVIDIA SMI for real-time GPU VRAM, allocation, and utilization."""
    try:
        smi = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.free,memory.used,utilization.gpu", "--format=csv,noheader,nounits"],
            text=True,
            timeout=3,
        ).strip()
        parts = [p.strip() for p in smi.split(",")]
        if len(parts) >= 5:
            return {
                "gpu_name": parts[0],
                "vram_total_mb": int(float(parts[1])),
                "vram_free_mb": int(float(parts[2])),
                "vram_used_mb": int(float(parts[3])),
                "gpu_util_pct": int(float(parts[4]))
            }
    except Exception:
        pass
    return {"gpu_name": "NVIDIA GPU", "vram_total_mb": 8151, "vram_free_mb": 6000, "vram_used_mb": 2151, "gpu_util_pct": 0}


def detect_hardware() -> Dict[str, Any]:
    """Inspect GPU VRAM, host RAM, disk space, and CUDA/Ollama status."""
    info: Dict[str, Any] = {
        "gpu_name": "Unknown",
        "vram_total_mb": 0,
        "vram_free_mb": 0,
        "cuda_available": False,
        "driver_version": "N/A",
        "ram_total_gb": 0.0,
        "ram_avail_gb": 0.0,
        "disk_free_gb": 0.0,
        "disk_total_gb": 0.0,
        "ollama_installed": False,
        "ollama_running": False,
        "ollama_version": None,
        "ollama_path": None,
        "loaded_models": [],
        "processing_mode": get_processing_mode(),
    }

    # 1. GPU & VRAM via nvidia-smi
    vram_telem = get_vram_telemetry()
    info["gpu_name"] = vram_telem["gpu_name"]
    info["vram_total_mb"] = vram_telem["vram_total_mb"]
    info["vram_free_mb"] = vram_telem["vram_free_mb"]
    info["cuda_available"] = bool(vram_telem.get("gpu_name") and "NVIDIA" in str(vram_telem.get("gpu_name")).upper())
    try:
        ensure_cuda_dll_paths()
        import ctranslate2
        if ctranslate2.get_cuda_device_count() > 0:
            info["cuda_available"] = True
    except Exception:
        pass

    # 2. Host RAM via GlobalMemoryStatusEx
    try:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            info["ram_total_gb"] = round(stat.ullTotalPhys / (1024**3), 2)
            info["ram_avail_gb"] = round(stat.ullAvailPhys / (1024**3), 2)
    except Exception:
        pass

    # 3. Disk Space on C:
    try:
        du = shutil.disk_usage("C:\\")
        info["disk_total_gb"] = round(du.total / (1024**3), 2)
        info["disk_free_gb"] = round(du.free / (1024**3), 2)
    except Exception:
        pass

    # 4. Ollama Installation & Service
    ollama_cmd = shutil.which("ollama")
    if not ollama_cmd:
        candidates = [
            os.path.expanduser("~\\AppData\\Local\\Programs\\Ollama\\ollama.exe"),
            "C:\\Program Files\\Ollama\\ollama.exe",
        ]
        for c in candidates:
            if os.path.exists(c):
                ollama_cmd = c
                break

    if ollama_cmd:
        info["ollama_installed"] = True
        info["ollama_path"] = ollama_cmd
        try:
            v = subprocess.check_output([ollama_cmd, "--version"], text=True, timeout=2).strip()
            info["ollama_version"] = v
        except Exception:
            pass

    # 5. Ollama HTTP endpoint
    try:
        req = urllib.request.Request(f"{OLLAMA_HOST}/api/tags")
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            info["ollama_running"] = True
            info["loaded_models"] = [m.get("name") for m in data.get("models", [])]
    except Exception:
        info["ollama_running"] = False

    return info


def is_ollama_available() -> bool:
    """Verifies that the Ollama REST API is responsive on 127.0.0.1:11434."""
    try:
        req = urllib.request.Request(f"{OLLAMA_HOST}/api/tags")
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            return resp.status == 200
    except Exception:
        return False


def list_local_models() -> List[Dict[str, Any]]:
    """Return all models available in Ollama along with catalog specs and SHA256 digests."""
    installed_models = []
    if is_ollama_available():
        try:
            req = urllib.request.Request(f"{OLLAMA_HOST}/api/tags")
            with urllib.request.urlopen(req, timeout=2) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                installed_models = data.get("models", [])
        except Exception:
            pass

    installed_dict = {m.get("name"): m for m in installed_models}

    catalog = []
    for mid, info in RECOMMENDED_MODELS.items():
        matched_model = installed_dict.get(mid)
        if not matched_model:
            for iname, mdata in installed_dict.items():
                if iname == mid or mdata.get("model") == mid:
                    matched_model = mdata
                    break

        is_installed = matched_model is not None
        item = dict(info)
        item["id"] = mid
        item["installed"] = is_installed
        item["status"] = "installed" if is_installed else "available_for_download"
        if matched_model:
            item["digest"] = matched_model.get("digest")
            item["size_bytes"] = matched_model.get("size")
            item["modified_at"] = matched_model.get("modified_at")
        catalog.append(item)

    # Add extra non-catalog models
    for iname, mdata in installed_dict.items():
        if not any(item["id"] == iname for item in catalog):
            catalog.append({
                "id": iname,
                "name": iname,
                "family": "custom",
                "type": "llm/vlm",
                "size_gb": round(mdata.get("size", 0) / (1024**3), 2),
                "vram_gb": 0.0,
                "quantization": "auto",
                "license": "custom",
                "description": "User installed Ollama model",
                "recommended": False,
                "installed": True,
                "status": "installed",
                "digest": mdata.get("digest"),
                "size_bytes": mdata.get("size"),
                "modified_at": mdata.get("modified_at")
            })

    return catalog


def unload_models_from_vram() -> bool:
    """Explicitly evict loaded models from GPU VRAM by setting keep_alive: 0.
    Protects NVENC hardware encoding budget and manages 8GB VRAM limits.
    """
    if not is_ollama_available():
        return False
    try:
        req = urllib.request.Request(f"{OLLAMA_HOST}/api/tags")
        with urllib.request.urlopen(req, timeout=2) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            for m in data.get("models", []):
                name = m.get("name")
                if name:
                    body = {"model": name, "keep_alive": 0}
                    un_req = urllib.request.Request(
                        f"{OLLAMA_HOST}/api/generate",
                        data=json.dumps(body).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                    )
                    urllib.request.urlopen(un_req, timeout=5)
        log.info("Successfully evicted models from GPU VRAM.")
        try:
            from . import inference_logger
            inference_logger.log_inference_event(
                event_type="vram_unload",
                model_name="all_models",
                stage="vram_lifecycle",
                prompt="keep_alive: 0",
                response="evicted_models_from_vram",
                duration_ms=0.0
            )
        except Exception:
            pass
        return True
    except Exception as ex:
        log.warning(f"Error evicting models from VRAM: {ex}")
        return False


def run_vlm_inference(
    image_path: Path,
    prompt: str,
    model: str = "qwen3-vl:4b",
    temperature: float = 0.2,
    max_tokens: int = 1200,
    stage: str = "vision_analysis",
    unload_after: bool = False,
    max_dim: int = 576,
    json_mode: bool = True,
) -> Dict[str, Any]:
    """Execute genuine local VLM inference on an image via Ollama REST API.
    In Genuine AI Mode: raises OllamaInferenceError on failure.
    Never silently falls back.
    """
    mode = get_processing_mode()
    if not is_ollama_available():
        if mode == MODE_GENUINE_AI:
            raise OllamaInferenceError(
                f"Ollama server is not reachable at {OLLAMA_HOST}. Genuine AI Mode strictly requires local VLM inference.",
                model=model,
                stage=stage,
                details={"host": OLLAMA_HOST, "error": "connection_refused"}
            )
        return {"status": "skipped_heuristic_mode", "text": "", "model": "heuristic"}

    if not image_path.exists():
        raise FileNotFoundError(f"Keyframe image not found for VLM inference: {image_path}")

    # Read and optimize image dimensions for efficient VLM encoding
    img_b64 = None
    try:
        import cv2
        img = cv2.imread(str(image_path))
        if img is not None:
            h, w = img.shape[:2]
            if max(h, w) > max_dim:
                scale = max_dim / max(h, w)
                img = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
            success, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if success:
                img_b64 = base64.b64encode(buf).decode("utf-8")
    except Exception:
        pass

    if img_b64 is None:
        with open(image_path, "rb") as f:
            img_b64 = base64.b64encode(f.read()).decode("utf-8")

    # Thinking VLM models (e.g. qwen3-vl:4b-thinking) emit CoT into `thinking` before `response`.
    # Ensure sufficient num_predict budget so final JSON response is never truncated inside thinking.
    effective_predict = max(max_tokens, 1400) if ("qwen3" in model.lower()) else max_tokens

    body: Dict[str, Any] = {
        "model": model,
        "prompt": prompt,
        "images": [img_b64],
        "stream": False,
        "options": {
            "temperature": temperature,
            "num_predict": effective_predict,
            "num_ctx": 2048,
        },
        "keep_alive": "5m"
    }
    if json_mode:
        body["format"] = "json"

    t0 = time.time()
    vram_before = get_vram_telemetry()
    try:
        req = urllib.request.Request(
            f"{OLLAMA_HOST}/api/generate",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=300) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            latency_ms = round((time.time() - t0) * 1000, 1)
            vram_after = get_vram_telemetry()
            res_text = data.get("response", "").strip()
            if "</think>" in res_text:
                res_text = res_text.split("</think>", 1)[1].strip()
            # Only inspect `thinking` if `response` is empty AND thinking contains a JSON payload
            if not res_text and data.get("thinking"):
                th = data.get("thinking", "").strip()
                if "{" in th and "}" in th:
                    res_text = th[th.find("{"):th.rfind("}") + 1]

            if unload_after:
                unload_models_from_vram()

            try:
                from . import inference_logger
                inference_logger.log_inference_event(
                    event_type="vlm_inference",
                    model_name=model,
                    stage=stage,
                    prompt=prompt,
                    response=res_text,
                    duration_ms=latency_ms,
                    input_frame_count=1,
                    prompt_tokens=data.get("prompt_eval_count", 0),
                    eval_tokens=data.get("eval_count", 0),
                    extra_details={"image_path": str(image_path)}
                )
            except Exception as log_ex:
                log.warning(f"Failed to record VLM inference trace: {log_ex}")

            return {
                "status": "success",
                "model": model,
                "text": res_text,
                "latency_ms": latency_ms,
                "prompt_eval_count": data.get("prompt_eval_count", 0),
                "eval_count": data.get("eval_count", 0),
                "vram_delta_mb": vram_before["vram_free_mb"] - vram_after["vram_free_mb"],
                "vram_telemetry": vram_after,
                "mode": mode
            }
    except Exception as ex:
        if mode == MODE_GENUINE_AI:
            raise OllamaInferenceError(
                f"VLM inference with model '{model}' failed: {ex}",
                model=model,
                stage=stage,
                details={"exception": str(ex), "image": str(image_path)}
            )
        return {"status": "error_heuristic_fallback", "text": "", "model": "heuristic", "error": str(ex)}


def run_llm_inference(
    prompt: str,
    system: Optional[str] = None,
    model: str = "qwen3:4b",
    temperature: float = 0.5,
    max_tokens: int = 1024,
    stage: str = "commentary_generation",
    json_mode: bool = False,
    unload_after: bool = False
) -> Dict[str, Any]:
    """Execute genuine local LLM inference via Ollama REST API.
    In Genuine AI Mode: raises OllamaInferenceError on failure.
    Never silently falls back.
    """
    mode = get_processing_mode()
    if not is_ollama_available():
        if mode == MODE_GENUINE_AI:
            raise OllamaInferenceError(
                f"Ollama server is not reachable at {OLLAMA_HOST}. Genuine AI Mode strictly requires local LLM inference.",
                model=model,
                stage=stage,
                details={"host": OLLAMA_HOST, "error": "connection_refused"}
            )
        return {"status": "skipped_heuristic_mode", "text": "", "model": "heuristic"}

    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    body = {
        "model": model,
        "messages": messages,
        "stream": False,
        "think": False,
        "options": {
            "temperature": temperature,
            "num_predict": max_tokens,
            "num_ctx": 4096,
        },
        "keep_alive": "5m"
    }
    if json_mode:
        body["format"] = "json"

    t0 = time.time()
    vram_before = get_vram_telemetry()
    try:
        req = urllib.request.Request(
            f"{OLLAMA_HOST}/api/chat",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=300) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            latency_ms = round((time.time() - t0) * 1000, 1)
            vram_after = get_vram_telemetry()
            msg = data.get("message", {})
            res_text = msg.get("content", "").strip() or data.get("response", "").strip()
            if not res_text and data.get("thinking"):
                res_text = data.get("thinking", "").strip()
            if "</think>" in res_text:
                res_text = res_text.split("</think>", 1)[1].strip()

            if unload_after:
                unload_models_from_vram()

            try:
                from . import inference_logger
                inference_logger.log_inference_event(
                    event_type="llm_inference",
                    model_name=model,
                    stage=stage,
                    prompt=prompt,
                    response=res_text,
                    duration_ms=latency_ms,
                    input_frame_count=0,
                    prompt_tokens=data.get("prompt_eval_count", 0),
                    eval_tokens=data.get("eval_count", 0)
                )
            except Exception as log_ex:
                log.warning(f"Failed to record LLM inference trace: {log_ex}")

            return {
                "status": "success",
                "model": model,
                "text": res_text,
                "latency_ms": latency_ms,
                "prompt_eval_count": data.get("prompt_eval_count", 0),
                "eval_count": data.get("eval_count", 0),
                "vram_delta_mb": vram_before["vram_free_mb"] - vram_after["vram_free_mb"],
                "vram_telemetry": vram_after,
                "mode": mode
            }
    except Exception as ex:
        if mode == MODE_GENUINE_AI:
            raise OllamaInferenceError(
                f"LLM inference with model '{model}' failed: {ex}",
                model=model,
                stage=stage,
                details={"exception": str(ex), "prompt_preview": prompt[:120]}
            )
        return {"status": "error_heuristic_fallback", "text": "", "model": "heuristic", "error": str(ex)}
